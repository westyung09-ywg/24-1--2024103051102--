"""路由层：只做参数校验、渲染与调用服务，不出现任何 Redis / MySQL 客户端。"""
import logging
from functools import wraps

from flask import (
    Blueprint,
    g,
    jsonify,
    redirect,
    render_template,
    request,
    url_for,
)

from .config import Config
from .services import (
    auth_service,
    chat_service,
    presence_service,
    rebuild_service,
    system_service,
)

log = logging.getLogger(__name__)

bp = Blueprint("main", __name__)
COOKIE_NAME = "chat_token"


def _client_ip() -> str:
    """取真实客户端 IP：优先使用反向代理写入的 X-Forwarded-For 第一个地址。"""
    forwarded = request.headers.get("X-Forwarded-For", "")
    if forwarded:
        return forwarded.split(",")[0].strip()
    return request.remote_addr or ""


def login_required(view):
    """登录校验装饰器：页面请求跳登录页，API 请求返回 401。

    这里只校验、不续期，避免前端 3 秒轮询把 30 分钟会话无限延长。
    """

    @wraps(view)
    def wrapped(*args, **kwargs):
        token = request.cookies.get(COOKIE_NAME)
        nickname = auth_service.current_nickname(token)
        if not nickname:
            if request.path.startswith("/api/"):
                return jsonify({"ok": False, "error": "未登录或会话已过期"}), 401
            return redirect(url_for("main.login_page"))
        # 将登录态放进 Flask 的请求上下文，供后续视图直接使用
        g.nickname = nickname
        g.token = token
        return view(*args, **kwargs)

    return wrapped


# ---------------------------------------------------------------------------
# 页面
# ---------------------------------------------------------------------------
@bp.get("/")
def index():
    """根路径按登录态分流：已登录进聊天室，否则去登录页。"""
    token = request.cookies.get(COOKIE_NAME)
    if auth_service.current_nickname(token):
        return redirect(url_for("main.chat"))
    return redirect(url_for("main.login_page"))


@bp.get("/login")
def login_page():
    """登录页；已有有效令牌时不再重复登录。"""
    token = request.cookies.get(COOKIE_NAME)
    if auth_service.current_nickname(token):
        return redirect(url_for("main.chat"))
    return render_template("login.html")


@bp.post("/login")
def login():
    """处理登录表单：服务层负责原子占位与落库，这里只做结果映射。"""
    nickname = request.form.get("nickname", "")
    try:
        token = auth_service.login(nickname, _client_ip())
    except auth_service.InvalidNickname as exc:
        # 昵称为空或超过 32 字符
        return render_template("login.html", error=str(exc), nickname=nickname), 400
    except auth_service.DuplicateNickname as exc:
        # Redis 原子占位失败，或 MySQL 唯一索引兜底拦截
        return render_template("login.html", error=str(exc), nickname=nickname), 409

    response = redirect(url_for("main.chat"))
    response.set_cookie(
        COOKIE_NAME,
        token,
        # Cookie 只负责携带令牌，真正的 30 分钟过期由 Redis TTL 裁决
        max_age=7 * 24 * 3600,
        httponly=True,
        samesite="Lax",
    )
    return response


@bp.get("/chat")
@login_required
def chat():
    """聊天室页面：进入页面本身算一次真实操作，续期会话并刷新在线时间。"""
    auth_service.refresh_session(g.token)
    presence_service.touch(g.nickname)
    return render_template(
        "chat.html",
        nickname=g.nickname,
        degraded=system_service.is_degraded(),
        max_length=Config.MAX_MESSAGE_LENGTH,
        first_screen=Config.FIRST_SCREEN_SIZE,
    )


@bp.post("/logout")
@login_required
def logout():
    """退出：删除 Redis 会话与在线状态，写登出审计，并清除 Cookie。"""
    auth_service.logout(g.nickname, g.token, _client_ip())
    response = redirect(url_for("main.login_page"))
    response.delete_cookie(COOKIE_NAME)
    return response


