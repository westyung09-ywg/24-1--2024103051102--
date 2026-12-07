"""集中配置：所有可调参数从环境变量读取，密钥不写进代码。"""
import os
from pathlib import Path

try:
    from dotenv import load_dotenv

    load_dotenv(Path(__file__).resolve().parent.parent / ".env")
except ImportError:  # pragma: no cover
    pass


def _env_int(name: str, default: int) -> int:
    return int(os.getenv(name, str(default)))


class Config:
    SECRET_KEY = os.getenv("SECRET_KEY", "dev-only-secret-change-me")

    MYSQL_HOST = os.getenv("MYSQL_HOST", "127.0.0.1")
    MYSQL_PORT = _env_int("MYSQL_PORT", 3306)
    MYSQL_USER = os.getenv("MYSQL_USER", "root")
    MYSQL_PASSWORD = os.getenv("MYSQL_PASSWORD", "")
    MYSQL_DATABASE = os.getenv("MYSQL_DATABASE", "chatroom")
    MYSQL_CHARSET = os.getenv("MYSQL_CHARSET", "utf8mb4")

    REDIS_HOST = os.getenv("REDIS_HOST", "127.0.0.1")
    REDIS_PORT = _env_int("REDIS_PORT", 6379)
    REDIS_DB = _env_int("REDIS_DB", 0)

    SESSION_TTL_SECONDS = _env_int("SESSION_TTL_SECONDS", 1800)
    HOT_WINDOW_SIZE = _env_int("HOT_WINDOW_SIZE", 200)
    FIRST_SCREEN_SIZE = _env_int("FIRST_SCREEN_SIZE", 20)
    HISTORY_PAGE_SIZE = _env_int("HISTORY_PAGE_SIZE", 20)
    RATE_LIMIT_SECONDS = _env_int("RATE_LIMIT_SECONDS", 120)
    ONLINE_TIMEOUT_SECONDS = _env_int("ONLINE_TIMEOUT_SECONDS", 600)
    MAX_MESSAGE_LENGTH = _env_int("MAX_MESSAGE_LENGTH", 500)
    HOT_CACHE_REFILL_SIZE = _env_int("HOT_CACHE_REFILL_SIZE", 200)
