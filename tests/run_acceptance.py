"""一站式验收脚本：python tests/run_acceptance.py

覆盖指导书 F1-F7 / N1-N4：
  F1 昵称并发唯一、F2 会话校验、F3 首屏、F4 限流、F5 在线状态、
  F6 历史分页、F7 热窗口容量、N1 并发正确性、N2 发送 P95、
  N3 归档时延、N4 清空 Redis 后重建与对账。
脚本会自行在 5001 端口拉起 Flask，不需要另外启动 run.py。
"""
import json
import logging
import statistics
import sys
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import requests
from werkzeug.serving import make_server

from src.app import create_app
from src.config import Config
from src.dao import mysql_dao, redis_dao
from src.extensions import get_redis, ping_mysql
from src.services import archive_service, rebuild_service

HOST = "127.0.0.1"
PORT = 5001
BASE = f"http://{HOST}:{PORT}"

RESULTS = []


def new_nick(prefix: str) -> str:
    """生成带随机后缀的测试昵称，避免多次运行互相占用。"""
    return f"{prefix}_{uuid.uuid4().hex[:8]}"


def register(nickname: str) -> requests.Session:
    """登录并返回带 Cookie 的会话；失败直接抛断言，终止该用例。"""
    session = requests.Session()
    resp = session.post(
        BASE + "/login",
        data={"nickname": nickname},
        allow_redirects=False,
        timeout=10,
    )
    if resp.status_code != 302:
        raise AssertionError(f"登录失败 {resp.status_code}: {resp.text[:160]}")
    return session


def cookie_of(session: requests.Session) -> dict:
    """取出登录 Cookie，供并发线程直接携带（requests.Session 本身非线程安全）。"""
    return {"chat_token": session.cookies.get("chat_token")}


def wait_until(fn, timeout=20, interval=0.2):
    """轮询等待条件成立，用于等待后台归档完成；超时返回 None。"""
    deadline = time.time() + timeout
    while time.time() < deadline:
        value = fn()
        if value:
            return value
        time.sleep(interval)
    return None


def record(code, name, passed, detail):
    """记录一条验收结果并即时打印，最后统一汇总。"""
    RESULTS.append({"code": code, "name": name, "pass": bool(passed), "detail": detail})
    flag = "PASS" if passed else "FAIL"
    print(f"[{flag}] {code} {name}: {detail}")


# ---------------------------------------------------------------------------
# F1 + N1：10 线程并发登录同一昵称，只允许 1 次成功
# ---------------------------------------------------------------------------
def test_login_concurrency():
    nickname = new_nick("race")
    barrier = threading.Barrier(10)

    def worker(_):
        barrier.wait()
        resp = requests.post(
            BASE + "/login", data={"nickname": nickname}, allow_redirects=False, timeout=10
        )
        return resp.status_code

    with ThreadPoolExecutor(max_workers=10) as pool:
        codes = list(pool.map(worker, range(10)))

    ok = codes.count(302) == 1 and codes.count(409) == 9 and mysql_dao.account_count(nickname) == 1
    record(
        "F1/N1",
        "昵称并发唯一",
        ok,
        f"并发 10 次，成功 {codes.count(302)} 次、拒绝 {codes.count(409)} 次，账号表 {mysql_dao.account_count(nickname)} 行",
    )


# ---------------------------------------------------------------------------
# F2：删除令牌后访问聊天室应跳回登录页
# ---------------------------------------------------------------------------
def test_session_expiry():
    nickname = new_nick("sess")
    session = register(nickname)
    token = session.cookies.get("chat_token")
    redis_dao.delete_session(token)
    resp = session.get(BASE + "/chat", allow_redirects=False, timeout=10)
    ok = resp.status_code == 302 and "/login" in resp.headers.get("Location", "")
    record("F2", "会话失效跳转", ok, f"删除令牌后访问 /chat 返回 {resp.status_code} -> {resp.headers.get('Location')}")


