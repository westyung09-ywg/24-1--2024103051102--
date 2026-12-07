# 项目一：用 Redis 开发一个聊天室网站

> 24 卓越大数据 1 班 · 2024103051102 · 黄艺轩
> 课程：《酒店卡口基于 NoSQL 数据库检索技术项目实践》
> 架构：分层单体 + 旁路缓存（Cache-Aside）+ 热冷分层存储
> 存储：MySQL 8.0（权威持久层）+ Redis 5.0+（实时缓存与状态层）

## 1. 项目简介

50 人以内的内部聊天室：输入昵称即可进入，首屏显示最近 20 条消息与在线人数；同一昵称 120 秒内不能重复发送相同内容；Redis 只保留最近 200 条热消息，更早消息回源 MySQL 翻查；服务或 Redis 重启后历史消息不丢。

实现上把请求拆成两条路径：

- **实时路径**：昵称占位、会话令牌、热消息窗口、限流标记、在线状态全部在 Redis 内完成，写消息先写 Redis 并立即返回。
- **持久路径**：后台 Worker 从 Redis 归档队列批量、幂等地把消息写入 MySQL；账号与审计日志直接落 MySQL。

## 2. 功能与验收对照

| 编号 | 需求 | 实现位置 | 验收方式 |
| --- | --- | --- | --- |
| F1 | 昵称登录，1-32 字符，重复拒绝 | `src/services/auth_service.py`、`redis_dao.claim_nickname` | 10 线程并发登录同一昵称，仅 1 次成功，账号表 1 行 |
| F2 | 30 分钟无操作重新登录 | Redis 会话 TTL + `login_required` | 删除令牌后访问 `/chat` 跳回登录页 |
| F3 | 首屏显示最近 20 条 | `chat_service.get_hot_messages` | 造 45 条后检查首屏 20 条与最新 20 条一致 |
| F4 | 单条 ≤500 字，120 秒重复内容拒绝并提示秒数 | 发送 Lua 脚本 + `chat.js` | 重复发送两次，第二次 429 并返回 `retry_after` |
| F5 | 在线人数与成员、登出消失、10 分钟超时 | `presence_service` + Set/Hash | 双窗口验证进出与超时清理 |
| F6 | 历史每页 20 条、向前翻、到最早提示 | `chat_service.get_history` + 游标分页 | 连续翻页不重不漏，末页提示“已到最早消息” |
| F7 | 热窗口不超过 200 条 | `LTRIM` 控长 | 发送 1000 条后热窗口长度 ≤200，历史仍可查 |
| N1 | 并发下昵称唯一、限流准确 | SADD + 唯一索引；Lua 原子脚本 | `tests/run_acceptance.py` 并发脚本 |
| N2 | 发送接口 P95 ≤100ms | 写 Redis 即返回 | 1000 条消息压测输出 P50/P95 |
| N3 | 发送到落库 ≤3 秒 | 归档 Worker + 可靠队列 | 统计 `archived_at - sent_at` 最大值 |
| N4 | 清空 Redis 可脚本重建且差异为 0 | `tools/rebuild_redis.py` | 重建后对账 `total_diff = 0` |
| D1 | GitHub 仓库、README、.gitignore、≥6 次提交 | 仓库根目录 | 见第 8 节交付清单 |
| D2 | 可直接执行的建库建表脚本 | `sql/init.sql` | 重复执行不报错 |
| D3 | 架构与数据架构说明 | `docs/` | 架构图、六条数据流、表与 key 清单 |
| D4 | Trae 过程证据 | 本人截图 | 见 `docs/Trae过程证据.md` 清单 |

## 3. 架构与数据架构

- 架构图、分层职责、四条硬性约束：[docs/架构说明.md](docs/架构说明.md)
- 六条数据流向、MySQL 表与 Redis key 清单、一致性与恢复：[docs/数据架构.md](docs/数据架构.md)
- 验收环境与实测结果：[docs/测试报告.md](docs/测试报告.md)

