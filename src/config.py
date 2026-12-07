"""集中配置：所有可调参数从环境变量读取，密钥不写进代码。"""
import os
from pathlib import Path

try:
    from dotenv import load_dotenv

    load_dotenv(Path(__file__).resolve().parent.parent / ".env")
except ImportError:  # pragma: no cover
    pass


def _env_int(name: str, default: int) -> int:
    """读取整数环境变量；未配置时使用默认值。"""
    return int(os.getenv(name, str(default)))


class Config:
    # Flask 会话密钥（本项目登录态实际由 Redis 令牌维护）
    SECRET_KEY = os.getenv("SECRET_KEY", "dev-only-secret-change-me")

    # MySQL 冷区配置
    MYSQL_HOST = os.getenv("MYSQL_HOST", "127.0.0.1")
    MYSQL_PORT = _env_int("MYSQL_PORT", 3306)
    MYSQL_USER = os.getenv("MYSQL_USER", "root")
    MYSQL_PASSWORD = os.getenv("MYSQL_PASSWORD", "")
    MYSQL_DATABASE = os.getenv("MYSQL_DATABASE", "chatroom")
    MYSQL_CHARSET = os.getenv("MYSQL_CHARSET", "utf8mb4")

    # Redis 热区配置
    REDIS_HOST = os.getenv("REDIS_HOST", "127.0.0.1")
    REDIS_PORT = _env_int("REDIS_PORT", 6379)
    REDIS_DB = _env_int("REDIS_DB", 0)

    # 业务参数：会话 30 分钟、热窗 200 条、首屏 20 条、同内容限流 120 秒
    SESSION_TTL_SECONDS = _env_int("SESSION_TTL_SECONDS", 1800)
    HOT_WINDOW_SIZE = _env_int("HOT_WINDOW_SIZE", 200)
    FIRST_SCREEN_SIZE = _env_int("FIRST_SCREEN_SIZE", 20)
    HISTORY_PAGE_SIZE = _env_int("HISTORY_PAGE_SIZE", 20)
    RATE_LIMIT_SECONDS = _env_int("RATE_LIMIT_SECONDS", 120)
    ONLINE_TIMEOUT_SECONDS = _env_int("ONLINE_TIMEOUT_SECONDS", 600)
    MAX_MESSAGE_LENGTH = _env_int("MAX_MESSAGE_LENGTH", 500)
    HOT_CACHE_REFILL_SIZE = _env_int("HOT_CACHE_REFILL_SIZE", 200)
