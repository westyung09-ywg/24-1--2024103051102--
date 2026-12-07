"""消息服务：写走 Redis 热区（写后异步落库），读热区旁路缓存，翻历史直查 MySQL。"""
import time
import uuid

from ..config import Config
from ..dao import mysql_dao, redis_dao


class MessageError(Exception):
    """消息内容为空或超长。"""


class RateLimited(Exception):
    """相同内容在限流窗口内重复发送。"""

    def __init__(self, retry_after: int):
        super().__init__("发送过于频繁")
        self.retry_after = retry_after


def send_message(nickname: str, content: str) -> dict:
    """发送消息：校验后交给 Lua 原子完成限流、发号、写热区与归档入队。"""
    content = (content or "").strip()
    if not content:
        raise MessageError("消息内容不能为空")
    if len(content) > Config.MAX_MESSAGE_LENGTH:
        raise MessageError(f"单条消息不能超过 {Config.MAX_MESSAGE_LENGTH} 字")

    # 幂等键用于 MySQL 的唯一索引，重复归档时不会产生重复消息
    idem = str(uuid.uuid4())
    now_ms = int(time.time() * 1000)

    code, value = redis_dao.send_message(nickname, content, idem)
    if code == -2:
        # Redis 被清空后序号 key 丢失：以 MySQL 最大序号为下限重建，避免主键冲突
        try:
            floor = mysql_dao.max_seq()
        except Exception:
            floor = redis_dao.current_seq()
            redis_dao.mark_degraded()
        redis_dao.ensure_seq(floor)
        code, value = redis_dao.send_message(nickname, content, idem)

    if code == -1:
        raise RateLimited(int(value or Config.RATE_LIMIT_SECONDS))
    if code != 1:
        raise MessageError("消息发送失败，请稍后重试")

    return {
        "seq": int(value),
        "id": idem,
        "nick": nickname,
        "content": content,
        "ts": now_ms,
    }


def get_hot_messages(limit: int = None):
    """先读 Redis 热窗口；为空才回源 MySQL，并只回填最近 200 条。"""
    limit = limit or Config.FIRST_SCREEN_SIZE
    messages = redis_dao.hot_messages(limit)
    if messages:
        return messages

    try:
        # MySQL 按新->旧返回，回填前翻转成热窗口需要的旧->新顺序
        rows = mysql_dao.latest_messages(Config.HOT_CACHE_REFILL_SIZE)
    except Exception:
        # MySQL 不可用：返回空列表并标降级，页面仍可展示降级提示
        redis_dao.mark_degraded()
        return []

    if rows:
        redis_dao.refill_hot(list(reversed(rows)))
    return rows[:limit]


def get_history(before_seq, limit: int = None):
    """游标分页：seq < before_seq，多取一条判断是否还有更早消息。"""
    limit = limit or Config.HISTORY_PAGE_SIZE
    limit = max(1, min(limit, 50))
    # 多查 1 条，仅用于判断 has_more，不返回给前端
    rows = mysql_dao.history_before(before_seq, limit + 1)
    has_more = len(rows) > limit
    rows = rows[:limit]
    # 下一页从当前页最后一条（最早一条）继续往前
    next_before = rows[-1]["seq"] if rows else None
    return {
        "messages": rows,
        "has_more": has_more,
        "next_before": next_before,
    }
