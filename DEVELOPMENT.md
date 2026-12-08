# 个人工作台内部开发手册

源码与发行包共用同一个 `public` 运行时；能力由 `<Data Dir>/config/` 里的配置文件开启（默认离线）。`WORKBENCH_PROFILE` / `WORKBENCH_PRIVATE` / `WORKBENCH_COMMERCIAL` 只作为一次性迁移输入，不再选择档位、端口或功能。旧 `google_config.json` 的容器映射由 `config_kernel.migrate_legacy` 导入 `google.json`，迁移本身不会打开 Google，也不会上传旧数据。

Windows 发行包启动与 Google 配置见 [发行版使用说明](RELEASE_README.md)。运行 build_release.ps1 生成 dist/personal-workbench.zip。


> 面向个人多线事务（学业科研、党务、兼职辅导员、求职实习、工作台基建）的**本地枢纽与多 Agent 协作调度台**。  
> 默认运行地址：`http://127.0.0.1:19065/`｜技术栈：纯 Python 3 标准库后端 + 原生 HTML / CSS / ESM 前端（零构建依赖）。

本文档面向所有在本仓库工作的 AI Agent（Antigravity / WorkBuddy / DeepSeek / Claude Code / Codex 等），用于在 1 分钟内看清系统边界、数据真相源、模块分工、接口与日常运维红线。

> **改前端先读 [`STYLE.md`](STYLE.md)**：颜色、圆角、字号、图标、组件结构与反模式都在里面，新组件照抄 token，不要重新发明。

---

## 1. Agent 必读硬性红线

1. **隐私隔离红线**：严禁任何 Agent 读取、列举、引用或上传 `02_inbox/wechat/<受保护会话>/` 目录（受保护会话由本机配置 `wechat.protected_subtrees` 提供，默认空，不在此记录具体名称）。
2. **本机文件零拷贝原则**：
   - 用户关联的本机文件与工作区母文件夹（`workspace_dir` / `local_file_path`）均保留**原路径**，不要再把本机文件复制进 `02_inbox/`。
   - 派单执行时，Agent 应直接在卡片指定的 `workspace_dir` 内读写文件并落盘产出。
3. **不接入 Gmail**：本项目明确不集成 Gmail 未读邮件。
4. **独立后台服务托管**：
   - Web 工作台已注册为 Windows 计划任务 `GooglePersonalWorkbench`（登录自启、Interactive Session 1，通过 `workbench/start_workbench.vbs` 拉起 `workbench/server.py`）。
   - **不要**用 Agent 临时后台命令占住 `19065` 端口；修改后端后，按第 6 节标准命令重启计划任务。
5. **写入真相源并发安全**：
   - 读写 `01_state/ACTIVE_PROJECTS.json` 优先走工作台 HTTP API；若直接写盘，必须使用 `workbench/storage.py` 的 `atomic_write_json`（内部带 `_WRITE_LOCK` 与 Windows `PermissionError` 重试）。
   - 日历 / Tasks 备注统一遵循四段结构：`[背景]`、`[目标]`、`[进展]`、`[卡点]`，可选附带 `本地文件路径：<绝对路径>`。

---

## 2. 目录结构速查

```text
谷歌个人工作台/
├── workbench/                     # Web 工作台前后端与运维脚本
│   ├── server.py                  # HTTP 路由、build_overview() 聚合与入口
│   ├── config.py                  # 路径常量、日历/清单/分类、锁、日志、代理与 CLI 解析
│   ├── storage.py                 # 原子 JSON 读写、四段备注解析/格式化、MD 渲染、附件与 Skills 扫描
│   ├── google_sync.py             # Google Calendar / Tasks / Drive 读写与异步回写
│   ├── llm_service.py             # LLM 统一路由（Gemini REST -> Bohrium Coding Plan -> CLI）、Prompt 与拆卡
│   ├── system_picker.py           # Windows 原生文件/文件夹选择器（PowerShell STA）与资源管理器打开
│   ├── static/                    # 原生前端（index.html / styles.css / app.js）
│   ├── tests/smoke_test.py        # 6 项端到端与语法/模块冒烟测试
│   ├── start_workbench.vbs        # 无黑框启动脚本
│   └── register_startup.ps1       # 注册 GooglePersonalWorkbench 计划任务脚本
├── scripts/
│   ├── gtasks_cli.py              # 本地个人 OAuth 版 Google Tasks CLI（独立 50,000/天配额）
│   ├── drive_cli.py               # Drive 辅助脚本
│   ├── wechat_collector.py        # 微信增量采集脚本（带 .collector.lock 跨进程文件锁）
│   ├── wechat_config.json         # 监控微信群聊白名单配置
│   └── 每日简报生成 SOP（私有文档，不随仓库分发）
├── 00_profile/                    # Boss 个人画像、Agent 能力与路由约束（USER_PROFILE.md / AGENT_ROUTING.md）
├── 01_state/                      # 本地状态真相源（ACTIVE_PROJECTS.json / ACTIVE_PROJECTS.md / workbench.log）
├── 02_inbox/                      # 微信增量日志、附件账本及早期手工上传归档（新文件走原路径零拷贝）
├── 03_daily_briefs/               # 每日双轨简报（*_human.md 给人看 / *_agent.md 给 Agent 证据链）
├── 05_dispatch_logs/              # 智能派单历史沉淀（dispatch_history.jsonl + YYYY-MM_dispatch_log.md）
├── design/ & ui-research/         # UI 探索历史稿与竞品调研参考
└── PLAN.md                        # v2 架构演进记录
```

