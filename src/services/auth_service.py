"""登录、会话与昵称唯一性（实时层 + 持久层的协作点）。"""
import secrets

import pymysql

from ..config import Config
from ..dao import mysql_dao, redis_dao

MAX_NICKNAME_LENGTH = 32


class InvalidNickname(Exception):
    pass


class DuplicateNickname(Exception):
    pass


def validate_nickname(nickname: str) -> str:
    nickname = (nickname or "").strip()
    if not nickname or len(nickname) > MAX_NICKNAME_LENGTH:
        raise InvalidNickname(f"昵称需为 1-{MAX_NICKNAME_LENGTH} 个字符")
    return nickname


def login(nickname: str, ip: str) -> str:
    """原子占位 -> MySQL 落库 -> 签发令牌。

    Redis SADD 负责毫秒级判重，MySQL 唯一索引负责最终裁决：
    Redis 被清空后即使漏判，也会被唯一索引挡住。
    """
    nickname = validate_nickname(nickname)
    if not redis_dao.claim_nickname(nickname):
        raise DuplicateNickname("该昵称已被占用")

    try:
        mysql_dao.create_account(nickname)
    except pymysql.err.IntegrityError:
        # Redis 集合曾丢失而账号表仍有该昵称：保留占位并拒绝登录
        raise DuplicateNickname("该昵称已被占用")
    except Exception:
        # MySQL 不可用：降级放行，记入待补写集合，恢复后由后台补写
        redis_dao.mark_degraded()
        redis_dao.add_pending_account(nickname)
    else:
        _audit(nickname, "login", ip)

    token = secrets.token_urlsafe(32)
    redis_dao.create_session(token, nickname)
    redis_dao.touch_online(nickname)
    return token


def logout(nickname: str, token: str, ip: str) -> None:
    redis_dao.delete_session(token)
    redis_dao.remove_online(nickname)
    _audit(nickname, "logout", ip)


def _audit(nickname: str, action: str, ip: str) -> None:
    try:
        mysql_dao.insert_audit(nickname, action, ip)
    except Exception:
        # 审计失败不应阻断聊天主链路
        redis_dao.mark_degraded()


def session_ttl() -> int:
    return Config.SESSION_TTL_SECONDS


def current_nickname(token: str):
    """视图层通过本方法校验登录态，不直接访问 Redis。"""
    if not token:
        return None
    return redis_dao.get_session(token)


def refresh_session(token: str) -> None:
    redis_dao.refresh_session(token)
