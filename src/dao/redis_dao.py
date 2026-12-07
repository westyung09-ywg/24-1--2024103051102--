"""Redis 热区访问：所有 key 在此登记，命名统一使用 chat: 前缀。

key 清单见 docs/数据架构.md，与指导书 5.2 的六类 key 一一对应。
"""
import json
import time

from ..config import Config
from ..extensions import get_redis

PREFIX = "chat:"
K_NICKNAMES = PREFIX + "nicknames"          # 集合：昵称原子占用
K_SESSION = PREFIX + "session:"             # 字符串：会话令牌 -> 昵称
K_HOT = PREFIX + "hot"                      # 列表：最近 200 条消息（新消息在表头）
K_ONLINE = PREFIX + "online"                # 集合：在线昵称
K_ACTIVE = PREFIX + "active"                # 哈希：昵称 -> 最近活跃时间戳
K_RATE = PREFIX + "ratelimit:"              # 字符串：昵称+内容哈希 -> 120 秒
K_SEQ = PREFIX + "msg:seq"                  # 字符串：全局消息序号
K_ARCHIVE_QUEUE = PREFIX + "archive:queue"        # 列表：待归档
K_ARCHIVE_PROCESSING = PREFIX + "archive:processing"  # 列表：归档中
K_DEGRADED = PREFIX + "status:degraded"     # 字符串：MySQL 降级标记（60 秒）
K_PENDING_ACCOUNTS = PREFIX + "pending:accounts"  # 集合：降级期间待补写账号

# ---------------------------------------------------------------------------
# Lua：发送消息 = 限流判定 + 序号分配 + 热窗口写入 + 归档入队，单次原子完成
# KEYS: rate, hot, queue, seq
# ARGV: nick, content, idem, ts_ms, ttl, hot_limit
# 返回: {1, seq} 成功；{-1, ttl} 被限流；{-2} 序号 key 缺失需初始化
# ---------------------------------------------------------------------------
_LUA_SEND = """
if redis.call('EXISTS', KEYS[4]) == 0 then
  return {-2}
end
local ok = redis.call('SET', KEYS[1], '1', 'NX', 'EX', tonumber(ARGV[5]))
if not ok then
  local ttl = redis.call('TTL', KEYS[1])
  if ttl < 0 then ttl = tonumber(ARGV[5]) end
  return {-1, ttl}
end
local seq = redis.call('INCR', KEYS[4])
local msg = cjson.encode({seq = seq, id = ARGV[3], nick = ARGV[1],
                         content = ARGV[2], ts = tonumber(ARGV[4])})
redis.call('LPUSH', KEYS[2], msg)
redis.call('LTRIM', KEYS[2], 0, tonumber(ARGV[6]) - 1)
redis.call('RPUSH', KEYS[3], msg)
return {1, seq}
"""

# 仅在热窗口为空时回填，避免把全量历史灌回内存；ARGV 为旧->新排列，最后一项是上限
_LUA_REBUILD_HOT = """
if redis.call('LLEN', KEYS[1]) == 0 then
  local n = #ARGV - 1
  for i = 1, n do
    redis.call('LPUSH', KEYS[1], ARGV[i])
  end
  redis.call('LTRIM', KEYS[1], 0, tonumber(ARGV[#ARGV]) - 1)
  return 1
end
return 0
"""

_LUA_ENSURE_SEQ = """
if redis.call('EXISTS', KEYS[1]) == 0 then
  redis.call('SET', KEYS[1], ARGV[1])
end
return tonumber(redis.call('GET', KEYS[1]))
"""

_LUA_RAISE_SEQ = """
local cur = tonumber(redis.call('GET', KEYS[1]) or '0')
local m = tonumber(ARGV[1])
if m > cur then
  redis.call('SET', KEYS[1], m)
  return m
end
return cur
"""

_LUA_ARCHIVE_BATCH = """
local out = {}
for i = 1, tonumber(ARGV[1]) do
  local v = redis.call('RPOPLPUSH', KEYS[1], KEYS[2])
  if not v then break end
  out[#out + 1] = v
end
return out
"""

_scripts = {}


def _script(name: str, body: str):
    if name not in _scripts:
        _scripts[name] = get_redis().register_script(body)
    return _scripts[name]


# ---------------------------------------------------------------------------
# 昵称占用
# ---------------------------------------------------------------------------
def claim_nickname(nickname: str) -> bool:
    """SADD 返回 1 表示占用成功；判定与写入是同一条命令。"""
    return get_redis().sadd(K_NICKNAMES, nickname) == 1