---

## 3. 核心架构与数据流

### 3.1 真相源（SSOT）与多端同步

```text
Google Calendar (gcalendar CLI) ──┐
Google Tasks    (gtasks_cli.py) ──┼──▶ build_overview() ──▶ Web 工作台 (127.0.0.1:19065)
01_state/ACTIVE_PROJECTS.json  ───┘          │
       │                                     ▼
       ├──▶ atomic_write_json + render_projects_markdown() ──▶ ACTIVE_PROJECTS.md
       ├──▶ sync_projects_to_drive_async() ──────────────────▶ Google Drive (Personal_Workbench)
       └──▶ sync_source_back_async() ────────────────────────▶ 写回对应 Calendar 事件 / Google Task
```

- **同步策略**：启动与 `refresh=1` 时调用 `pull_projects_from_drive_if_newer()`，用 `merge_projects_docs()` 合并远端（保留本地 `workspace_dir`、`local_file_path` 等本机专属字段）；本地修改后异步同步至 Drive 及绑定日程/Task，异常记入 `SYNC_ERRORS` 与 `01_state/workbench.log` 并在顶栏弹出警告条。
- **日历与时间格式规范**：所有编辑与后端入参统一由 `server._normalize_iso_datetime()` 规范化；前端使用北京时间（`+08:00`）原生 `date` / `datetime-local` 选择器（全天活动传 `YYYY-MM-DD`，定时活动传 `YYYY-MM-DDTHH:MM:00+08:00`）。

### 3.2 模块职责速览

| 模块 | 关键符号 | 职责 |
| :--- | :--- | :--- |
| [config.py](workbench/config.py) | `CALENDARS`, `LIST_COLORS`, `DRIVE_IDS`, `setup_logging`, `ensure_proxy_env`, `run_cmd` | 路径/常量配置、`RotatingFileHandler` 日志、注入代理（`http://127.0.0.1:7897`）、解析 CLI 二进制路径 |
| [storage.py](workbench/storage.py) | `atomic_write_json`, `parse_structured_notes`, `format_structured_notes`, `merge_projects_docs`, `load_all_attachments`, `load_local_skills` | 线程安全 JSON 写盘、四段备注解析与拼装、本地 Skills 扫描、微信/原路径附件索引 |
| [google_sync.py](workbench/google_sync.py) | `fetch_google_data`, `sync_projects_to_drive_async`, `sync_dispatch_logs_to_drive_async`, `sync_source_back_async` | 聚合 14 天日程与 Tasks、双向写回、Drive 同步与 `05_dispatch_logs` 自动建目录同步 |
| [llm_service.py](workbench/llm_service.py) | `call_gemini_cli`, `call_gemini_rest_api`, `call_coding_plan_api`, `prefilter_skills`, `analyze_text_to_proposals` | 统一 LLM 入口（Gemini REST 失败自动切换 Bohrium Coding Plan）、Skills 两阶段初筛（最多 14 个）、微信/粘贴文本拆卡 |
| [attachment_binder.py](workbench/attachment_binder.py) | `run_binding`, `decide`, `parse_binding_response`, `list_binding_entries`, `apply_manual_binding` | 采集文件 → 事务卡 LLM 自动绑定：置信度判定、幂等台账、人工补绑 |
| [wechat_collect_runtime.py](workbench/wechat_collect_runtime.py) | `run_collection`, `track`, `begin`, `advance`, `status`, `acquire_archive_lock` | 微信采集的准入、轮次 journal、阶段进度与归档锁；`ADMISSION_ERRORS` 定义准入错误码 |
| [wechat_jobs.py](workbench/wechat_jobs.py) | `start`, `status`, `progress` | 手动采集与分析的短任务：即时返回 `202`，后台线程执行，回执保留 `_RESULT_SECONDS`（3600 秒）或最多 20 条 |
| [wechat_drive.py](workbench/wechat_drive.py) | `choose_folder`, `upload`, `uploaded`, `archive_folder` | 普通微信归档的 Drive 目的地校验（必须可写且属于本人「我的云端硬盘」）与可重试上传 |
| [system_picker.py](workbench/system_picker.py) | `pick_folder_dialog`, `pick_files_dialog`, `open_in_explorer` | Loopback 限定的 Windows 原生文件夹/多文件选择框及资源管理器定位 |
| [server.py](workbench/server.py) | `WorkbenchHandler`, `build_overview`, `_normalize_iso_datetime` | HTTP 静态资源托管与全部 REST API 路由 |

