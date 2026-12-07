"""MySQL 冷区访问：账号、消息、审计；只被服务层调用。"""
from datetime import datetime

from ..extensions import db_cursor


def row_to_message(row) -> dict:
    """把数据库行转换成 Redis 热窗口同构的消息字典，前端无需区分数据来源。"""
    return {
        "seq": int(row["seq"]),
        "id": row["idem_key"],
        "nick": row["nickname"],
        "content": row["content"],
        "ts": int(row["sent_at"].timestamp() * 1000),
    }


# ---------------------------------------------------------------------------
# 账号
# ---------------------------------------------------------------------------
def create_account(nickname: str) -> None:
    """昵称唯一性最终由 uk_accounts_nickname 裁决，重复会抛 IntegrityError。"""
    with db_cursor() as cur:
        cur.execute(
            "INSERT INTO accounts (nickname, last_login_at) VALUES (%s, NOW(3))",
            (nickname,),
        )


def ensure_account(nickname: str) -> None:
    """降级补写使用：已存在则忽略。"""
    with db_cursor() as cur:
        cur.execute(
            "INSERT IGNORE INTO accounts (nickname, last_login_at) VALUES (%s, NOW(3))",
            (nickname,),
        )


def account_exists(nickname: str) -> bool:
    """判断账号是否已存在（排查 Redis 与 MySQL 昵称不一致时使用）。"""
    with db_cursor() as cur:
        cur.execute("SELECT 1 FROM accounts WHERE nickname = %s LIMIT 1", (nickname,))
        return cur.fetchone() is not None


def list_nicknames():
    """按注册顺序取出全部昵称，用于重建 Redis 昵称集合。"""
    with db_cursor() as cur:
        cur.execute("SELECT nickname FROM accounts ORDER BY id")
        return [row["nickname"] for row in cur.fetchall()]


# ---------------------------------------------------------------------------
# 审计
# ---------------------------------------------------------------------------
def insert_audit(nickname: str, action: str, ip: str) -> None:
    """写一条登录 / 登出审计；调用方负责在失败时降级，不阻断主流程。"""
    with db_cursor() as cur:
        cur.execute(
            "INSERT INTO audit_logs (nickname, action, ip) VALUES (%s, %s, %s)",
            (nickname, action, ip or ""),
        )


# ---------------------------------------------------------------------------
# 消息
# ---------------------------------------------------------------------------
def insert_message(msg: dict) -> int:
    """幂等落库：同一 idem_key / seq 重复归档时被唯一索引丢弃，返回 0。"""
    sent_at = datetime.fromtimestamp(int(msg["ts"]) / 1000)
    with db_cursor() as cur:
        cur.execute(
            "INSERT IGNORE INTO messages (idem_key, seq, nickname, content, sent_at) "
            "VALUES (%s, %s, %s, %s, %s)",
            (msg["id"], int(msg["seq"]), msg["nick"], msg["content"], sent_at),
        )
        return cur.rowcount


def insert_messages(messages) -> int:
    """批量幂等落库，减少归档 Worker 的连接与事务开销。"""
    rows = [
        (
            msg["id"],
            int(msg["seq"]),
            msg["nick"],
            msg["content"],
            datetime.fromtimestamp(int(msg["ts"]) / 1000),
        )
        for msg in messages
    ]
    if not rows:
        return 0
    with db_cursor() as cur:
        affected = cur.executemany(
            "INSERT IGNORE INTO messages (idem_key, seq, nickname, content, sent_at) "
            "VALUES (%s, %s, %s, %s, %s)",
            rows,
        )
        return int(affected or 0)


def latest_messages(limit: int):
    """按序号倒序取最近 limit 条，用于热窗口未命中时的回源。"""
    with db_cursor() as cur:
        cur.execute(
            "SELECT idem_key, seq, nickname, content, sent_at FROM messages "
            "ORDER BY seq DESC LIMIT %s",
            (limit,),
        )
        return [row_to_message(row) for row in cur.fetchall()]


def history_before(before_seq, limit: int):
    """按 seq 游标向前翻页（seq < before_seq），新的在前。"""
    sql = (
        "SELECT idem_key, seq, nickname, content, sent_at FROM messages "
        + ("WHERE seq < %s " if before_seq is not None else "")
        + "ORDER BY seq DESC LIMIT %s"
    )
    args = (before_seq, limit) if before_seq is not None else (limit,)
    with db_cursor() as cur:
        cur.execute(sql, args)
        return [row_to_message(row) for row in cur.fetchall()]


def max_seq() -> int:
    """当前最大消息序号；Redis 被清空时用它重新初始化序号。"""
    with db_cursor() as cur:
        cur.execute("SELECT COALESCE(MAX(seq), 0) AS m FROM messages")
        return int(cur.fetchone()["m"])


def count_messages() -> int:
    """消息总数，用于重建对账与验收。"""
    with db_cursor() as cur:
        cur.execute("SELECT COUNT(*) AS c FROM messages")
        return int(cur.fetchone()["c"])


def existing_seqs(seqs) -> set:
    """查询给定序号中哪些已经落库；占位符按数量动态拼接，值仍然参数化。"""
    seqs = [int(s) for s in seqs]
    if not seqs:
        return set()
    placeholders = ",".join(["%s"] * len(seqs))
    with db_cursor() as cur:
        cur.execute(f"SELECT seq FROM messages WHERE seq IN ({placeholders})", seqs)
        return {int(row["seq"]) for row in cur.fetchall()}


def message_exists(idem_key: str) -> bool:
    """按幂等键判断消息是否已归档，用于验证中断恢复。"""
    with db_cursor() as cur:
        cur.execute("SELECT 1 FROM messages WHERE idem_key = %s LIMIT 1", (idem_key,))
        return cur.fetchone() is not None


def seqs_by_nickname(nickname: str):
    """取某昵称的全部消息序号（升序），用于分页不重不漏校验。"""
    with db_cursor() as cur:
        cur.execute("SELECT seq FROM messages WHERE nickname = %s ORDER BY seq", (nickname,))
        return [int(row["seq"]) for row in cur.fetchall()]


def count_by_nickname(nickname: str) -> int:
    """某昵称已归档的消息数，验收脚本轮询归档进度时使用。"""
    with db_cursor() as cur:
        cur.execute("SELECT COUNT(*) AS c FROM messages WHERE nickname = %s", (nickname,))
        return int(cur.fetchone()["c"])


def max_archive_lag_ms(nickname: str) -> int:
    """消息从发送到落库的最大时延（毫秒），用于 N3 验收。"""
    with db_cursor() as cur:
        cur.execute(
            "SELECT COALESCE(MAX(TIMESTAMPDIFF(MICROSECOND, sent_at, archived_at)), 0) AS max_lag_us "
            "FROM messages WHERE nickname = %s",
            (nickname,),
        )
        return int(cur.fetchone()["max_lag_us"]) // 1000


def account_count(nickname: str) -> int:
    """某昵称的账号行数，用于验证并发登录只落库一次。"""
    with db_cursor() as cur:
        cur.execute("SELECT COUNT(*) AS c FROM accounts WHERE nickname = %s", (nickname,))
        return int(cur.fetchone()["c"])


def latest_200_seqs():
    """最近 200 条消息的序号集合，用于与 Redis 热窗口对账。"""
    with db_cursor() as cur:
        cur.execute("SELECT seq FROM messages ORDER BY seq DESC LIMIT 200")
        return {int(row["seq"]) for row in cur.fetchall()}
