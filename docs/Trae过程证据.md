# Trae 过程证据清单

> 说明：过程证据必须由本人实际操作并截图，本文件只提供清单与建议文件名，仓库中不伪造截图。答辩前把图片放到 `docs/evidence/` 并在下表中登记。

## 1. 编辑与终端

| 证据 | 建议内容 | 文件 |
| --- | --- | --- |
| 工程创建 | Trae 打开项目根目录，终端执行 `python -m venv .venv` 与 `pip install -r requirements.txt` | `docs/evidence/01-install.png` |
| 建库 | 终端执行 `mysql -uroot -p < sql/init.sql`，`SHOW TABLES` 输出三张表 | `docs/evidence/02-init-db.png` |
| 双库运行 | 终端分别显示 `PING → PONG` 与 MySQL 连接成功 | `docs/evidence/03-services.png` |
| 启动应用 | `python run.py` 启动日志，浏览器打开聊天室 | `docs/evidence/04-run.png` |
| 验收测试 | `python tests/run_acceptance.py` 输出 12/12 通过 | `docs/evidence/05-acceptance.png` |
| 重建对账 | `python tools/rebuild_redis.py --flush` 输出 `total_diff: 0` | `docs/evidence/06-rebuild.png` |

## 2. AI 对话记录

| 证据 | 建议内容 | 文件 |
| --- | --- | --- |
| 报错分析 | 把一次真实报错贴给 Trae AI，截取分析与修复建议 | `docs/evidence/07-ai-debug.png` |
| 方案讨论 | 讨论“Redis 清空后如何重建”“为什么限流要用 Lua”等 | `docs/evidence/08-ai-design.png` |

注意：AI 生成的代码必须能由本人逐行解释；答辩会随机抽查函数。

## 3. 版本管理

| 证据 | 建议内容 | 文件 |
| --- | --- | --- |
| 暂存与提交 | Trae 源代码管理面板，提交信息带 `feat:` / `fix:` / `docs:` 前缀 | `docs/evidence/09-source-control.png` |
| 提交历史 | `git log --oneline` 至少 6 条有意义提交 | `docs/evidence/10-git-log.png` |
| GitHub 仓库 | 仓库首页，确认公开可见、目录结构齐全 | `docs/evidence/11-github.png` |

## 4. 建议的提交拆分（不少于 6 次）

1. `feat: 初始化 Flask 分层工程与配置`
2. `feat: 完成 MySQL 建表与账号唯一约束`
3. `feat: 实现 Redis 昵称占位、会话与发送 Lua`
4. `feat: 完成聊天室页面与历史分页`
5. `feat: 增加批量归档 Worker 与故障恢复`
6. `feat: 增加 Redis 重建对账脚本与验收用例`
7. `docs: 补充架构、数据架构与测试报告`
8. `fix: 修正历史分页游标与归档时延问题`（按实际修复记录填写）

## 5. 答辩演示建议

1. 两个浏览器窗口分别登录不同昵称，演示在线列表与消息实时刷新；
2. 同一昵称 120 秒内重复发送相同内容，展示 429 与剩余秒数；
3. 连续点击“加载更早消息”，展示分页与“已到最早消息”提示；
4. 终端执行 `python tools/rebuild_redis.py --flush`，再刷新页面展示对账差异 0；
5. 现场停掉 MySQL（或临时改错端口），演示发送成功、历史 503 与页面降级提示，恢复后展示归档追平。