def release_nickname(nickname: str) -> None:
    get_redis().srem(K_NICKNAMES, nickname)


def nickname_members() -> set:
    return set(get_redis().smembers(K_NICKNAMES))


def rebuild_nicknames(nicknames) -> int:
    r = get_redis()
    pipe = r.pipeline()
    pipe.delete(K_NICKNAMES)
    chunk = []
    count = 0
    for name in nicknames:
        chunk.append(name)
        count += 1
        if len(chunk) >= 500:
            pipe.sadd(K_NICKNAMES, *chunk)
            chunk = []
    if chunk:
        pipe.sadd(K_NICKNAMES, *chunk)
    pipe.execute()
    return count


# ---------------------------------------------------------------------------
# 会话令牌
# ---------------------------------------------------------------------------
def create_session(token: str, nickname: str) -> None:
    get_redis().setex(K_SESSION + token, Config.SESSION_TTL_SECONDS, nickname)


def get_session(token: str):
    return get_redis().get(K_SESSION + token)


def refresh_session(token: str) -> None:
    get_redis().expire(K_SESSION + token, Config.SESSION_TTL_SECONDS)


def delete_session(token: str) -> None:
    get_redis().delete(K_SESSION + token)


# ---------------------------------------------------------------------------
# 消息序号
# ---------------------------------------------------------------------------
def ensure_seq(floor: int) -> int:
    return int(_script("ensure_seq", _LUA_ENSURE_SEQ)(keys=[K_SEQ], args=[int(floor)]))


def raise_seq(max_seq: int) -> int:
    return int(_script("raise_seq", _LUA_RAISE_SEQ)(keys=[K_SEQ], args=[int(max_seq)]))


def current_seq() -> int:
    return int(get_redis().get(K_SEQ) or 0)


# ---------------------------------------------------------------------------
# 发送消息
# ---------------------------------------------------------------------------
def rate_key(nickname: str, content: str) -> str:
    import hashlib

    digest = hashlib.sha1(content.encode("utf-8")).hexdigest()[:20]
    return f"{K_RATE}{nickname}:{digest}"


def send_message(nickname: str, content: str, idem: str):
    """返回 (code, value)：成功 (1, seq)，限流 (-1, 剩余秒数)，需初始化 (-2, None)。"""
    result = _script("send", _LUA_SEND)(
        keys=[rate_key(nickname, content), K_HOT, K_ARCHIVE_QUEUE, K_SEQ],
        args=[
            nickname,
            content,
            idem,
            int(time.time() * 1000),
            Config.RATE_LIMIT_SECONDS,
            Config.HOT_WINDOW_SIZE,
        ],
    )
    code = int(result[0])
    value = result[1] if len(result) > 1 else None
    return code, value


# ---------------------------------------------------------------------------
# 热窗口
# ---------------------------------------------------------------------------
def hot_messages(limit: int):
    items = get_redis().lrange(K_HOT, 0, max(limit, 0) - 1)
    result = []
    for raw in items:
        try:
            result.append(json.loads(raw))
        except (ValueError, TypeError):
            continue
    return result


def hot_length() -> int:
    return int(get_redis().llen(K_HOT))


def refill_hot(rows) -> bool:
    """rows 为旧->新排列的 dict 列表；仅在热窗口为空时回填。"""
    if not rows:
        return False
    args = [json.dumps(row, ensure_ascii=False) for row in rows]
    args.append(str(Config.HOT_WINDOW_SIZE))
    return bool(_script("rebuild_hot", _LUA_REBUILD_HOT)(keys=[K_HOT], args=args))


def rebuild_hot(rows) -> int:
    """强制重建（重建脚本使用）：先删后按旧->新 LPUSH。"""
    r = get_redis()
    pipe = r.pipeline()
    pipe.delete(K_HOT)
    for row in rows:
        pipe.lpush(K_HOT, json.dumps(row, ensure_ascii=False))
    pipe.ltrim(K_HOT, 0, Config.HOT_WINDOW_SIZE - 1)
    pipe.execute()
    return len(rows)


# ---------------------------------------------------------------------------
# 在线状态
# ---------------------------------------------------------------------------
def touch_online(nickname: str, now: float = None) -> None:
    now = now or time.time()
    pipe = get_redis().pipeline()
    pipe.sadd(K_ONLINE, nickname)
    pipe.hset(K_ACTIVE, nickname, int(now))
    pipe.execute()