核心分工一句话：**Redis 是可从 MySQL 重建的加速层，MySQL 是不可替代的持久层。**

## 4. 目录结构

```text
.
├── run.py                     # Web 入口（同时启动归档与在线清理线程）
├── requirements.txt
├── .env.example               # 复制为 .env 后填写口令
├── sql/
│   └── init.sql               # 建库、建表、唯一索引
├── src/
│   ├── app.py                 # Flask 应用工厂
│   ├── routes.py              # 路由层：只调用服务，不碰存储客户端
│   ├── config.py              # 环境变量配置
│   ├── extensions.py          # Redis 连接池、MySQL 游标
│   ├── dao/
│   │   ├── redis_dao.py       # 热区 key 与 Lua 原子脚本
│   │   └── mysql_dao.py       # 账号、消息、审计
│   ├── services/
│   │   ├── auth_service.py    # 登录、令牌、昵称唯一
│   │   ├── chat_service.py    # 发消息、热窗口、历史分页
│   │   ├── presence_service.py# 在线状态
│   │   ├── archive_service.py # 写后异步归档 Worker
│   │   └── rebuild_service.py # Redis 重建与两库对账
│   ├── templates/             # login.html / chat.html
│   └── static/                # style.css / chat.js
├── tools/
│   └── rebuild_redis.py       # 重建与对账 CLI
├── tests/
│   └── run_acceptance.py      # F1-F7 / N1-N4 一键验收
└── docs/
    ├── 架构说明.md
    ├── 数据架构.md
    ├── 测试报告.md
    └── Trae过程证据.md
```

## 5. 运行步骤

### 5.1 准备 MySQL 8.0

```bash
mysql -u root -p < sql/init.sql
```

脚本会创建 `chatroom` 库与 `accounts`、`messages`、`audit_logs` 三张表，可直接重复执行。

> Windows PowerShell 不支持 `<` 输入重定向，可用 MySQL Workbench / Navicat 打开脚本执行，或在 Git Bash 中执行上面的命令。

### 5.2 准备 Redis 5.0+

确保 `127.0.0.1:6379` 可连接即可。若使用 Windows 便携版：

```bash
redis-server.exe redis.windows.conf
redis-cli.exe ping   # 返回 PONG
```

### 5.3 配置环境变量

```bash
copy .env.example .env
```

编辑 `.env`，至少填写 `MYSQL_PASSWORD`，并修改 `SECRET_KEY`；`.env` 已被 `.gitignore` 忽略。

### 5.4 安装依赖并启动