# ---------------------------------------------------------------------------
# F4 + N1：同一昵称 10 线程并发发送相同内容，仅 1 次成功
# ---------------------------------------------------------------------------
def test_rate_limit():
    nickname = new_nick("rate")
    session = register(nickname)
    cookies = cookie_of(session)
    content = "并发限流验证-" + uuid.uuid4().hex
    barrier = threading.Barrier(10)

    def worker(_):
        barrier.wait()
        resp = requests.post(
            BASE + "/api/messages",
            json={"content": content},
            cookies=cookies,
            timeout=10,
        )
        return resp.status_code, resp.json()

    with ThreadPoolExecutor(max_workers=10) as pool:
        results = list(pool.map(worker, range(10)))

    success = sum(1 for status, _ in results if status == 200)
    limited = sum(1 for status, _ in results if status == 429)
    retry_values = [body.get("retry_after", 0) for status, body in results if status == 429]
    retry_ok = all(1 <= int(v) <= 120 for v in retry_values)
    record(
        "F4/N1",
        "重复内容限流",
        success == 1 and limited == 9 and retry_ok,
        f"并发 10 次，成功 {success} 次、限流 {limited} 次，提示剩余秒数范围 {min(retry_values)}-{max(retry_values)}",
    )


# ---------------------------------------------------------------------------
# F5：在线人数与登出清理
# ---------------------------------------------------------------------------
def test_online_presence():
    nick_a = new_nick("onlineA")
    nick_b = new_nick("onlineB")
    session_a = register(nick_a)
    session_b = register(nick_b)

    users = session_a.get(BASE + "/api/online", timeout=10).json()["users"]
    both_online = nick_a in users and nick_b in users

    session_b.post(BASE + "/logout", allow_redirects=False, timeout=10)
    users_after = session_a.get(BASE + "/api/online", timeout=10).json()["users"]
    removed = nick_b not in users_after and nick_a in users_after

    # 模拟 10 分钟无活动：活跃时间回拨到 601 秒前，读取在线列表时应被剔除
    stale = new_nick("stale")
    redis_dao.touch_online(stale)
    get_redis().hset(redis_dao.K_ACTIVE, stale, int(time.time()) - 601)
    users_timeout = session_a.get(BASE + "/api/online", timeout=10).json()["users"]
    timeout_ok = stale not in users_timeout

    record(
        "F5",
        "在线状态与登出",
        both_online and removed and timeout_ok,
        f"登录后双方均在线={both_online}，B 登出后消失={removed}，10 分钟无活动剔除={timeout_ok}，当前在线 {len(users_after)} 人",
    )


# ---------------------------------------------------------------------------
# F3 + F6 + F7：首屏 20 条、历史按每页 20 条翻页、不重不漏
# ---------------------------------------------------------------------------
def test_paging_and_hot_window():
    nickname = new_nick("page")
    session = register(nickname)
    total = 45
    for i in range(total):
        resp = session.post(
            BASE + "/api/messages",
            json={"content": f"分页测试 {i:03d} {uuid.uuid4().hex}"},
            timeout=10,
        )
        assert resp.status_code == 200, resp.text

    wait_until(lambda: mysql_dao.count_by_nickname(nickname) >= total, timeout=30)
    all_seqs = mysql_dao.seqs_by_nickname(nickname)
    if len(all_seqs) != total:
        record("F3/F6/F7", "分页与热窗口", False, f"归档条数 {len(all_seqs)}，期望 {total}")
        return

    hot = session.get(BASE + "/api/messages?limit=20", timeout=10).json()["messages"]
    hot_seqs = sorted(msg["seq"] for msg in hot if msg["nick"] == nickname)
    first_screen_ok = len(hot_seqs) == 20 and hot_seqs == all_seqs[-20:]

    before = hot_seqs[0]
    collected = []
    pages = 0
    expected = set(all_seqs[: total - 20])
    while pages < 10:
        data = session.get(
            BASE + f"/api/history?before_seq={before}&limit=20", timeout=10
        ).json()
        rows = [msg["seq"] for msg in data["messages"] if msg["nick"] == nickname]
        collected.extend(rows)
        pages += 1
        if expected.issubset(set(collected)):
            break
        if not data["has_more"] or data["next_before"] is None:
            break
        before = data["next_before"]

    no_dup = len(collected) == len(set(collected))
    no_loss = set(collected) == expected

    record(
        "F3",
        "首屏最近 20 条",
        first_screen_ok,
        f"首屏返回 {len(hot_seqs)} 条，与最新 20 条一致={first_screen_ok}",
    )
    record(
        "F6",
        "历史游标翻页",
        no_dup and no_loss,
        f"翻 {pages} 页取回 {len(collected)} 条（期望 {len(expected)}），不重复={no_dup}，无遗漏={no_loss}",
    )


