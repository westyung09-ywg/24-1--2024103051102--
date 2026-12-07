"""归档 Worker：把 Redis 归档队列批量、幂等地写入 MySQL（Write-Behind）。"""
import json
import logging
import threading
import time

import redis as redis_lib

from ..dao import mysql_dao, redis_dao

log = logging.getLogger(__name__)


def archive_batch(max_batch: int = 100, timeout: int = 2) -> int:
    """批量取消息 -> 一次幂等落库 -> 批量确认。

    实际时延按批计算：100 条一批，避免逐条建立 MySQL 连接导致积压。
    """
    first = redis_dao.archive_pop(timeout)
    if not first:
        return 0

    raws = [first] + list(redis_dao.archive_take_batch(max_batch - 1))
    messages, valid_raws, bad_raws = [], [], []
    for raw in raws:
        try:
            messages.append(json.loads(raw))
            valid_raws.append(raw)
        except json.JSONDecodeError:
            bad_raws.append(raw)

    if bad_raws:
        log.error("归档队列出现无法解析的消息 %d 条，已丢弃", len(bad_raws))
        redis_dao.archive_ack_many(bad_raws)
    if not messages:
        return 0

    try:
        mysql_dao.insert_messages(messages)
    except Exception as exc:  # MySQL 不可用等
        redis_dao.mark_degraded()
        log.warning("批量归档失败，%d 条消息重新入队: %s", len(valid_raws), exc)
        redis_dao.archive_requeue_many(valid_raws)
        time.sleep(1)
        return 0

    redis_dao.archive_ack_many(valid_raws)
    return len(messages)


def archive_once(timeout: int = 2) -> bool:
    return archive_batch(1, timeout) > 0


def flush_pending_accounts() -> int:
    """MySQL 恢复后，把降级期间登录的昵称补写进账号表。"""
    pending = redis_dao.pending_accounts()
    if not pending:
        return 0
    done = 0
    for nickname in list(pending):
        try:
            mysql_dao.ensure_account(nickname)
        except Exception:
            redis_dao.mark_degraded()
            break
        redis_dao.remove_pending_account(nickname)
        done += 1
    return done


def archive_loop(stop_event: threading.Event, timeout: int = 2) -> None:
    redis_dao.archive_recover()
    last_flush = 0.0
    while not stop_event.is_set():
        try:
            archive_batch(100, timeout)
            now = time.time()
            if now - last_flush > 10:
                flush_pending_accounts()
                last_flush = now
        except redis_lib.RedisError as exc:
            log.warning("Redis 连接异常，归档暂停: %s", exc)
            time.sleep(2)


def janitor_loop(stop_event: threading.Event, interval: int = 60) -> None:
    """定时清理超时在线状态。"""
    while not stop_event.is_set():
        try:
            redis_dao.cleanup_online()
        except redis_lib.RedisError as exc:
            log.warning("在线状态清理失败: %s", exc)
        stop_event.wait(interval)


def start_background_jobs():
    stop_event = threading.Event()
    threads = [
        threading.Thread(target=archive_loop, args=(stop_event,), daemon=True, name="archiver"),
        threading.Thread(target=janitor_loop, args=(stop_event,), daemon=True, name="presence-janitor"),
    ]
    for thread in threads:
        thread.start()
    return stop_event, threads


if __name__ == "__main__":  # python -m src.services.archive_service
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    stop_event = threading.Event()
    archive_loop(stop_event)