# ---------------------------------------------------------------------------
# JSON API
# ---------------------------------------------------------------------------
@bp.get("/api/messages")
@login_required
def api_messages():
    """读最近消息：优先 Redis 热窗口，limit 限制在 1-50，防止一次拉取过多。"""
    try:
        limit = int(request.args.get("limit", Config.FIRST_SCREEN_SIZE))
    except ValueError:
        limit = Config.FIRST_SCREEN_SIZE
    limit = max(1, min(limit, 50))
    messages = chat_service.get_hot_messages(limit)
    return jsonify({"ok": True, "messages": messages, "degraded": system_service.is_degraded()})


@bp.post("/api/messages")
@login_required
def api_send_message():
    """发送消息：只写 Redis 热区并立即返回，落库由后台 Worker 异步完成。"""
    payload = request.get_json(silent=True) or {}
    try:
        message = chat_service.send_message(g.nickname, payload.get("content", ""))
    except chat_service.RateLimited as exc:
        # 120 秒内相同内容重复发送，返回剩余等待秒数
        response = jsonify(
            {
                "ok": False,
                "error": f"相同内容发送过于频繁，请 {exc.retry_after} 秒后再试",
                "retry_after": exc.retry_after,
            }
        )
        return response, 429
    except chat_service.MessageError as exc:
        # 内容为空或超过 500 字
        return jsonify({"ok": False, "error": str(exc)}), 400

    # 发送属于真实操作，续期会话并刷新在线活跃时间
    auth_service.refresh_session(g.token)
    presence_service.touch(g.nickname)
    return jsonify({"ok": True, "message": message, "degraded": system_service.is_degraded()})


@bp.get("/api/history")
@login_required
def api_history():
    """历史消息按 seq 游标向前翻页，直查 MySQL，不走 Redis 缓存。"""
    before_seq = request.args.get("before_seq")
    try:
        before_seq = int(before_seq) if before_seq not in (None, "", "null") else None
        limit = int(request.args.get("limit", Config.HISTORY_PAGE_SIZE))
    except ValueError:
        return jsonify({"ok": False, "error": "分页参数不合法"}), 400

    try:
        data = chat_service.get_history(before_seq, limit)
    except Exception:
        # MySQL 故障：标记降级让页面显示横幅，并返回 503 而不是 500
        log.exception("历史消息查询失败")
        system_service.mark_degraded()
        return jsonify({"ok": False, "error": "历史消息暂不可用（MySQL 未连接）"}), 503

    # 翻页是用户主动操作，续期会话
    auth_service.refresh_session(g.token)
    presence_service.touch(g.nickname)
    return jsonify({"ok": True, **data})


@bp.get("/api/online")
@login_required
def api_online():
    """在线成员列表；服务层会顺手剔除超过 10 分钟无活动的成员。"""
    users = presence_service.online_users()
    return jsonify({"ok": True, "count": len(users), "users": users})


@bp.post("/api/heartbeat")
@login_required
def api_heartbeat():
    """仅在用户有真实操作时由前端调用：续期会话并刷新在线活跃时间。"""
    auth_service.refresh_session(g.token)
    presence_service.touch(g.nickname)
    return jsonify({"ok": True, "count": presence_service.online_count()})


@bp.get("/api/stats")
@login_required
def api_stats():
    """运行状态面板：热窗口长度、待归档数、在线人数、Redis key 数与 MySQL 连通性。"""
    return jsonify({"ok": True, **system_service.runtime_stats()})


@bp.get("/api/reconcile")
@login_required
def api_reconcile():
    """两库对账接口：返回昵称集合与最近 200 条消息的差异清单。"""
    try:
        return jsonify({"ok": True, "report": rebuild_service.reconcile()})
    except Exception:
        log.exception("对账失败")
        return jsonify({"ok": False, "error": "对账失败，请检查服务状态"}), 503
