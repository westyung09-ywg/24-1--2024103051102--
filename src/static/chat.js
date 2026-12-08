(function () {
  "use strict";

  const root = document.getElementById("chat-root");
  if (!root) return;

  const NICKNAME = root.dataset.nickname || "";
  const MAX_LENGTH = parseInt(root.dataset.maxLength || "500", 10);

  const listEl = document.getElementById("message-list");
  const emptyEl = document.getElementById("empty-state");
  const scrollEl = document.getElementById("message-scroll");
  const inputEl = document.getElementById("message-input");
  const sendBtn = document.getElementById("send-btn");
  const counterEl = document.getElementById("char-counter");
  const loadOlderBtn = document.getElementById("load-older");
  const onlineListEl = document.getElementById("online-list");
  const onlineCountEl = document.getElementById("online-count");
  const onlineBadgeEl = document.getElementById("online-badge");
  const bannerEl = document.getElementById("degraded-banner");
  const toastStack = document.getElementById("toast-stack");

  const statHot = document.getElementById("stat-hot");
  const statQueue = document.getElementById("stat-queue");
  const statKeys = document.getElementById("stat-keys");
  const statMysql = document.getElementById("stat-mysql");
  const refreshStatsBtn = document.getElementById("refresh-stats");

  // seen 按 seq 去重；oldestSeq 作为向前翻页游标，newestSeq 用于轮询增量
  const seen = new Set();
  let oldestSeq = null;
  let newestSeq = 0;
  let loadingOlder = false;
  let noMoreHistory = false;
  let sending = false;
  // 只有真实用户活动才置 true，心跳据此续期会话，避免空转轮询保活
  let activityPending = false;
  // 在线成员签名：列表没变化时不重建 DOM
  let onlineSignature = null;

  /* ------------------------------ 工具 ------------------------------ */
  function toast(message, type) {
    const el = document.createElement("div");
    el.className = "toast" + (type ? " " + type : "");
    el.textContent = message;
    toastStack.appendChild(el);
    setTimeout(function () {
      el.style.opacity = "0";
      el.style.transition = "opacity .25s";
      setTimeout(function () { el.remove(); }, 260);
    }, 3200);
  }

  function showBanner() {
    bannerEl.classList.remove("hidden");
  }

  function formatTime(ts) {
    const d = new Date(ts);
    if (Number.isNaN(d.getTime())) return "";
    const pad = function (n) { return String(n).padStart(2, "0"); };
    return pad(d.getHours()) + ":" + pad(d.getMinutes()) + ":" + pad(d.getSeconds());
  }

  function isNearBottom() {
    return scrollEl.scrollHeight - scrollEl.scrollTop - scrollEl.clientHeight < 90;
  }

  function scrollToBottom(smooth) {
    scrollEl.scrollTo({ top: scrollEl.scrollHeight, behavior: smooth ? "smooth" : "auto" });
  }

  function toggleEmpty() {
    emptyEl.style.display = seen.size === 0 ? "grid" : "none";
  }

  async function getJSON(url) {
    const res = await fetch(url, { headers: { Accept: "application/json" } });
    if (res.status === 401) {
      // 会话过期统一跳登录页，避免每个接口各自处理
      window.location.href = "/login";
      return null;
    }
    return res.json();
  }

  /* ------------------------------ 渲染消息 ------------------------------ */
  function buildMessage(msg) {
    // 轮询与发送响应可能拿到同一条消息，用 seq 去重
    if (seen.has(msg.seq)) return null;
    seen.add(msg.seq);

    const own = msg.nick === NICKNAME;
    const item = document.createElement("div");
    item.className = "message" + (own ? " own" : "");
    item.dataset.seq = msg.seq;

    const avatar = document.createElement("div");
    avatar.className = "avatar";
    avatar.textContent = (msg.nick || "?").slice(0, 1).toUpperCase();

    const wrap = document.createElement("div");
    wrap.className = "bubble-wrap";

    const meta = document.createElement("div");
    meta.className = "meta";
    meta.textContent = msg.nick + " · " + formatTime(msg.ts);

    const bubble = document.createElement("div");
    bubble.className = "bubble";
    // 用 textContent 而不是 innerHTML，天然避免消息内容里的 HTML 被解析（XSS）
    bubble.textContent = msg.content;

    wrap.appendChild(meta);
    wrap.appendChild(bubble);
    item.appendChild(avatar);
    item.appendChild(wrap);

    oldestSeq = oldestSeq === null ? msg.seq : Math.min(oldestSeq, msg.seq);
    newestSeq = Math.max(newestSeq, msg.seq);
    return item;
  }

  function appendMessage(msg, autoScroll) {
    const el = buildMessage(msg);
    if (!el) return false;
    listEl.appendChild(el);
    toggleEmpty();
    if (autoScroll) scrollToBottom(true);
    return true;
  }

  /* ------------------------------ 加载数据 ------------------------------ */
  async function loadInitial() {
    const data = await getJSON("/api/messages?limit=20");
    if (!data) return;
    if (data.degraded) showBanner();

    // 热窗口按新->旧存储，首屏渲染前翻转成旧->新
    const messages = (data.messages || []).slice().sort(function (a, b) { return a.seq - b.seq; });
    messages.forEach(function (msg) { appendMessage(msg, false); });
    toggleEmpty();
    scrollToBottom(false);
  }

  async function pollNewMessages() {
    // 页面在后台时不轮询，减少无意义请求；回到前台由 visibilitychange 触发
    if (document.hidden) return;
    try {
      const data = await getJSON("/api/messages?limit=20");
      if (!data || !data.ok) return;
      if (data.degraded) showBanner();
      // 只追加比当前最新序号更大的消息，防止重复渲染
      const fresh = (data.messages || [])
        .filter(function (msg) { return msg.seq > newestSeq; })
        .sort(function (a, b) { return a.seq - b.seq; });
      if (!fresh.length) return;
      // 用户原本就在底部时才自动滚到底，避免打断向上翻看历史
      const stick = isNearBottom();
      fresh.forEach(function (msg) { appendMessage(msg, false); });
      if (stick) scrollToBottom(true);
    } catch (err) {
      /* 轮询失败静默重试 */
    }
  }

  async function loadOlder() {
    if (loadingOlder || noMoreHistory) return;
    loadingOlder = true;
    loadOlderBtn.disabled = true;

    const query = oldestSeq === null
      ? "/api/history?limit=20"
      : "/api/history?before_seq=" + oldestSeq + "&limit=20";

    try {
      const res = await fetch(query, { headers: { Accept: "application/json" } });
      if (res.status === 401) { window.location.href = "/login"; return; }
      const data = await res.json();
      if (!res.ok || !data.ok) {
        if (res.status === 503) showBanner();
        toast(data.error || "历史消息加载失败", "error");
        return;
      }

      const rows = (data.messages || []).sort(function (a, b) { return a.seq - b.seq; });
      // 记录插入前的高度，插入后补偿 scrollTop，保持用户当前阅读位置不跳动
      const beforeHeight = scrollEl.scrollHeight;
      const beforeTop = scrollEl.scrollTop;

      const frag = document.createDocumentFragment();
      rows.forEach(function (msg) {
        const el = buildMessage(msg);
        if (el) frag.appendChild(el);
      });
      if (frag.childNodes.length) {
        listEl.insertBefore(frag, listEl.firstChild);
        scrollEl.scrollTop = beforeTop + (scrollEl.scrollHeight - beforeHeight);
      }

      toggleEmpty();
      if (!data.has_more) {
        noMoreHistory = true;
        loadOlderBtn.disabled = true;
        loadOlderBtn.textContent = "已到最早消息";
        toast("已经到最早的聊天记录了");
      }
    } catch (err) {
      toast("历史消息加载失败，请检查服务状态", "error");
    } finally {
      loadingOlder = false;
      if (!noMoreHistory) loadOlderBtn.disabled = false;
    }
  }

  /* ------------------------------ 发送消息 ------------------------------ */
  function updateCounter() {
    const len = inputEl.value.length;
    counterEl.textContent = len + " / " + MAX_LENGTH;
    counterEl.classList.toggle("warn", len > MAX_LENGTH * 0.85 && len <= MAX_LENGTH);
    counterEl.classList.toggle("danger", len > MAX_LENGTH);
  }

  async function sendMessage() {
    if (sending) return;
    const content = inputEl.value.trim();
    if (!content) { inputEl.focus(); return; }
    if (content.length > MAX_LENGTH) {
      toast("单条消息不能超过 " + MAX_LENGTH + " 字", "warn");
      return;
    }

    sending = true;
    sendBtn.disabled = true;
    try {
      const res = await fetch("/api/messages", {
        method: "POST",
        headers: { "Content-Type": "application/json", Accept: "application/json" },
        body: JSON.stringify({ content: content })
      });
      if (res.status === 401) { window.location.href = "/login"; return; }
      const data = await res.json().catch(function () { return { ok: false, error: "响应解析失败" }; });

      if (res.status === 429) {
        // 服务端 120 秒同内容限流，直接展示剩余等待时间
        toast(data.error || "发送过于频繁，请稍后再试", "warn");
        return;
      }
      if (!res.ok || !data.ok) {
        toast(data.error || "发送失败", "error");
        return;
      }

      inputEl.value = "";
      inputEl.style.height = "auto";
      updateCounter();
      appendMessage(data.message, true);
      if (data.degraded) showBanner();
    } catch (err) {
      toast("网络异常，请稍后重试", "error");
    } finally {
      sending = false;
      sendBtn.disabled = false;
      inputEl.focus();
    }
  }

  /* ------------------------------ 在线与状态 ------------------------------ */
  async function refreshOnline() {
    try {
      const data = await getJSON("/api/online");
      if (!data || !data.ok) return;
      onlineCountEl.textContent = data.count;
      onlineBadgeEl.textContent = data.count;

      // 成员列表没变化时直接返回，减少 10 秒轮询造成的列表闪烁
      const signature = data.users.join("|");
      if (signature === onlineSignature) return;
      onlineSignature = signature;

      onlineListEl.innerHTML = "";
      if (!data.users.length) {
        const li = document.createElement("li");
        li.className = "muted";
        li.textContent = "暂无在线成员";
        onlineListEl.appendChild(li);
        return;
      }
      data.users.forEach(function (name) {
        const li = document.createElement("li");
        li.textContent = name;
        onlineListEl.appendChild(li);
      });
    } catch (err) { /* 静默 */ }
  }

  async function refreshStats() {
    try {
      const data = await getJSON("/api/stats");
      if (!data || !data.ok) return;
      statHot.textContent = data.hot_length + " / 200";
      statQueue.textContent = String(data.archive_queue);
      statKeys.textContent = String(data.redis_keys);
      statMysql.textContent = data.mysql_ok ? "已连接" : "不可用";
      statMysql.className = data.mysql_ok ? "ok" : "bad";
      if (!data.mysql_ok || data.degraded) showBanner();
    } catch (err) { /* 静默 */ }
  }

  async function heartbeat() {
    // 没有真实活动就不续期，30 分钟无操作会自然退出
    if (document.hidden || !activityPending) return;
    activityPending = false;
    try {
      await fetch("/api/heartbeat", { method: "POST", headers: { Accept: "application/json" } });
    } catch (err) { /* 静默 */ }
  }

  /* ------------------------------ 事件绑定 ------------------------------ */
  function markActivity() {
    activityPending = true;
  }

  ["mousemove", "keydown", "click", "touchstart"].forEach(function (name) {
    document.addEventListener(name, markActivity, { passive: true });
  });
  scrollEl.addEventListener("scroll", markActivity, { passive: true });
  document.addEventListener("visibilitychange", function () {
    if (!document.hidden) {
      markActivity();
      heartbeat();
    }
  });
  sendBtn.addEventListener("click", sendMessage);

  inputEl.addEventListener("input", function () {
    updateCounter();
    inputEl.style.height = "auto";
    inputEl.style.height = Math.min(inputEl.scrollHeight, 130) + "px";
  });

  inputEl.addEventListener("keydown", function (event) {
    if (event.key === "Enter" && !event.shiftKey) {
      event.preventDefault();
      sendMessage();
    }
  });

  loadOlderBtn.addEventListener("click", loadOlder);
  refreshStatsBtn.addEventListener("click", function () {
    refreshStats();
    refreshOnline();
    toast("状态已刷新");
  });

  /* ------------------------------ 启动 ------------------------------ */
  updateCounter();
  loadInitial().then(function () {
    refreshOnline();
    refreshStats();
  });

  // 轮询间隔：消息 3s、在线 10s、状态 15s、心跳 25s
  setInterval(pollNewMessages, 3000);
  setInterval(refreshOnline, 10000);
  setInterval(refreshStats, 15000);
  setInterval(heartbeat, 25000);
})();