# ---------------------------------------------------------------------------
# N2 + N3：发送接口 P95、归档时延
# ---------------------------------------------------------------------------
def test_performance():
    nickname = new_nick("perf")
    session = register(nickname)
    count = 1000
    latencies = []

    for i in range(count):
        start = time.perf_counter()
        resp = session.post(
            BASE + "/api/messages",
            json={"content": f"压测消息 {i:04d} {uuid.uuid4().hex}"},
            timeout=10,
        )
        elapsed = (time.perf_counter() - start) * 1000
        if resp.status_code != 200:
            record("N2", "发送 P95", False, f"第 {i} 条发送失败: {resp.status_code}")
            return
        latencies.append(elapsed)

    archived = wait_until(
        lambda: mysql_dao.count_by_nickname(nickname) >= count, timeout=60
    )
    p95 = statistics.quantiles(latencies, n=100)[94] if len(latencies) >= 100 else max(latencies)
    p50 = statistics.median(latencies)
    lag_ms = mysql_dao.max_archive_lag_ms(nickname)
    hot_len = session.get(BASE + "/api/stats", timeout=10).json()["hot_length"]

    record(
        "N2",
        "发送接口时延",
        p95 <= 100,
        f"{count} 条消息 P50={p50:.1f}ms，P95={p95:.1f}ms（阈值 100ms），热窗口 {hot_len} 条",
    )
    record(
        "F7",
        "热窗口容量控制",
        hot_len <= 200,
        f"累计发送 {count} 条后 Redis 热窗口长度 {hot_len}（<=200），历史仍可查",
    )
    record(
        "N3",
        "归档时延",
        bool(archived) and lag_ms <= 3000,
        f"全部落库={bool(archived)}，sent_at 到 archived_at 最大 {lag_ms}ms（阈值 3000ms）",
    )


# ---------------------------------------------------------------------------
# 故障分支：MySQL 不可用时，登录降级放行、发消息成功、历史接口 503
# ---------------------------------------------------------------------------
def test_mysql_degraded():
    nickname = new_nick("degrade")
    original_port = Config.MYSQL_PORT
    Config.MYSQL_PORT = 3307  # 指向不存在的端口，模拟 MySQL 停机

    try:
        session = register(nickname)
        sent = session.post(
            BASE + "/api/messages",
            json={"content": "降级期间的消息 " + uuid.uuid4().hex},
            timeout=10,
        )
        history = session.get(BASE + "/api/history", timeout=10)
        flag = session.get(BASE + "/api/messages", timeout=10).json().get("degraded")
    finally:
        Config.MYSQL_PORT = original_port

    wait_until(lambda: archive_service.flush_pending_accounts() >= 1, timeout=10)
    account_ok = mysql_dao.account_count(nickname) == 1
    archived = wait_until(lambda: mysql_dao.count_by_nickname(nickname) >= 1, timeout=15)

    ok = sent.status_code == 200 and history.status_code == 503 and bool(flag) and account_ok and bool(archived)
    record(
        "故障-降级",
        "MySQL 不可用降级",
        ok,
        f"登录降级放行、发送 {sent.status_code}、历史 {history.status_code}、页面降级标记={flag}，"
        f"恢复后账号补写={account_ok}、消息归档={bool(archived)}",
    )