Windows PowerShell：

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
python run.py
```

浏览器访问 <http://127.0.0.1:5000>。

`run.py` 会同时启动两个后台线程：

- `archiver`：从 Redis 归档队列取消息，幂等写入 MySQL；
- `presence-janitor`：每 60 秒清理超过 10 分钟无活动的在线状态。

也可以单独运行归档进程：`python -m src.services.archive_service`。

### 5.5 一键验收

保持 MySQL 与 Redis 可用，执行：

```bash
python tests/run_acceptance.py
```

脚本自行在 5001 端口拉起 Flask，依次验证 F1-F7、N1-N4，并在最后清空 Redis 演示重建与对账。

### 5.6 重建与对账命令

```bash
python tools/rebuild_redis.py --reconcile   # 只对账
python tools/rebuild_redis.py               # 从 MySQL 重建热区
python tools/rebuild_redis.py --flush       # 先清空 Redis 再重建
```

对账输出 `ok: true`、`total_diff: 0` 表示昵称集合与最近 200 条消息完全一致。

## 6. 关键设计说明

### 6.1 昵称唯一性

1. `SADD chat:nicknames <nickname>` 原子占位，返回 1 才继续；这是“判断 + 写入”单命令完成。
2. 再执行 `INSERT INTO accounts`，由 `uk_accounts_nickname` 做最终裁决。
3. Redis 被清空后即使漏判，MySQL 唯一索引仍会拒绝；反过来 MySQL 不可用时降级放行，昵称记入 `chat:pending:accounts`，恢复后由后台补写。

### 6.2 发消息

`源文件 src/dao/redis_dao.py` 中的 Lua 脚本一次完成：

```text
检查序号 key → SET NX EX 120 限流 → INCR 序号
→ LPUSH 热窗口 + LTRIM 200 → RPUSH 归档队列
```

因此不存在“先查后写”的竞态；被限流时不会产生任何消息副作用。

### 6.3 读消息

- 热消息：`LRANGE chat:hot 0 19`；为空才回源 MySQL，且只回填最近 200 条。
- 历史消息：直接用 `seq` 游标查 MySQL，`seq < before_seq ORDER BY seq DESC LIMIT 20`，不经过缓存。

### 6.4 归档可靠性

归档使用可靠队列 + 批量写入：

- 每次用 `BRPOPLPUSH queue processing` 等待消息，再用 Lua 一次性把最多 99 条从队列搬到 `processing`；
- 100 条消息用一次 `executemany(INSERT IGNORE)` 落库，减少连接与事务开销；
- 落库成功后才批量 `LREM processing`；失败则退回队列并标记降级；
- 进程启动时把 `processing` 中未确认的消息退回队列。

消息唯一键 `idem_key` 与 MySQL 唯一索引共用同一值，重复归档被 `INSERT IGNORE` 丢弃。实测 1000 条消息最大归档时延 55ms。

### 6.5 故障降级

- **MySQL 停掉**：发消息仍然成功（写入 Redis 队列），页面显示降级提示；历史消息接口返回 503；恢复后 Worker 自动追平。
- **Redis 被清空**：在线状态与会话丢失（易失数据），执行 `python tools/rebuild_redis.py` 从 MySQL 恢复昵称集合、最近 200 条消息与消息序号；对账差异为 0。

### 6.6 会话与在线超时

- 会话 TTL 为 1800 秒，只有登录、进入聊天页、发送消息、加载历史、用户活动心跳会续期；每 3 秒的消息轮询**不续期**。
- 在线状态超时为 600 秒；前端每 25 秒检查一次，只有检测到鼠标、键盘、点击、滚动等真实操作才发送心跳。
- 因此页面长期挂机时，30 分钟后会要求重新登录，10 分钟后会从在线列表消失。

## 7. Trae 使用说明

- 环境搭建、依赖安装、启动服务、运行测试全部在 Trae 内置终端完成。
- 源码在 Trae 编辑器内编写；AI 对话仅用于报错分析与方案讨论，提交的代码均能逐行解释。
- 版本管理使用 Trae 源代码管理面板：暂存、填写 `feat:` / `fix:` / `docs:` / `refactor:` 前缀的提交信息并推送。
- 过程截图与 AI 对话记录按 `docs/Trae过程证据.md` 清单留存。

## 8. GitHub 交付清单

- [ ] 仓库命名：`24卓越大数据1班-2024103051102-黄艺轩-chatroom`
- [ ] 目录包含 `README.md`、`src`、`sql`、`docs`、`.gitignore`
- [ ] `.env` 未入库，仓库内只有 `.env.example`
- [ ] 提交历史不少于 6 次，信息带语义前缀
- [ ] 截图：编辑界面、终端运行、源代码管理面板、GitHub 仓库页、AI 对话记录
- [ ] 纸质实训报告按六部分结构撰写：需求与验收对照表、架构说明、数据架构说明、测试与结果、问题与改进、Trae 使用记录

## 9. 已知边界

- 会话令牌、在线集合、活跃时间属于易失状态，Redis 清空后需要重新登录，不做重建。
- 若 Redis 与 MySQL 同时不可用，消息只能保留在内存/队列中，持久性无法保证；这是“写后异步落库”的固有窗口，实测归档时延见测试报告。
- 本项目面向 50 人以内内部聊天室，未实现消息撤回、私聊与文件上传。
