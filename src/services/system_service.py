"""系统状态服务：让视图层不直接接触 Redis / MySQL 客户端。"""
from ..dao import redis_dao
from ..extensions import ping_mysql
from . import presence_service


def is_degraded() -> bool:
    """MySQL 当前是否处于降级状态（由后台归档失败或查询失败触发）。"""
    return redis_dao.is_degraded()


def mark_degraded() -> None:
    """标记降级 60 秒，前端据此显示提示横幅。"""
    redis_dao.mark_degraded()


def runtime_stats() -> dict:
    """汇总运行指标，供页面状态面板和验收观察使用。"""
    return {
        "hot_length": redis_dao.hot_length(),
        "archive_queue": redis_dao.queue_length(),
        "online": len(presence_service.online_users()),
        "redis_keys": redis_dao.dbsize(),
        "degraded": redis_dao.is_degraded(),
        "mysql_ok": ping_mysql(),
    }
