"""连接池与数据库游标：视图层不直接引用本模块。"""
from contextlib import contextmanager

import pymysql
import redis as redis_lib
from pymysql.cursors import DictCursor

from .config import Config

# 进程级单例：整个应用共用一个 Redis 客户端，避免每次请求重复建连
_redis_client = None


def get_redis() -> redis_lib.Redis:
    """进程内单例，使用连接池。"""
    global _redis_client
    if _redis_client is None:
        pool = redis_lib.ConnectionPool(
            host=Config.REDIS_HOST,
            port=Config.REDIS_PORT,
            db=Config.REDIS_DB,
            # 让读出的值直接是 str，省去业务代码逐处 decode
            decode_responses=True,
            max_connections=64,
            # 超时统一 3 秒：Redis 异常时快速失败，不拖住请求线程
            socket_timeout=3,
            socket_connect_timeout=3,
        )
        _redis_client = redis_lib.Redis(connection_pool=pool)
    return _redis_client


@contextmanager
def db_cursor():
    """每次请求创建连接，事务边界在服务层内。

    正常退出自动 commit，异常自动 rollback，最后一定关闭连接。
    """
    conn = pymysql.connect(
        host=Config.MYSQL_HOST,
        port=Config.MYSQL_PORT,
        user=Config.MYSQL_USER,
        password=Config.MYSQL_PASSWORD,
        database=Config.MYSQL_DATABASE,
        charset=Config.MYSQL_CHARSET,
        cursorclass=DictCursor,
        # 关闭自动提交，由下面的上下文管理器统一 commit / rollback
        autocommit=False,
        connect_timeout=3,
        read_timeout=10,
        write_timeout=10,
    )
    try:
        with conn.cursor() as cur:
            yield cur
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def ping_mysql() -> bool:
    """轻量连通性检测，供状态面板与降级判断使用。"""
    try:
        with db_cursor() as cur:
            cur.execute("SELECT 1 AS ok")
            return cur.fetchone()["ok"] == 1
    except Exception:
        return False