### 3.3 多模型 LLM 路由与容错

所有 LLM 能力（派单 Prompt 生成、全局 AI 助手、微信记录 AI 识别、粘贴建卡、简报刷新）统一走 `llm_service.call_gemini_cli()`：

1. 若设置 `WORKBENCH_LLM_PROVIDER=coding_plan`，直连 Bohrium Model Gateway（`https://open.bohrium.com/openapi/model-gateway/v1/chat/completions`）。
2. 否则优先读取 `GEMINI_API_KEY` / `GOOGLE_API_KEY`（环境变量或 Windows `HKCU\Environment`）调用 Gemini REST API（`gemini-2.5-flash` 等）。
3. 若 Gemini REST 返回 403 / 429 / 超时，自动切换至 Bohrium Coding Plan（默认模型 `deepseek-v4.1-flash-1017`，可通过 `CODING_PLAN_KEY` 覆盖；已彻底移除 SiliconFlow）。
4. 若本地存在 `~/.gemini/oauth_creds.json`，才作为最后手段尝试 `gemini` CLI（避免无 OAuth 凭据时交互阻塞）。

### 3.4 采集文件 → 事务卡自动绑定

- **触发**：`scripts/wechat_collector.py` 写完 `*_attachments.md` 后自动调用 `attachment_binder.run_binding()`；9:00 定时链路与网页「采集微信」按钮走同一脚本，因此都会生效。`--no-bind` 可关闭；`WORKBENCH_MODE=test` 下自动跳过。
- **输入**：仅本轮有本机路径的合格文件（白名单后缀、<2MB）；隔离会话（`isolated_sessions`）永不参与。卡片侧只取非 `done/archived/deprecated` 的在推卡。
- **判定**：每个候选卡独立计算置信度，`≥0.80` 自动绑定，单文件最多 3 张卡，多余的记 `overflow` 待审；有候选但不达标记 `pending`；无候选记 `unmatched`。一个文件可同时绑多张卡。
- **写入范围**：只把本机路径追加进 `project["attachments"]`（去重），不改 `workspace_dir`、不写进展。改完立即渲染 `ACTIVE_PROJECTS.md` 并推一次 Drive，失败仅记日志。
- **幂等**：以文件 sha256 为键记 `02_inbox/wechat/_bindings.json`，已处理即跳过；仅当原目标卡全部归档/删除时才允许重新判定。
- **失败隔离**：LLM 超时、无 Key、JSON 解析失败记入绑定台账、采集回执的 `binding_summary` 和采集运行日志。运行日志写入失败时输出告警，水位线继续按原规则推进。
- **台账清理**：滚动保留最近 20 次采集或 30 天（先到者为准），不上传 Drive。
- **手动回退**：智能导入弹窗「回退本期自动绑定」按钮先调 `preview` 展示影响面，确认后撤销本批 `source=auto` 的绑定：从对应卡片 `attachments` 移除路径、台账回到 `pending`（有候选）或 `unmatched`（无候选），台账与 run 记录标记 `rolled_back_at`，因此**下次采集会重新判定**这批文件。人工绑定、别批仍引用的路径不动；同批再点一次返回 `already`。

### 3.5 多 Agent 派单与历史沉淀

- **派单通道**：
  - `direct_chat`（复制任务包直贴本机 Agent 聊天框，直读工作区）
- **强度归属按 Agent 区分**：`effort_mode=model` 表示强度已含在模型名里（Antigravity 的 `gemini-4-argon-medium`、DeepSeek），页面只给模型下拉、不再多一个强度框，也不传 `--effort`；`effort_mode=separate` 才会单独选强度（Codex 的 `supported_reasoning_levels`）。未配置时自动判断：模型都带 efforts 就分开选，否则随模型。

### 3.6 微信采集的会话规则模型

