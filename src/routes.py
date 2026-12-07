"""路由层：只做参数校验、渲染与调用服务，不出现任何 Redis / MySQL 客户端。"""
import logging
from functools import wraps

from flask import (
    Blueprint,
    g,
    jsonify,
    make_response,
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
    forwarded = request.headers.get("X-Forwarded-For", "")
    if forwarded:
        return forwarded.split(",")[0].strip()
    return request.remote_addr or ""


def login_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        token = request.cookies.get(COOKIE_NAME)
        nickname = auth_service.current_nickname(token)
        if not nickname:
            if request.path.startswith("/api/"):
                return jsonify({"ok": False, "error": "未登录或会话已过期"}), 401
            return redirect(url_for("main.login_page"))
        g.nickname = nickname
        g.token = token
        # 注意：后台轮询不续期，只有真实用户操作才刷新会话与在线状态
        return view(*args, **kwargs)

    return wrapped


# ---------------------------------------------------------------------------
# 页面
# ---------------------------------------------------------------------------
@bp.get("/")
def index():
    token = request.cookies.get(COOKIE_NAME)
    if auth_service.current_nickname(token):
        return redirect(url_for("main.chat"))
    return redirect(url_for("main.login_page"))


@bp.get("/login")
def login_page():
    token = request.cookies.get(COOKIE_NAME)
    if auth_service.current_nickname(token):
        return redirect(url_for("main.chat"))
    return render_template("login.html")


@bp.post("/login")
def login():
    nickname = request.form.get("nickname", "")
    try:
        token = auth_service.login(nickname, _client_ip())
    except auth_service.InvalidNickname as exc:
        return render_template("login.html", error=str(exc), nickname=nickname), 400
    except auth_service.DuplicateNickname as exc:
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
    payload = request.get_json(silent=True) or {}
    try:
        message = chat_service.send_message(g.nickname, payload.get("content", ""))
    except chat_service.RateLimited as exc:
        response = jsonify(
            {
                "ok": False,
                "error": f"相同内容发送过于频繁，请 {exc.retry_after} 秒后再试",
                "retry_after": exc.retry_after,
            }
        )
        return response, 429
    except chat_service.MessageError as exc:
        return jsonify({"ok": False, "error": str(exc)}), 400

    auth_service.refresh_session(g.token)
    presence_service.touch(g.nickname)
    return jsonify({"ok": True, "message": message, "degraded": system_service.is_degraded()})


@bp.get("/api/history")
@login_required
def api_history():
    before_seq = request.args.get("before_seq")
    try:
        before_seq = int(before_seq) if before_seq not in (None, "", "null") else None
        limit = int(request.args.get("limit", Config.HISTORY_PAGE_SIZE))
    except ValueError:
        return jsonify({"ok": False, "error": "分页参数不合法"}), 400

    try:
        data = chat_service.get_history(before_seq, limit)
    except Exception:
        log.exception("历史消息查询失败")
        system_service.mark_degraded()
        return jsonify({"ok": False, "error": "历史消息暂不可用（MySQL 未连接）"}), 503
    auth_service.refresh_session(g.token)
    presence_service.touch(g.nickname)
    return jsonify({"ok": True, **data})


@bp.get("/api/online")
@login_required
def api_online():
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
    return jsonify({"ok": True, **system_service.runtime_stats()})


@bp.get("/api/reconcile")
@login_required
def api_reconcile():
    try:
        return jsonify({"ok": True, "report": rebuild_service.reconcile()})
    except Exception:
        log.exception("对账失败")
        return jsonify({"ok": False, "error": "对账失败，请检查服务状态"}), 503