# ---------------------------------------------------------------------------
# N4 前置：归档中断恢复（模拟消息停在 processing 列表时进程被杀）
# ---------------------------------------------------------------------------
def test_archive_recovery(stop_event):
    stop_event.set()
    time.sleep(2.5)  # 等待阻塞中的 BRPOPLPUSH 超时退出

    seq = int(get_redis().incr(redis_dao.K_SEQ))
    msg = {
        "seq": seq,
        "id": str(uuid.uuid4()),
        "nick": "recovery",
        "content": "归档中断恢复验证 " + uuid.uuid4().hex,
        "ts": int(time.time() * 1000),
    }
    get_redis().rpush(redis_dao.K_ARCHIVE_PROCESSING, json.dumps(msg, ensure_ascii=False))
    in_processing = int(get_redis().llen(redis_dao.K_ARCHIVE_PROCESSING))

    recovered = redis_dao.archive_recover()
    in_queue = int(get_redis().llen(redis_dao.K_ARCHIVE_QUEUE))
    archived = False
    for _ in range(6):
        if archive_service.archive_once(timeout=1):
            pass
        if mysql_dao.message_exists(msg["id"]):
            archived = True
            break
        time.sleep(0.3)

    record(
        "N4-恢复",
        "归档中断恢复",
        in_processing == 1 and recovered >= 1 and in_queue >= 1 and archived,
        f"processing 中 {in_processing} 条，退回队列 {recovered} 条，最终落库={archived}，幂等键可查",
    )


# ---------------------------------------------------------------------------
# N4：清空 Redis 后重建，对账差异必须为 0
# ---------------------------------------------------------------------------
def test_rebuild_and_reconcile():
    before_accounts = len(mysql_dao.list_nicknames())
    before_messages = mysql_dao.count_messages()

    get_redis().flushdb()
    empty_after_flush = redis_dao.hot_length() == 0 and len(redis_dao.nickname_members()) == 0

    info = rebuild_service.rebuild_redis()
    report = rebuild_service.reconcile()

    expected_hot = min(200, before_messages)
    record(
        "N4-重建",
        "清空 Redis 后重建",
        empty_after_flush and info["hot_messages"] == expected_hot and report["ok"],
        f"清空后为空={empty_after_flush}，重建昵称 {info['nicknames']}/{before_accounts}、热窗口 {info['hot_messages']} 条，"
        f"对账差异 {report['total_diff']}",
    )


# ---------------------------------------------------------------------------
# 启动 / 汇总
# ---------------------------------------------------------------------------
def main():
    """启动测试服务器与后台 Worker，依次执行全部验收用例并汇总。"""
    if not ping_mysql():
        print("MySQL 连接失败：请先执行 sql/init.sql 并确认 .env 中的账号口令。")
        return 2
    try:
        get_redis().ping()
    except Exception as exc:
        print(f"Redis 连接失败：{exc}")
        return 2

    # 用 5001 端口另起测试服务，避免占用正在运行的 5000 开发服务
    app = create_app()
    logging.getLogger("werkzeug").setLevel(logging.ERROR)
    server = make_server(HOST, PORT, app, threaded=True)
    server_thread = threading.Thread(target=server.serve_forever, daemon=True)
    server_thread.start()
    stop_event, _threads = archive_service.start_background_jobs()

    ok = wait_until(
        lambda: requests.get(BASE + "/login", timeout=2).status_code == 200, timeout=10
    )
    if not ok:
        print("Flask 启动失败")
        return 2

    print("=" * 72)
    print("项目一验收开始：F1-F7 / N1-N4")
    print("=" * 72)

    try:
        test_login_concurrency()
        test_session_expiry()
        test_rate_limit()
        test_online_presence()
        test_paging_and_hot_window()
        test_performance()
        test_mysql_degraded()
        test_archive_recovery(stop_event)
        test_rebuild_and_reconcile()
    finally:
        server.shutdown()

    passed = sum(1 for item in RESULTS if item["pass"])
    total = len(RESULTS)
    print("=" * 72)
    print(f"验收结果：{passed}/{total} 通过")
    for item in RESULTS:
        if not item["pass"]:
            print(f"  未通过：{item['code']} {item['name']} - {item['detail']}")
    print("=" * 72)
    return 0 if passed == total else 1


if __name__ == "__main__":
    sys.exit(main())