采集谁、不采集谁，全部由 `<Data Dir>/config/wechat.json` 决定，不写在源码里（源码只留 `config/wechat.example.json` 的形状）。四层规则，逐层收窄：

| 来源 | 键 | 语义 |
| :--- | :--- | :--- |
| 固定会话 | `sessions` | 按显示名固定监控；`dynamic_only: true` 时暂停这一层 |
| 动态群聊 | `dynamic_groups` | 窗口内活跃的群聊全收，`exclude_group_keywords`（正则）／`exclude_group_names`／`exclude_group_usernames` 命中即排除；`include_override_*` 命中即强制收 |
| 动态私聊 | `dynamic_context` | 窗口内的私聊全收，`exclude_username_prefixes`（如 `gh_`）／`exclude_usernames`／`exclude_names` 排除公众号、服务号与系统通知 |
| 会话级规则 | `session_rules` | `{会话 ID: "archive_only" \| "exclude"}`；`isolated_sessions` 是旧名称写法，`archive_only` 的会话写进归档根目录下的独立子目录，落盘但不进 AI 分析、行动卡与简报 |

配套窗口参数：`max_backfill_days`（回补上限）、`default_first_run_hours`（首次回看）、`history_limit`（单会话条数）、`attachments.enabled`（是否登记文件）。

