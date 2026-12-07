"""在线状态：集合负责成员判断，哈希负责超时判定，均为易失数据。"""
from ..dao import redis_dao


def touch(nickname: str) -> None:
    """刷新用户活跃时间；只有真实操作（登录、发消息、翻页）才调用。"""
    redis_dao.touch_online(nickname)


def online_users():
    """返回未超过 10 分钟无活动的在线昵称，读取时会顺手清理幽灵成员。"""
    return redis_dao.online_snapshot()


def online_count() -> int:
    """在线人数，供状态面板使用。"""
    return len(redis_dao.online_snapshot())


def cleanup() -> int:
    """后台线程定期调用，返回本轮清理的离线人数。"""
    return redis_dao.cleanup_online()
