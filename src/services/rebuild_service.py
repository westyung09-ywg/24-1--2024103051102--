"""Redis 重建与两库对账：证明 Redis 只是可重建的加速层。"""
from ..config import Config
from ..dao import mysql_dao, redis_dao
from ..extensions import get_redis


def rebuild_redis(reset: bool = False) -> dict:
    """从 MySQL 重建昵称集合、最近 200 条热窗口与消息序号。

    在线集合、活跃时间、会话令牌属于易失状态，不重建。
    """
    if reset:
        # 彻底清空后重建，用于验收“Redis 只是缓存”的恢复能力
        get_redis().flushdb()

    # 昵称 = 账号表 + 降级期间尚未补写的账号，二者都算合法占用
    nicknames = set(mysql_dao.list_nicknames()) | redis_dao.pending_accounts()
    redis_dao.rebuild_nicknames(sorted(nicknames))

    rows = mysql_dao.latest_messages(Config.HOT_WINDOW_SIZE)  # 新 -> 旧
    redis_dao.rebuild_hot(list(reversed(rows)))
    # 序号必须抬到 MySQL 最大值，否则新消息会与历史序号撞车
    redis_dao.raise_seq(mysql_dao.max_seq())

    return {
        "nicknames": len(nicknames),
        "hot_messages": len(rows),
        "seq": redis_dao.current_seq(),
        "db_messages": mysql_dao.count_messages(),
    }


def reconcile() -> dict:
    """输出两库差异清单，不自动修复。差异全部为空才算通过。"""
    # 仍在队列中的消息尚未落库，不算“热区有、DB 无”的差异
    pending = {int(msg["seq"]) for msg in redis_dao.pending_messages()}

    # 昵称差异：Redis 占用集合 vs MySQL 账号表（加上待补写账号）
    redis_nicks = redis_dao.nickname_members()
    db_nicks = set(mysql_dao.list_nicknames()) | redis_dao.pending_accounts()
    nickname_only_redis = sorted(redis_nicks - db_nicks)
    nickname_only_db = sorted(db_nicks - redis_nicks)

    # 消息差异：热窗口中的消息是否都已落库
    hot = redis_dao.hot_messages(Config.HOT_WINDOW_SIZE)
    hot_seqs = {int(msg["seq"]) for msg in hot} - pending
    db_hot_seqs = mysql_dao.existing_seqs(hot_seqs)
    hot_missing_in_db = sorted(hot_seqs - db_hot_seqs)

    # 反向差异：MySQL 最近 200 条是否都在热窗口里
    db_latest = mysql_dao.latest_200_seqs() - pending
    missing_in_hot = sorted(db_latest - set(hot_seqs))

    total = (
        len(nickname_only_redis)
        + len(nickname_only_db)
        + len(hot_missing_in_db)
        + len(missing_in_hot)
    )
    return {
        "ok": total == 0,
        "total_diff": total,
        "nickname_only_redis": nickname_only_redis,
        "nickname_only_db": nickname_only_db,
        "hot_missing_in_db": hot_missing_in_db,
        "missing_in_hot": missing_in_hot,
        "redis_hot_len": len(hot),
        "pending_in_queue": len(pending),
        "db_messages": mysql_dao.count_messages(),
    }


if __name__ == "__main__":  # python -m src.services.rebuild_service
    import json

    print(json.dumps(reconcile(), ensure_ascii=False, indent=2))