**附件只登记，不搬运**：采集阶段读到的文件留在微信自己的下载目录（`D:\xwechat_files\...\msg\file\<月>\`），工作台只记录会话、发送人、时间、文件名、大小与绝对路径，写进 `YYYY-MM-DD_HHMM_attachments.md/json`。不复制进归档目录、不上传 Drive、不抽正文预览；因此也没有体积与后缀上限。`GET /api/attachments/candidates` 把这些登记项交给卡片上的「参考原件」，由用户勾选后用 `/api/attachments/link-local` 零拷贝挂到卡片。采集不再做 LLM 自动绑定。

改动规则只改配置，不要改采集器判断顺序；`discover_dynamic_groups` 与 `discover_dynamic_sessions` 是这两层唯一的实现。

---

## 3.7 Google Drive 目录规范

Drive 只有一个根文件夹 `Personal_Workbench`（名称可被 `google.json` 的 `drive_root_name` 覆盖），其下的编号目录与 `Data Dir` 一一对应。**目录是规范的一部分，不由用户在界面里选**；代码按名称在根下查找，缺就建，找到的 ID 缓存进 `google.json` 的 `drive_ids`。

| Drive 路径 | 本机对应 | 谁写 | 现状 |
| :--- | :--- | :--- | :--- |
| `00_profile/` | `<Data Dir>/00_profile/` | 用户画像与 Agent 路由 | 本机保留，工作台不上传 |
| `01_state/` | `<Data Dir>/01_state/` | `ACTIVE_PROJECTS.json` / `.md` | 随卡片变更异步同步 |
| `02_inbox/wechat/` | 同上 `wechat/` | 微信主归档与附件登记 | 仅在开启「上传原文」时上传；附件登记只是清单，文件本身不上传 |
| `02_inbox/wechat/<子目录>/` | `02_inbox/wechat/<子目录>/` | 仅归档会话（如 `example-chat`） | 跟随主归档上传 |
| `02_inbox/attachments/` | 同上 `attachments/` | 历史上传过的附件原件副本 | **已废弃**：采集不再复制附件，新采集不会写入 |
| `03_daily_briefs/` | `<Data Dir>/03_daily_briefs/` | 每日简报 | 本机保留，工作台不上传 |
| `04_handoff/` | `<Data Dir>/04_handoff/` | `/api/handoff/save` 的 Agent 产出 | 上传（`handoff_folder`） |
| `05_dispatch_logs/` | `<Data Dir>/05_dispatch_logs/` | 派单历史与 `dispatch_history.jsonl` | 上传，ID 记在 `05_dispatch_logs/_drive_ids.json` |
| `06_attachments/<card_id>/` | 卡片附件原路径（零拷贝） | 卡片附件副本 | 仅在打开「附件上传」时上传 |

实现位置：`google_sync._drive_subfolder()`（`01_state` / `04_handoff` / `05_dispatch_logs`）、`google_oauth.ensure_attachment_folder()`（`06_attachments`）、`wechat_drive.resolve_archive_folder()`（`02_inbox/wechat`）。三处必须共用同一套名称，新增目录先加进本表。

**建目录是内置动作，不是用户操作**：`drive_layout.ensure_layout()` 在用户开启 Drive 时（`save_step("google-preferences")`）和每次启动时（`start_drive_layout()`）各跑一次，缺哪个建哪个，ID 缓存进 `google.json` 的 `drive_ids` 与 `wechat.json` 的 `drive_folders`。`drive_layout.resolve_root()` 会先验证配置的根目录还能不能打开，打不开就按名称在「我的云端硬盘」里重新找一个，避免换账号或目录被移走后所有上传静默失败。

**产出即上传**：卡片状态变更 → `01_state`；`/api/handoff/save` → `04_handoff`；派单记录 → `05_dispatch_logs`；卡片附件 → `06_attachments/<card_id>/`；微信归档 → `02_inbox/wechat`；简报生成 → `03_daily_briefs`（`server._push_to_drive`）；用户记忆保存 → `00_profile`。上传一律尽力而为，失败只记日志，不阻塞本机动作。

**权限范围决定「看得见什么」**：工作台的 Drive 授权用的是 `drive.file`，Drive 只把**本应用创建或用户主动打开过**的文件返回给它。用户用别的工具或手工建的目录，工作台既列不到也删不掉（按 ID 请求会 404）。所以目录必须由工作台自己创建才管得住；`drive_layout.push_tree()` 就是把一份本地目录树按工作台身份重建到 Drive 的入口（恢复、换机、重新授权后都用它），文件因此始终可见可管理。

---

## 4. 核心 HTTP API 速查

### GET 接口
| 路径 | 说明 |
| :--- | :--- |
| `/api/wechat/recent-logs` | 获取最近 5 份非隔离区微信增量日志路径，附带窗口、消息数、会话数与落地计数 |
| `/api/wechat/archive?md_path=…`（或 `filename=…`） | 一份归档的明细：实际窗口与跨度、消息数、会话分布、这轮分析的分片结果与候选、被跳过的仅归档会话数、自动落地逐条结果；路径必须是归档根目录下的 `*_wechat_raw.md` |
| `/api/wechat/collect/status?limit=N` | 只读查询微信采集运行态及最近结束的轮次，默认 10 条、最多 20 条，见 [接口契约](docs/wechat-collect-status.md) |
| `/api/wechat/sessions` | 列出本机微信会话（`id`、`name`），供消息来源里选固定会话或按 ID 配置规则 |
| `/api/wechat/jobs/<id>` | 读取手动采集／分析任务的回执：`state`、`progress`、`status` 与 `result`；任务过期或不认识时回 `404` |
| `/api/attachments/bindings?status=pending,unmatched|all` | 读取文件→事务卡绑定台账（含状态计数、最近 run 记录与卡片名映射），供后续拖拽面板使用 |
| `/api/dispatch/history?project_id=...` | 查询全局或指定卡片的派单历史 |
| `/api/sessions`、`/api/waves` | 本机派单会话、分阶段执行和 Steward 审阅，见[后端接口文档](docs/api-dispatch-v2.md) |

### POST 接口
| 路径 | 说明 |
| :--- | :--- |
| `/api/projects/upsert` | 新建 / 更新 / 归档 / 删除卡片（支持 `workspace_dir`、`local_file_path`、`quick_progress` 等），同步 Drive 与绑定源 |
| `/api/categories/upsert` | 新增或重命名所属分类 |
| `/api/source/update` | 修改左栏日程或 Google Task（标题、时间、地点、四段备注），同步回写绑定卡片 |
| `/api/tasks/complete` | 勾选完成 Google Task 并联动更新绑定卡片 |
| `/api/wechat/collect`、`/api/collect/wechat` | 加锁执行微信增量采集及适用的自动后续流程，同步返回完整执行响应 |
| `/api/wechat/collect/start` | 手动采集的异步入口：立即返回 `202` 与任务 ID（同时是本轮采集 ID），准入失败在回执里呈现 |
| `/api/wechat/collect/undo-watermark` | 在归档锁内撤销最近一轮的水位线推进，回 `200 {end}` 或 `409` |
| `/api/wechat/drive/folder` | 检查并创建规范归档目录 `<Drive 根目录>/02_inbox/wechat`，回 `200 {folder}`；目录不可用回 `400`，Drive 无法确认回 `502`。不接受用户指定文件夹 |
| `/api/wechat/drive/retry` | 对上一轮未确认的归档上传用同一 Drive 文件 ID 重试 |
| `/api/wechat/analyze/start` | 分析既有普通归档的异步入口，立即返回 `202`，进度从 `/api/wechat/jobs/<id>` 读取；不启动采集 |
| `/api/wechat/analyze-proposals` | 用 LLM 分析指定微信增量 `.md`，输出新建或追加（`mode: "append"`）候选卡 |
| `/api/llm/parse-text-proposals` | 粘贴任意通知/聊天文本由 LLM 拆出候选卡 |
| `/api/wechat/adopt-proposals` | 采纳候选卡，批量创建日历/Task 或追加至已有卡片 |
| `/api/llm/generate-prompt` | 结合卡片上下文、选中附件、`workspace_dir` 与初筛 Skills 生成派单 Prompt |
| `/api/llm/chat` | 工作台全局 AI 助手问答 |
| `/api/handoff/save` | 将外部 Agent 结果落盘至 `04_handoff/` 与 Drive，并可选写入进展 |
| `/api/attachments/candidates?q=` | 列出微信采集登记过的原件（含是否已挂卡），供卡片「参考原件」勾选 |
| `/api/attachments/link-local` | 按原路径零拷贝绑定本机文件到卡片与工作台附件索引 |
| `/api/attachments/bindings/apply` | 人工绑定：按 `sha256` 或 `local_path` 把台账文件挂到指定卡片，状态置 `manual` |
| `/api/attachments/bindings/rollback` | 手动回退：默认撤销最近一次采集的**自动**绑定（`{preview: true}` 只预览不写盘；可传 `run_id` 指定批次），人工绑定与其他批次仍引用的路径保留 |
| `/api/system/pick-folder` / `pick-files` / `open-path` | 仅限 Loopback：弹出原生系统选择框或在资源管理器打开目录 |
| `/api/brief/refresh` | 立即重生成当日双轨简报 |

---

## 5. 本机运行环境与坑点提示

- **Python 解释器**：内部启动脚本 `workbench/start_workbench.ps1` 最低探测 Python 3.9，支持从 PATH 和 `runtime/python/` 查找解释器。开源通用入口 `python workbench/server.py` 和发行包入口 `launcher.py` 均要求 **Python 3.10+**，与 [贡献指南](CONTRIBUTING.md) 一致。启动脚本使用选中的解释器启动子进程。
  *(注意：该虚拟环境不含 `tkinter`，因此 `system_picker.py` 使用 PowerShell `-NoProfile -STA` 调用 `System.Windows.Forms`)*
  开发与自测统一写 `python3.12`（本机可用的 CPython 3.12+，路径以本机安装为准，不写死开发者目录，例如由 uv 管理）；本机 PATH 上默认的 `python` 是 3.9.13。冒烟测试的完整开关组合见第 6 节。
- **测试实例的生成提示词开关**：`WORKBENCH_TEST_ALLOW_LLM=1`。隔离测试实例默认拒掉写外部状态与调外部模型的动作，`POST /api/llm/generate-prompt` 也在其中（回 403"该操作在隔离测试实例中不可用"）；本地调试要生成派单提示词时用这个开关单独放行它——它只放行提示词生成，不写 Drive、不发外部消息。
- **Node 运行时**：从 PATH 或 runtime/ 解析。
- **Google 配额隔离**：`scripts/gtasks_cli.py` 使用用户个人 OAuth 凭据（50,000 次/天独立额度），不与外部云端连接器共享额度。
- **微信采集并发锁**：`scripts/wechat_collector.py` 通过 `02_inbox/wechat/.collector.lock` 防重入（600s 超时自动清理死锁）。
- **自动绑定台账**：`02_inbox/wechat/_bindings.json` 是本地工作队列（含 `auto/pending/unmatched/manual` 四态），不是归档证据；原始 `*_attachments.md` 才是归档，台账不上 Drive。

---

## 6. 常用运维与验证命令（PowerShell）

### 正式实例与开发分工

正式实例由主目录的 `main` 分支提供，固定使用 `http://127.0.0.1:19065/`。这个实例负责真实卡片、微信资料和 Google 同步。登录启动入口沿用 `workbench/start_workbench.vbs`，手动启动使用根目录的批处理。

