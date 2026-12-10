# 更新日志

## 未发布（整改）

- 助手引导的采集范围（v2.2.1，#78，ADR 0044）：设置里的唯一入口“让助手帮我设置”——只读扫描会话名 → 披露并取得同意 → 助手判断身份、用户确认后写入身份档案 → 三列看板（采集并分析 / 仅归档 / 不采集，可拖动、可用“移到…”菜单、多选、搜索）→ 点“应用”一次性写入规则，写前备份、可撤销一次；可选的屏蔽关键词建议。原来的逐条规则表收进默认折叠的“高级规则”。内置助手新增只读工具 `scan_wechat_sessions`（只返回会话数量）；新增 `POST /api/wechat/scope`。

- 派单界面接通多助手主导路径并删除旧编排会话（v2.1，#73）：多选助手时必须指定主导助手（默认第一位，可改），发出的 `/api/runs` 带 `agents` 与 `lead_agent`；单助手与多助手都经内置执行器，派单页只显示运行时间线（含分工关系）。主导进程退出或被中断时，同一派单里未结束的分工自动停止，时间线记下原因。Orca 派单的助手提问可在命令面板回答（助手经 `read_card` 的 `user_answers` 读取）。删除旧的无界面会话与卡内编排：`/api/sessions` 及其子路径（共 13 条）、`SessionManager`、`DispatchCoordination`、助手实时看台与会话聊天界面；新增 `POST /api/dispatch/orca/answer`。账号与端点切换改为停下受影响的内置运行。旧版 `runtime/sessions/` 里的历史会话不再显示。

- 内置执行器（v2.1，#53）：派单可在后台以结构化输出启动 Claude Code 与 Codex（不显示窗口，启动时临时带 MCP 配置，不改写助手配置），逐行事件写入 Store 并推送，派单页显示可读时间线，支持中断、追加一句话、恢复、先出方案（原生只读/计划参数），结束或提问时发浏览器通知。新增 `GET/POST /api/runs`、`GET /api/runs/events`。
- 命令面板取代侧边栏助手（ADR 0027）：Ctrl/⌘+K 在任何页面唤出，每次提问附带视图、打开的卡片、日历区间与收件箱选中项；助手的写工具只产生提议卡（应用 / 修改 / 不要），应用后才执行并记卡片动态；关闭面板时未答复的提议转入收件箱；记忆改为提议后确认，个人记忆编辑移到设置。新增 `POST /api/inbox/proposals`。
- 派单副驾驶（v2.1，#61）：命令面板里针对当前卡片检查派单就绪度、补齐完成标准（提议卡）、在提议卡上展示由简报渲染的提示词，用户应用后才发给内置执行器；助手的提问在面板的派单栏回答并直接送达助手；派单结束后给出结论并逐条处理待核验进展。不新增路由。
- 前端只保留 React（Vite + Tailwind + Radix，源码 `src/`），构建产物输出到 `workbench/static/dist`。旧原生 HTML/CSS/ESM 前端已删除；构建缺失时 `/` 返回中文构建提示页，不再回退到另一套界面。
- 后端 `server.py` 拆为显式路由表 + 领域模块，HTTP/WS 的路径、方法、请求与响应保持不变。路由清单由 `workbench/tests/api_routes.snapshot` 冻结。
- 配置收敛到 `workbench/config.py` 单一入口，运行时只有 `public` 档位；`WORKBENCH_PROFILE` 等档位变量只在一次性迁移读取处出现。
- 删除 `POST /api/handoff/save` 及其前端入口。
- Python 统一 3.15（`pyproject.toml` 与 CI）；全部后端测试入口为 `python workbench/tests/run_all.py`。
- 文档统一：删除历史计划与版本文档，重写 `DEVELOPMENT.md` 与 `STYLE.md`；ADR 去掉重复编号，新增 0018（Orca 派单渠道）与 0019（仅 React 前端与 API 冻结拆分）。

## 0.3.0

- 源码包和 Windows 可执行包使用独立的更新通道。检查更新默认直连 GitHub Releases，可显式启用镜像。
- Windows 发行包的入口改为 `launcher.py`，源码包的启动脚本自检 Python 版本。
- 运行时统一为单一 `public` 档位；旧档位环境变量只作一次性迁移读取。
- 新增开源使用指南，将内部开发和运维约定移至 `DEVELOPMENT.md`。
