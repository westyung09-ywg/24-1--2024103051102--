"""系统状态服务：让视图层不直接接触 Redis / MySQL 客户端。"""
from ..dao import redis_dao
from ..extensions import ping_mysql
from . import presence_service


def is_degraded() -> bool:
    return redis_dao.is_degraded()


def mark_degraded() -> None:
    redis_dao.mark_degraded()


def runtime_stats() -> dict:
    return {
        "hot_length": redis_dao.hot_length(),
        "archive_queue": redis_dao.queue_length(),
        "online": len(presence_service.online_users()),
        "redis_keys": redis_dao.dbsize(),
        "degraded": redis_dao.is_degraded(),
        "mysql_ok": ping_mysql(),
    }