正式实例永远持有 19065；隔离测试实例从 18766 起选取空闲端口，跳过私用保留端口。便携档独立选端口，避开 18765 和 19065。

每个接到代码任务的 Agent 使用独立分支和 Git worktree。派单时把卡片的「工作区目录」设为该 worktree。若多个 Agent 需要改同一个文件，先约定修改范围，由合并人处理冲突。Agent 完成后提交代码，并提供测试结果与提交 ID。合并人复核后把改动合入 `main`，再重启正式实例。

版本库跟踪应用、脚本和开发文档。个人资料、真实卡片与派单记录、微信配置和收件箱、凭据、测试样例数据都留在本机。

### 创建独立 worktree 并自动分配端口

从主目录创建 worktree（将 `TASK-example` 替换为卡片编号）：

```powershell
git worktree add -b task/TASK-example "..\workbench-TASK-example" main
Set-Location "..\workbench-TASK-example"
$env:WORKBENCH_MODE = "test"
python3.12 workbench/server.py
```

测试模式**不设 `WORKBENCH_PORT` 时自动占用第一个空闲端口**（从 18766 起向后扫描 200 个）。启动行会打印实际地址与数据目录：

```text
Personal Workbench running at http://127.0.0.1:18766/ (test, port=auto, data=...\.workbench-test\18766, proxy=direct)
```