def remove_online(nickname: str) -> None:
    pipe = get_redis().pipeline()
    pipe.srem(K_ONLINE, nickname)
    pipe.hdel(K_ACTIVE, nickname)
    pipe.execute()


def online_snapshot(timeout: int = None):
    """返回在线昵称列表，并顺手剔除超时成员。"""
    timeout = timeout or Config.ONLINE_TIMEOUT_SECONDS
    r = get_redis()
    pipe = r.pipeline()
    pipe.smembers(K_ONLINE)
    pipe.hgetall(K_ACTIVE)
    members, actives = pipe.execute()
    now = time.time()
    valid, stale = [], []
    for nick in members:
        ts = int(actives.get(nick, 0) or 0)
        if now - ts <= timeout:
            valid.append(nick)
        else:
            stale.append(nick)
    for nick in stale:
        r.srem(K_ONLINE, nick)
        r.hdel(K_ACTIVE, nick)
    return sorted(valid)


def cleanup_online(timeout: int = None) -> int:
    timeout = timeout or Config.ONLINE_TIMEOUT_SECONDS
    r = get_redis()
    actives = r.hgetall(K_ACTIVE)
    now = time.time()
    stale = [nick for nick, ts in actives.items() if now - int(ts or 0) > timeout]
    if stale:
        pipe = r.pipeline()
        for nick in stale:
            pipe.srem(K_ONLINE, nick)
            pipe.hdel(K_ACTIVE, nick)
        pipe.execute()
    return len(stale)


# ---------------------------------------------------------------------------
# 归档队列（可靠队列：先入 processing，落库成功后再确认）
# ---------------------------------------------------------------------------
def archive_pop(timeout: int = 2):
    return get_redis().brpoplpush(K_ARCHIVE_QUEUE, K_ARCHIVE_PROCESSING, timeout)


def archive_take_batch(limit: int = 99):
    """从队列再原子搬 limit 条到 processing，返回原始 JSON 列表。"""
    if limit <= 0:
        return []
    return _script("archive_batch", _LUA_ARCHIVE_BATCH)(
        keys=[K_ARCHIVE_QUEUE, K_ARCHIVE_PROCESSING], args=[int(limit)]
    )


def archive_ack_many(raws) -> None:
    if not raws:
        return
    pipe = get_redis().pipeline()
    for raw in raws:
        pipe.lrem(K_ARCHIVE_PROCESSING, 1, raw)
    pipe.execute()


def archive_requeue_many(raws) -> None:
    if not raws:
        return
    pipe = get_redis().pipeline()
    for raw in raws:
        pipe.lrem(K_ARCHIVE_PROCESSING, 1, raw)
        pipe.rpush(K_ARCHIVE_QUEUE, raw)
    pipe.execute()


def archive_recover() -> int:
    """进程启动时把 processing 中未确认的消息退回队列，防止归档中断丢失。"""
    r = get_redis()
    items = r.lrange(K_ARCHIVE_PROCESSING, 0, -1)
    if items:
        pipe = r.pipeline()
        for raw in items:
            pipe.rpush(K_ARCHIVE_QUEUE, raw)
        pipe.delete(K_ARCHIVE_PROCESSING)
        pipe.execute()
    return len(items)


def queue_length() -> int:
    r = get_redis()
    return int(r.llen(K_ARCHIVE_QUEUE)) + int(r.llen(K_ARCHIVE_PROCESSING))


def pending_messages() -> list:
    """队列中尚未落库的消息（用于对账时剔除）。"""
    r = get_redis()
    raws = r.lrange(K_ARCHIVE_QUEUE, 0, -1) + r.lrange(K_ARCHIVE_PROCESSING, 0, -1)
    result = []
    for raw in raws:
        try:
            result.append(json.loads(raw))
        except (ValueError, TypeError):
            continue
    return result


# ---------------------------------------------------------------------------
# 降级标记与降级期间待补写账号
# ---------------------------------------------------------------------------
def mark_degraded(seconds: int = 60) -> None:
    get_redis().setex(K_DEGRADED, seconds, "1")


def is_degraded() -> bool:
    return bool(get_redis().exists(K_DEGRADED))


def add_pending_account(nickname: str) -> None:
    get_redis().sadd(K_PENDING_ACCOUNTS, nickname)


def pending_accounts() -> set:
    return set(get_redis().smembers(K_PENDING_ACCOUNTS))


def remove_pending_account(nickname: str) -> None:
    get_redis().srem(K_PENDING_ACCOUNTS, nickname)


def dbsize() -> int:
    return int(get_redis().dbsize())
