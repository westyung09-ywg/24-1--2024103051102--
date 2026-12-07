"""在线状态：集合负责成员判断，哈希负责超时判定，均为易失数据。"""
from ..dao import redis_dao


def touch(nickname: str) -> None:
    redis_dao.touch_online(nickname)


def online_users():
    return redis_dao.online_snapshot()


def online_count() -> int:
    return len(redis_dao.online_snapshot())


def cleanup() -> int:
    return redis_dao.cleanup_online()