于是多个 worktree 可以同时直接启动服务，各拿各的端口，不会互抢，也不会碰到正式实例的 19065。只有需要固定端口时才显式指定（该端口被占用时启动会直接报错退出，不会静默退化）：

```powershell
$env:WORKBENCH_PORT = "18767"
```

`/api/health` 返回 `{ok, mode, port, port_source}`，`port_source` 取值 `auto`（自动分配）、`env`（显式指定）或 `default`（正式实例）。

### 跑项目自测（冒烟测试）的最小步骤

`workbench/tests/smoke_test.py` 是端到端回归，**必须对着一个已经跑起来的测试实例跑**，它自己不启动服务。四件事缺一不可：**用哪个解释器、服务与测试脚本各带哪些开关、端口怎么写、两个终端都要设 `WORKBENCH_MODE=test`**。

**终端 1 —— 起隔离测试实例**（工作目录是这个 worktree）：

```powershell
$env:WORKBENCH_MODE          = "test"      # 数据落在 .workbench-test\<端口>\，不碰正式数据
$env:WORKBENCH_PORT          = "18791"     # 任意非 19065 的空闲端口；不设则自动分配，见上面
$env:WORKBENCH_TEST_ALLOW_LLM = "1"        # 允许本地生成派单提示词的开关，见下
python3.12 workbench/server.py
```

启动成功会打印一行，记下里面的端口（下面用 18791 举例）：

```text
Personal Workbench running at http://127.0.0.1:18791/ (test, port=env, data=E:\...\.workbench-test\18791, proxy=direct)
```

**终端 2 —— 同一个 worktree、同一个端口、同一个解释器，跑冒烟测试**：

```powershell
$env:WORKBENCH_MODE = "test"               # 必须！见下"为什么"
$env:WORKBENCH_PORT = "18791"              # 必须和终端 1 打印的那个端口一致
python3.12 workbench/tests/smoke_test.py
```

**期望输出**：逐项打印、最后一行是全部通过：

```text
1. PY_COMPILE_OK count=17
2. FRONTEND_OK ids=153
3a. ACTION_GRAPH_AND_SCOPED_CONTEXT_OK
3. NOTES_AND_EXPORTS_OK
3b. CHANNEL_ROUTING_OK
3d. FILE_DISCOVERY_OK
4. WECHAT_LOCK_OK
4b. ATTACHMENT_BINDING_ENGINE_OK
4c. ATTACHMENT_BINDING_ROLLBACK_OK
5. LIVE_OVERVIEW_OK elapsed=0.004s projects=0
6a. HTTP_SCOPE_AND_RECONCILE_OK mode=fallback plan_mode_verified=True
6. WORKSPACE_AND_DISPATCH_LOG_OK
7. ATTACHMENT_BINDING_API_OK
7b. ATTACHMENT_BINDING_ROLLBACK_API_OK
SMOKE_TEST_ALL_PASSED
```

`(count= / ids= / agents= / projects= / elapsed=)` 这几个数字会随仓库状态浮动，判定看的是**每一项都打印出来**且最后一行是 `SMOKE_TEST_ALL_PASSED`。

**每个开关的作用（漏了会在哪一步挂）**：

| 项 | 漏了会怎样 |
|---|---|
| 用 `python3.12`（本机可用的 CPython 3.12+，路径以本机安装为准） | 见下面"为什么用这个解释器" |
| 终端 1 带 `WORKBENCH_TEST_ALLOW_LLM=1` | 第 6a 项挂：`POST /api/llm/generate-prompt` 返回 `HTTP Error 403: Forbidden`（隔离测试实例默认拒这个接口，报"该操作在隔离测试实例中不可用"） |
| 终端 2 也带 `WORKBENCH_MODE=test` | 第 7 项挂：测试脚本自己也要按这个变量解析数据目录，不设的话它按生产路径去找台账，页面侧读的是测试目录，两边对不上，报 `AssertionError`、`items` 为空 |
| 两个终端的端口一致 | 第一项就挂：读不到 `/api/health`，或读到的是别的实例（`port` 对不上） |

**为什么用这个解释器**：本项目自己的对账一行命令也一直写 `python3.12`，本机默认的 `python` 是 3.9.13。在 3.12 下、上面四个条件齐备时，冒烟测试实测全绿（末行 `SMOKE_TEST_ALL_PASSED`）。

> 未定论的一点，如实记下，别当成结论：任务书里说"默认解释器 3.9 会中途失败、换 3.12 才通过"。**本机实测复现不出来**——3.9 在四个条件齐备时同样全绿（服务与测试脚本都用 3.9 也全绿），两个解释器解析 `TEST_MODE` / `WECHAT_DIR` 的结果逐字相同。实测复现出来的"中途失败"只有一个原因：**终端 2 少设了 `WORKBENCH_MODE=test`**，会在第 7 项挂（换哪个解释器都一样）。所以这条按"跟着仓库里其它命令统一用 `python3.12`"执行，但**不要把失败归因于解释器版本**，先查那四个条件。

### 跑助手账号切换自测

`workbench/tests/assistant_account_switch_test.py` 不需要起服务，也不调用真实 Codex/Antigravity：它用生产语义在临时数据目录里建会话，把 provider 探测替换成固定返回，因此不会碰正式数据、不会消耗额度。**必须带 `WORKBENCH_MODE=production`**（`TEST_MODE` 会禁掉本机进程），并给一个一次性的数据目录：

```powershell
$env:WORKBENCH_MODE     = "production"
$env:WORKBENCH_DATA_DIR = "$env:TEMP\wb-switch-check"
python3.12 workbench/tests/assistant_account_switch_test.py
```

逐项打印，末行是 `FAILURES: none`，退出码 0 即通过。它守的是切换契约本身：没有确认时不切换、受影响清单（会话 ID + 回合号）变化后旧确认失效、目标账号核实不了时先报错且不停任何运行、确认后中断在跑的会话并保留已有输出、新会话绑定新账号、旧账号的会话拒绝续接、直发运行记为 `interrupted` 且保留输出、以及 provider 探测不占用回合准入锁。Antigravity 的原生凭据槽和 DeepSeek 的端点档案在测试里都打桩，不写真实凭据。

### dsh 引擎升级：别升到启动器不校验的版本

DeepSeek 的执行走本机 `@deepseek-ai/dsh`，而 `dsh-tui` 0.20.2 的 `cli` 适配器只校验 `0.2.0-rc.2`、`0.2.1-rc.2`…`0.2.1-rc.5`（见 `cli/adapters/dsh/index.mjs` 的 `validated` 集合）。把引擎升到 `0.2.2-rc.5` 会让 `dst cli` 和 `dst run` 直接 `ADAPTER_UNAVAILABLE`（退出码 3），而 `dsh-tui update` 恰恰会拉到这个版本。当前固定在 **0.2.1-rc.5**。

另外，**不要在有 DS/Orca 会话活着时重装这个包**：运行中的 dsh 进程锁着 `koffi.node`，npm 会以 `EBUSY` 失败并把 `node_modules` 留在半装状态（表现为 `dsh: startup failed: N required plugins did not activate`）。换版本先退出所有 DS 会话，再执行 `npm install -g @deepseek-ai/dsh@0.2.1-rc.5`。

升级后复测 DeepSeek 能力，适配器仍然给不出凭据状态和模型清单：

```powershell
dsh-tui cli auth status --json    # ok:false, CAPABILITY_UNAVAILABLE (exit 3)
dsh-tui cli models list --json    # deepseek-official / deepseek-account / bohrium，models 全为空
```

所以 DeepSeek 侧走的是端点档案（`workbench/endpoint_profiles.py`），不是账号。

### 合并后重启正式实例

从主目录执行，确认接口返回 `mode: production`，再检查改动涉及的功能：

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\workbench\start_workbench.ps1 -Restart -NoBrowser
Invoke-RestMethod http://127.0.0.1:19065/api/health
```

### 查看运行日志
```powershell
Get-Content ".\01_state\workbench.log" -Tail 50
```

## Action graph canvas and scoped dispatch

Cards use `project.action_graph` as the editable source of truth for steps, owners, status, blockers, positions, and relations. `workbench/action_graph.py` normalizes the schema and projects active steps and blockers back to legacy `next_actions` and `blockers` fields. Drive merges and legacy API updates reconcile into the graph to preserve layout and relations.

The detail drawer includes a native ESM canvas in `workbench/static/action_canvas.js`. Select one or more steps and choose “对此派单” to save the canvas and move to Smart Dispatch. `POST /api/llm/generate-prompt` accepts `selected_node_ids`; the server passes only those nodes and edges internal to the selection to prompt construction. Missing IDs return HTTP 400 instead of falling back to whole-card dispatch.
