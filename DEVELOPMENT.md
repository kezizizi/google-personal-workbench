# 个人工作台内部开发手册

本手册面向所有在本仓库工作的 AI Agent 与维护者，描述**当前代码**的边界、模块分工、数据布局、命令与红线。文档与代码不一致时以 worktree 里的实际代码与测试为准。

权威文档集：`README.md`、`RELEASE_README.md`、`docs/PRODUCT_SPEC.md`、`GLOSSARY.md`、`docs/adr/`、本手册、`STYLE.md`、`AGENTS.md`、`PRIVACY.md`、`SECURITY.md`、`CONTRIBUTING.md`、`CHANGELOG.md`。

## 1. 现状速览

- **后端**：纯 Python 3 标准库（无 pip 运行时依赖），入口 `workbench/server.py`，默认监听 `http://127.0.0.1:19065/`。
- **前端**：**只有 React 一套界面**（Vite 8 + Tailwind 3 + Radix 原语，shadcn 风格组件）。源码在 `src/`，构建产物输出到 `workbench/static/dist/`，由 `server.py` 在 `/` 与 `/dist/*` 下托管。旧原生前端已删除；构建产物缺失时 `/` 返回中文构建提示页，**不存在第二套回退界面**（见 ADR 0019）。
- **Python 版本**：统一 3.15（`pyproject.toml` 的 `requires-python`、`.github/workflows/ci.yml`、`workbench/tests/run_all.py` 都要求 3.15）。
- **数据**：运行期只读写 `Data Dir`；源码树只含代码、示例配置与模板。
- **API**：HTTP/WS 形态冻结，由 `workbench/tests/api_routes.snapshot` 快照守住（见 ADR 0017）。
- **运行时有且只有一个档位**：`public`（`workbench/config.py` 的 `RUNTIME_PROFILE`）。环境变量 `WORKBENCH_PROFILE` / `WORKBENCH_PRIVATE` / `WORKBENCH_COMMERCIAL` 只在一次性迁移读取处出现，不决定路径、端口或功能。

## 2. 仓库结构

```text
/
├── src/                     # 唯一前端：React + TypeScript
│   ├── App.tsx              # 应用外壳：五个固定区域、hash 路由（lib/routes.ts）与覆盖层
│   ├── components/          # 界面组件（含 ui/ 基础控件）
│   ├── hooks/               # useWorkbench / useCardGraph
│   ├── lib/                 # api.ts（唯一 API 客户端）、model.ts、apiTypes.ts、overlays.ts 等
│   └── index.css            # Tailwind 入口 + :root 设计 token（唯一样式来源）
├── index.html               # Vite 页面模板
├── tailwind.config.cjs      # 把 index.css 的 CSS 变量映射成工具类
├── vite.config.ts           # 开发代理与构建输出（outDir=workbench/static/dist）
├── package.json             # 前端脚本与锁定依赖
├── workbench/               # 后端与运维脚本
│   ├── server.py            # 启动/关闭、显式路由表、安全校验、静态服务
│   ├── *_routes.py          # 各领域 HTTP 处理方法（WorkbenchHandler 的 mixin）
│   ├── <domain>.py          # 领域模块（业务逻辑，不导入 HTTP 层）
│   ├── config.py            # 唯一配置入口：路径常量、配置读写校验、端口、锁、日志、CLI 发现
│   ├── timezones.zip        # 打包的 IANA 时区数据
│   ├── tests/               # 全部后端与浏览器验收测试
│   └── start_workbench.ps1 / .vbs / register_startup.ps1
├── scripts/                 # 独立 CLI：微信采集器、打包脚本
├── config/                  # 只有 *.example.json 与 dispatch_prompt.md 模板
├── 1_state/                 # 只有 ACTIVE_PROJECTS.sample.json 模板
├── marketing/               # 落地页与演示媒体
└── docs/                    # PRODUCT_SPEC、ADR、agent 约定
```

仓库根另有一组 Windows 批处理入口：`启动工作台.bat`、`一键启动.bat`、`环境检测.bat`、`检查更新.bat`、`初始化配置.bat`，它们分别转调 `workbench/start_workbench.ps1`、`updater.py`、`launcher.py`。

## 3. Data Dir 布局

默认 `Data Dir` 是 `%USERPROFILE%\.personal-workbench`；可用 `WORKBENCH_DATA_DIR` 覆盖；打包安装使用安装目录下的 `data/`。运行期目录结构：

| 路径 | 内容 |
| :--- | :--- |
| `config/` | `workbench.json`、`wechat.json`、`tools.json`、`memory.md`、可选 `.env` |
| `00_profile/` | `USER_PROFILE.md`、`AGENT_ROUTING.md`（本机画像，不上传） |
| `workbench.db` | **唯一的数据库**（SQLite）：卡片、步骤图、分类、日程、候选卡、卡片动态。只有 `Store` 打开它；备份、恢复和导出见 §4.5 |
| `backups/` | `db/`（每日备份 `daily-*.db`、手动备份 `manual-*.db`、恢复前快照 `pre-restore-*.db`）与 `legacy-<时间戳>/`（首次迁移时移入的旧版 JSON 原文件） |
| `01_state/` | 账本与日志：`import_source_progress.json`、`chat_history.json`、`workbench.log`（旧版的 `ACTIVE_PROJECTS.json` / `.md`、`local_schedules.json`、`import_candidates.json`、`card_activity.jsonl` 只在升级时出现一次，迁移后移入 `backups/legacy-*`） |
| `02_inbox/wechat/` | 微信归档（`YYYY-MM-DD_HHMM_wechat_raw.md/json`、附件登记、仅归档子目录）与 `.collector.lock` |
| `02_inbox/manual_uploads/` | 手工上传的附件原件 |
| `03_daily_briefs/` | 每日简报 |
| `04_handoff/` | 外部 Agent 结果归档 |
| `05_dispatch_logs/` | `dispatch_history.jsonl` 与按月的派单日志 |
| `runtime/` | `wechat-collect/`、`dispatches/`、`assistant-accounts.json`、`endpoint-profiles.json`、`brief-generation.lock` |

模板见 `config/*.example.json`；示例卡片见 `1_state/ACTIVE_PROJECTS.sample.json`（旧版 JSON 形状，放进 `01_state/` 后首次启动会被迁入数据库）。配置加载、校验与迁移只在 `workbench/config.py`（缺文件时按 `DEFAULTS` 生成等价空配置，不报错）。

## 4. 后端分层

### 4.1 `server.py` 只做四件事

1. 启动/关闭与端口绑定（`WorkbenchServer`）；
2. 请求分发（显式路由表）；
3. 安全校验：Trusted Local（回环地址、Host、Origin、`Sec-Fetch-Site`）、CSRF、`Content-Type: application/json`、请求体上限；
4. 静态服务：只提供 React 构建产物。

业务逻辑不在 `server.py`，全部在领域模块。

### 4.2 显式路由表

| 表 | 作用 |
| :--- | :--- |
| `GET_ROUTES` / `STREAM_ROUTES` | 精确路径 → 处理函数；`/api/events/stream` 是 SSE |
| `POST_ROUTES` | 精确路径 → `PostRoute(handler, stage, test_allowed, state_write)` |
| `GET_PREFIX_ROUTES` / `POST_PREFIX_ROUTES` / `STREAM_PREFIX_ROUTES` | 前缀族：`/api/wechat/jobs/`、`/api/setup/`、`/ws/` |

`PostRoute.stage` 有三种：空串（普通路由，受隔离测试白名单约束）、`early`（在测试白名单之前分发：会话/波次、账号、端点档案）、`installation`（安装与设置，请求体上限 64 KiB）。`test_allowed` 决定隔离测试实例是否放行，`state_write` 决定状态写入异常统一映射为 503/500/400。请求处理方法是各 `*_routes.py` 里的 mixin 方法，`WorkbenchHandler` 把它们组合起来。

### 4.3 领域模块对照

| 领域 | 模块 | 关键符号 |
| :--- | :--- | :--- |
| 配置 | `config.py` | `load_config`、`save_config`、`DEFAULTS`、`DATA_DIR`、`STATE_LOCK`、`_resolve_port`、`reload_runtime_configs` |
| 运行时 | `workbench_runtime.py` | `Runtime`（时钟、后台调度器、事件总线）；`clock()`、`spawn()`、`every()`、`wait()`；测试用 `FakeClock`、`ManualScheduler`、`using()`。后台线程一律经 `spawn`/`every` 启动，业务代码取时间一律用 `clock()`（真实操作系统时间的比较要写 `# os-time:` 注释） |
| 运行时环境 | `runtime_environment.py` | `setup_logging`、`ensure_proxy_env`、`run_cmd`、`test_data_root` |
| 存储 | `storage.py` | `atomic_write_json`、`atomic_write_text`、`load_json`、`parse_structured_notes`、`render_projects_markdown` |
| 统一数据模块 | `store.py`、`store_db.py`、`store_migration.py`、`store_backup.py`、`store_routes.py` | `Store`（卡片、步骤、步骤关系、分类、日程、候选卡的领域读写，唯一打开数据库的模块）、`Actor`、`RevisionConflict`、`ChangeFeed`、`store_runtime`；`store_db` 是 SQLite 持久层，`store_migration` 是旧 JSON 一次性迁移，`store_backup` 是每日备份、恢复与导出 |
| 卡片 | `action_cards.py`、`action_graph.py` | 卡片增删改、步骤图归一化、下一步与卡点投影 |
| 日程来源 | `local_schedules.py` | 本地日程 CRUD、统一来源视图 |
| 总览/简报 | `overview.py`、`daily_brief.py` | `build_overview`、`overview_adapters`、`start_brief_schedule` |
| 导入 | `import_sources.py` | 候选卡登记与重复合并（粘贴/微信分析共用） |
| 收件箱 | `inbox.py`、`inbox_routes.py`、`candidate_landing.py` | 条目类型登记与队列（`ITEM_TYPES`，本期只有候选卡）、批量确认/忽略、落地默认值与预选建议；落地本身是 `Store.confirm_candidate` |
| 附件 | `attachments.py` | 原路径零拷贝登记与挂卡台账 |
| 微信 | `wechat_collect_runtime.py`、`wechat_jobs.py`、`wechat_pipeline.py`、`wechat_archive.py`、`wechat_rules.py`、`wechat_backfill.py`、`wechat_scope_board.py`、`wechat_collect_query.py`、`wechat_diagnostics.py`、`collect_deadline.py` | 采集轮次与阶段、任务回执、归档、分析、会话规则、新会话确认后补分析、助手引导的采集范围看板（ADR-0044：扫描 → 同意披露 → 身份 → 三列看板 → 应用/撤销，经 `POST /api/wechat/scope`） |
| 工具 | `workbench_tools.py`（工具注册表与参数校验）、`dispatch_tools.py`（派单与内置助手共用的工具定义）、`dispatch_grants.py`（派单授权令牌与调用幂等账本）、`tool_routes.py`（`POST /api/tools/call`，凭 Bearer 令牌）、`standing_grants.py`（助手连接的长期令牌：只存哈希，范围 `manual`，ADR 0039）、`assistant_connections.py` / `connection_routes.py`（设置里的「助手连接」：状态检测、写助手配置、握手；`/api/assistant-connections`，只在用户点击后写文件；测试实例必须用 `WORKBENCH_ASSISTANT_CONFIG_ROOT` 指向假配置目录）、`workbench_tool_client.py` / `workbench_mcp.py` / `workbench_tool.py`（回环客户端、MCP 服务器、内部工具命令；不导入存储，工作台未运行时报错） |
| 内置执行器 | `builtin_runner.py`（后台以结构化输出启动 Claude Code、Codex、Antigravity 和 DeepSeek Harness：隐藏窗口、临时 MCP 配置、中断/追加/恢复、计划模式、重启恢复、同目录排队与隔离工作区 `isolate`）、`agy_acp.py`（Antigravity ACP 握手与提示词输入）、`agent_events.py`（各助手逐行 JSON → 统一助手事件）、`run_routes.py`（`/api/runs`、`/api/runs/events`）；多助手派单由主导经 `start_assignment` / `read_assignments` 工具启动分工（`builtin_runner.start_assignment`，分工是同一派单里的另一次运行，上限 3、不可嵌套；ADR 0022）；事件与运行记录存在 Store 的 `agent_events`、`runs` 表，经 `/ws/events` 推送 `agent_event` / `run_state` / `run_notice` | 假助手夹具 `tests/fixtures/fake_assistant.py`；测试实例只在 `WORKBENCH_TEST_FAKE_ASSISTANT=1` 时使用它，绝不启动真实助手 |
| 派单 | `dispatch_routes.py`（账号、端点与 `/ws/events` 推送）、`assistant_runtime.py`（账号与端点的切换，切换时停下受影响的运行）、`session_process_identity.py`、`process_tree.py`、`execution_directory.py`、`dispatch_history.py`、`dispatch_prompt.py`、`dispatch_adapters.py`、`orca_dispatch.py`、`ws_protocol.py`、`workbench_mcp.py` | 进程树、Orca 派单（含助手提问的回答）、MCP |
| 微信分析 | `analysis_stream.py`、`llm_service.py` | ADR-0032/0037：整轮归档一次流式请求（`split_run_batches` 仅在装不下时按完整会话分批），不传 `reasoning_effort`/`thinking`，无总时限只有空闲窗口（`ANALYSIS_IDLE_SECONDS`），失败即停并带 `failure_cause`，不留部分结果；`POST /api/wechat/analyze/cancel` 取消。上下文窗口按模型名估计（`model_context_tokens`）。证据行与「原文」（`source_text`，ADR 0042）的解析、合并、截断与落卡文本在 `evidence_lines.py`。测试：`wechat_whole_run_test.py`、`wechat_whole_run_stream_test.py`（本机回环 SSE 假模型） |
| 助手 | `assistant_chat.py`、`assistant_skills.py`（一句话记录 `create_entry`/`create_card`、收件箱整理 `triage_inbox`/`inbox_batch`、解释 `explain_why`、检索 `search_workbench`；检索与整份读取都只经过采集范围内允许分析的微信会话）、`llm_service.py`、`llm_protocol.py`、`assistant_accounts.py`、`endpoint_profiles.py`、`antigravity_credentials.py` | 内置助手会话与工具（写工具只产生 `Store` 里的提议，`apply_proposal` 才执行）、LLM 统一入口（测试模式下可用 `WORKBENCH_FAKE_MODEL_SCRIPT` 指向脚本化假模型）、账号与端点档案 |
| 设置/迁移 | `settings_routes.py`、`onboarding.py`、`onboarding_preferences.py`、`config_migration.py`、`migrate_private_model.py`、`agent_catalog.py` | 安装向导、偏好读写、旧配置迁移、助手目录 |
| 系统 | `system_picker.py` | Windows 原生文件/文件夹选择器与资源管理器定位 |

另有仓库根的 `launcher.py`（发行包启动器）与 `updater.py`（更新器），不在 `workbench/` 内。

单个源码文件（测试除外）不超过 1000 行。

### 4.4 配置只有一个入口

`workbench/config.py` 是唯一的配置加载入口：三个 JSON 加 `memory.md` 全部经 `load_config` / `save_config` 校验读写，`DEFAULTS` 定义空模板，`reload_runtime_configs()` 在迁移后把新值刷新到按值导入的模块。

### 4.5 统一数据模块（Store）

ADR 0020：`store.py` 提供按领域设计的读写接口，底层是 Data Dir 里的单个 SQLite 数据库 `workbench.db`（标准库 `sqlite3`，进程内每个文件只有一个写连接，`store_db.Database`）。调用方只看到领域字段、`id` 与 `revision`，不接触存储形状。

- **表**：`cards`、`categories`、`schedules`、`candidates`（每行 `id`、`position`、`revision`、整条记录的 JSON `body`，外加只为查询服务的索引列，例如日程的 `start_day/end_day`）、`activity`（卡片动态）、`meta`（看板级字段、迁移标记、版本）。步骤图仍嵌在卡片记录里（#40）。
- **revision**：每条记录带 `revision`，新建为 1（迁移来的旧数据缺省为 0）；更新、删除必须带 `expected_revision`，不符抛 `RevisionConflict`（HTTP 409，`code=revision_conflict`，附当前记录）。
- **一条写路径**：所有写入（领域方法、`Store.edit()` 工作副本的 `save_*`、卡片工作区命令）都在一个 SQLite 事务里完成：写数据、追加卡片动态、需要时执行账本类文件步骤，任一步失败整体回滚；提交后经 `ChangeFeed` 发布 `store_change` 事件，`/api/events/stream` 与 `/ws/events` 把它推给前端。领域方法自己管理 revision（改步骤不改卡片 revision）；`commit_documents`（迁移期模块用）把整份文档与库里现状比较，内容变了而 revision 没变的记录统一加一、各记一条动态。进程内写者仍先取 `STATE_LOCK`（候选卡先取 `IMPORT_CANDIDATE_LOCK`），再进入数据库事务；读不需要锁。数据库写入失败以 `CompoundStateWriteError`（`failed_step: "database"`）报告。
- **候选一步落地**（ADR 0024，#49）：`Store.confirm_candidate(id, expected_revision, landing)` 在一个事务里完成“建日程 / 建行动卡 / 追加进展 + 附件挂到落地的卡或日程 + 候选置为已处理 + 卡片动态（写入者 `Actor(kind="candidate")`）+ `store_change`”，先校验后写，任何一步失败整体回滚、不发布事件；`ignore_candidate` / `restore_candidate` 是仅有的另外两个改变候选状态的入口（通用 `update` 不再接受 `state`，已处理的候选不能再编辑）。批量时每条候选各自一个事务。接口：`GET /api/inbox?type=&state=pending|handled`、`POST /api/inbox/candidates {action: confirm|ignore|restore, items}`。预选建议只来自卡片与日程（`candidate_landing.suggest_landing`），绝不自行落地。
- **HTTP**：`GET /api/store/{cards,steps,relations,categories,calendar-entries,candidates}`（`?id=` 取单条，步骤与关系需 `card_id`；`calendar-entries?start=&end=`（YYYY-MM-DD，含开始、不含结束）取区间内的发生：数据库先按日期预筛，再按重复规则展开，重复发生带 `occurrence_id` / `occurrence_date`；`op=update` 单独提交 `fields.occurrence_completion={date, done}` 修改重复待办某天的完成状态）、`GET /api/store/activity`，`POST /api/store/<集合>`（`op`、`id`、`card_id`、`expected_revision`、`fields`、`actor`）。
- **删除分类**（ADR 0030）：`Store.delete_category(id, expected_revision, actor, *, delete_entries=False)` 在单事务内把该分类下卡片的 `category` 置空（revision+1、卡片写一条 `category_deleted` 动态、发 `store_change`），日程默认同样置空；`delete_entries=True` 时日程整条删除（重复系列一起删，卡片 `linked_source` 指向它们的一并清除），卡片仍只转入未分类。没有“至少保留一个分类”或“分类仍被使用”的拒绝规则。`POST /api/store/categories` 的 `op=delete` 接受布尔 `delete_entries`；删除前统计用 `GET /api/store/categories?id=&usage=1`（返回 `usage: {cards, entries}`）。被删分类名记在 `meta.deleted_category_names`；手动新建同名分类会把名字移出该列表。
- **首次启动迁移**（`store_migration.py`）：先把旧 `01_state/` 里的 `ACTIVE_PROJECTS.json`、`local_schedules.json`、`import_candidates.json`、`card_activity.jsonl` 读入并逐项校验，再在**单个事务**里建表、写入、核对数量与内容；旧的 `next_actions` / `blockers` 列表在迁移时并入步骤图。成功后把旧文件（含 `ACTIVE_PROJECTS.md`）移入 `backups/legacy-<时间戳>/`。任何一份损坏、结构不对或核对不一致，抛 `StoreDataError`：`server.py` 在绑定端口之前拒绝启动并打印原因，库文件不留痕迹，旧文件原样保留。事务已提交而移动中途失败时，迁移标记里的 SHA-256 保证下次启动只是接着移走（旧文件被改动过则拒绝启动，避免新旧数据分叉）。
- **备份与恢复**（`store_backup.py`）：经 Runtime 调度器（`workbench_runtime.every`）每小时检查，当天没有就做一份每日备份（SQLite 备份接口，保留最近 14 份）；`POST /api/store/backups` 立即备份，`GET /api/store/backups` 列表，`POST /api/store/restore {"name"}` 校验备份、先留一份恢复前快照再整体替换，并推一条 `resync` 事件。
- **导出**：`GET /api/store/export` 下载全部数据的 JSON，`GET /api/store/export-card?id=` 下载单张卡片的 Markdown。写入时不再生成 Markdown 副本。
- **迁移期文档访问**：日程与导入模块经 `Store.edit(projects=, schedules=, candidates=)` 持锁读-改-写（返回 `Workspace`，用 `save_*` 提交；`save_projects` / `save_schedules_with` 可夹带账本文件步骤），只读用 `read_projects_doc / read_schedule_items / read_candidate_rows / read_categories`。模块用 `local_schedules.workspace_store()`（即进程共用的 `default_store()`）取 Store。
- **路径**：`config.STORE_DB`、`STATE_DIR`、`BACKUPS_DIR`；测试用 `tests/store_fixtures.py` 的 `isolated_store(root)` 替换，并用 `seed()` / `projects()` / `schedules()` 读写文档，不再碰数据文件。
- 下一步和卡点从卡片的步骤图计算。旧版卡片更新接口仍接受列表输入，通过步骤图保存变更。

### 4.6 派单运行时

派单只有两种方式（ADR 0022）：内置执行器经 `/api/runs`（单助手，或多助手时必须指定主导，其余成员的分工由主导经工具启动；主导进程退出或被中断时，同一派单里未结束的分工自动停止并在时间线记下原因），Orca 经 `/api/dispatch/send`（助手提问由用户在命令面板回答，`POST /api/dispatch/orca/answer`，助手经回写通道 `read_card` 的 `user_answers` 读取）。旧的无界面会话与卡内编排（`/api/sessions`、`SessionManager`、`DispatchCoordination`）已在 #73 删除。详见 [派单 API](docs/api-dispatch-v2.md)。

## 5. 前端结构

- `src/App.tsx`：应用外壳，五个固定区域：看板 `#/`、日历 `#/calendar`、收件箱 `#/inbox`、派单 `#/dispatch`、设置 `#/settings[/标签]`；`#/card/<id>` 是卡片详情页，`#/workspace/...` 是派单的旧地址别名。简报与 AI 助手是页头里随处可开的抽屉，对话框只用于短确认与短表单（`src/lib/overlays.ts`）。
- `src/lib/api.ts`：**唯一**的类型化 API 客户端，统一处理 CSRF（从页面 `<meta name="workbench-csrf">` 读取，403 时刷新一次重试）与错误。新增请求一律加在这里，不要在组件里裸写 `fetch`。
- `src/components/`：界面组件；`src/components/ui/` 是基础控件，每个控件一个文件，从 `@/components/ui` 引用；取值规范见 `STYLE.md`。组件保持小而聚焦。
- `src/components/next-ui/`（样式在 `src/styles/next-ui.css`）：新版页面唯一的共享组件库——按钮、下拉、开关、分段与标签页、弹窗、浮层菜单、Toast、折叠区、空状态、禁用原因、时间选择器、勾选框、通用浮层、抽屉、提示条、进度条（UX-02）。新版页面一律复用，不在页面 CSS 里重写这些类（`npm run lint:css` 强制）。组件目录页：构建后打开 `/#/__next-ui`（仅前端路由，不进导航），对应测试 `workbench/tests/next_ui_browser_test.py`。
- `src/index.css`：唯一样式来源，`@tailwind` 三行之上是 `:root` 设计 token；`tailwind.config.cjs` 把这些变量映射成 `bg-card`、`rounded-card`、`shadow-paper` 等工具类。改视觉先看 [STYLE.md](STYLE.md)。
- 开发服务器 `npm run dev` 把 `/api` 与 `/ws` 代理到 `http://127.0.0.1:${WORKBENCH_PORT||19065}`，直接从运行中的后端拉 CSRF token。

前端命令：

```powershell
npm ci                # 安装锁定的前端依赖
npm run typecheck     # tsc --noEmit
npm run build         # 构建到 workbench/static/dist
npm test              # node --test 跑 src/lib/*.test.mjs
```

## 6. 运行与调试

### 正式实例

`19065` 端口固定属于正式实例（main 检出的常驻服务）。登录自启由 `workbench/register_startup.ps1` 写入启动文件夹的 `PersonalWorkbench.lnk` 指向 `workbench/start_workbench.vbs`，后者静默调用 `workbench/start_workbench.ps1 -NoBrowser`。手动重启：

```powershell
powershell.exe -NoProfile -ExecutionPolicy Bypass -File .\workbench\start_workbench.ps1 -Restart -NoBrowser
Invoke-RestMethod http://127.0.0.1:19065/api/health
```

`/api/health` 返回 `{ok, mode, profile, port, port_source}`，`port_source` 为 `default`（正式实例）、`env`（显式指定）或 `auto`（自动分配）。

### 隔离测试实例

改后端时不要占 `19065`。设 `WORKBENCH_MODE=test`，不设 `WORKBENCH_PORT` 时从 `18766` 起自动选空闲端口，数据目录落在系统临时目录下按端口隔离：

```powershell
$env:WORKBENCH_MODE = "test"
python workbench/server.py
# 启动行会打印实际地址与数据目录
```

也可用 `WORKBENCH_DATA_DIR` 指定独立数据目录。`WORKBENCH_PORT` 显式指定时端口被占用会直接报错退出，不会静默退化。

### 合成数据实例（19066）

用于前端巡检、截图与设计素材，全部使用虚构数据且不访问任何外部模型或网络：

```powershell
# 前台启动（默认端口 19066，每次启动自动重置为同一份合成数据；Ctrl+C 关闭）
py -3.15 workbench/fixture_instance.py

# 后台启动 / 重置 / 关闭
py -3.15 workbench/fixture_instance.py --background
py -3.15 workbench/fixture_instance.py --background --reset   # 停掉旧进程并重置合成数据
py -3.15 workbench/fixture_instance.py --stop                 # 关闭后台实例

# 可选参数：自定义端口或空目录
py -3.15 workbench/fixture_instance.py --port 19067 --data-dir C:\path\to\empty_dir
```

护栏与 mock 机制：
- **目录护栏**：`validate_fixture_data_dir` 与 `config.py` 拒绝指向 `~/.personal-workbench`、源码目录（`.workbench-test*` 除外）、符号链接或任何非空且缺少 `.fixture_instance.json` 标记的目录；端口拒绝 `19065` 与 `18765`。
- **模型与外部来源 mock**：实例以 `WORKBENCH_MODE=test` 与 `WORKBENCH_FIXTURE_MODE=1` 运行。`fixture_data.fixture_model_reply` 为简报、对话、派单提示词生成和文本/微信分析返回固定的合成结果，不触发任何外部 HTTP 请求或订阅 CLI；`endpoint_profiles` 返回合成余额；`WORKBENCH_TEST_FAKE_ASSISTANT=1` 与沙盒 `WORKBENCH_ASSISTANT_CONFIG_ROOT` 隔离本地助手配置；微信采集在实例配置中关闭（`wechat.json` 的 `enabled=false`、`cli_path=""`），且 `server.py` 在 `TEST_MODE` 下拒绝 `/api/collect/wechat` 等采集路由并跳过定时采集，只保留合成归档样本。

### 前端巡检（19066）

巡检脚本 `workbench/patrol.py` 基于 Python Playwright 与 `axe-core`（`devDependencies` 中唯一批准的例外，见 `AGENTS.md`，通过 `npm ci` 安装到 `node_modules/axe-core/axe.min.js`），按状态清单 [`docs/ux/patrol-states.json`](docs/ux/patrol-states.json) 在桌面（1440×900）与手机（390×844）两个尺寸采集全页截图、可访问性树、axe-core 违规、控制台/网络报错、可见文本、`data-feature` 标记与元素尺寸，并运行 `workbench/patrol_detectors.py` 中的确定性检测器。

```powershell
# 一键自启 19066 合成数据实例并全站巡检（产出到 .workbench-patrol/，不入 git）
py -3.15 workbench/patrol.py --start-fixture

# 只跑某一页的状态（如 board、card、calendar、inbox、dispatch、settings、shell）
py -3.15 workbench/patrol.py --start-fixture --page board

# 对已运行的 19066 合成实例巡检并指定输出目录
py -3.15 workbench/patrol.py --base-url http://127.0.0.1:19066 --out-dir .workbench-patrol
```

护栏与测试：
- **全部新版**：`--versions next` 在每个页面加载前写入 `workbench.ui.pageVersions`（七项全为 `next`）；`--versions legacy` 全部旧版；默认不写入（浏览器没有存储值时，界面默认为新版）。状态可带 `next_actions`、`next_route`、`next_title`（新版专用步骤、起始路由、标题）与 `next_only`（只在新版跑）；步骤带 `"optional": true` 时找不到控件就跳过。`--ids BOARD-04,CAL-02` 只跑指定状态。单个状态失败不中断整轮，记入报告「未能到达的状态」，命令退出码为 1。
- **目标护栏**：`validate_patrol_target` 拒绝 `19065`、`18765`、非回环主机及 `~/.personal-workbench` 真实数据目录，并在运行前校验 `/api/health` 处于 `mode=test`。
- **测试归属**：巡检本身耗时较长，不进入 `run_all.py`；确定性检测器与护栏单测在 `workbench/tests/patrol_detectors_test.py`，随 `run_all.py` 执行。

### 源码头直接启动

```powershell
python workbench/server.py
```

默认绑定 `19065`；本机正式实例在跑时该端口被占用，服务器会直接报错退出，此时改用上面的隔离测试实例或显式指定一个空闲端口。源码树没有构建产物时 `/` 会显示构建提示页；先 `npm ci && npm run build` 才能看到界面。

## 7. 测试

全部后端与验收测试（会先构建 React、再跑前端单测，然后逐个执行 `workbench/tests/*_test.py`）：

```powershell
python workbench/tests/run_all.py
```

`run_all.py` 的硬约束：必须 Python 3.15；必须能在 PATH 找到 `npm`；给子进程注入 `WORKBENCH_MODE=test`、`PYTHONUTF8=1` 并把回环地址加进 `NO_PROXY`；`assistant_account_switch_test.py` 单独用生产语义与临时数据目录；`release_acceptance_test.py` 接收当次生成的源码 ZIP。

只跑冒烟测试（自行启动/清理隔离实例，末行 `SMOKE_TEST_ALL_PASSED`）：

```powershell
python workbench/tests/smoke_test.py
```

关键门禁：

| 测试 | 守什么 |
| :--- | :--- |
| `api_routes_test.py` | 路由清单与 `api_routes.snapshot` 一致；路由处理函数存在；POST 白名单/阶段集合不变 |
| `privacy_scan_test.py` | 已跟踪文件里不出现作者邮箱、真实 `wxid`、本机用户目录路径等个人信息 |
| `security_hardening_test.py` | Trusted Local、CSRF、Host/Origin、路径穿越与权限边界 |
| `server_split_config_test.py` | 拆分后各模块绑定同一套配置 |
| `default_profile_test.py` / `public_config_test.py` / `private_profile_test.py` | 空 `Data Dir` 以 `public` 启动、模板可启动、旧 `private` 迁移 |
| `react_entry_test.py` / `react_shell_browser_test.py` / 各 `*_browser_test.py` | 根路径只提供 React（缺构建时是提示页）与浏览器实测；需要 Playwright |
| `orca_dispatch_test.py` | 假 Orca 回执、内部工具回写、手动结束、授权到期 |
| `release_acceptance_test.py` | 发行包验收 |

浏览器测试依赖已有的 Python Playwright（`python -m pip install playwright` 与 `python -m playwright install chromium`），不新增 npm 依赖。所有测试通过 HTTP/WS + 隔离 `Data Dir` 验证外部行为，不为内部函数补单测替代端到端。

**API 冻结**：任何路由增删都会让 `api_routes_test.py` 变红，必须显式更新 `api_routes.snapshot` 才能通过。本仓库整改期间不允许改名或合并路由。

### Orca 手动验收

使用临时 `WORKBENCH_DATA_DIR` 和空闲的非默认 `WORKBENCH_PORT`。真实 Orca 启动需要生产模式，自动测试始终使用假回执。建一张带目标、完成标准和步骤的样例卡，在 Orca 模式用本地模板生成简报，然后发给主导助手。让主导助手用内部工具命令提交一条样例进展，再用 `end_dispatch` 提交结论。

核对卡片动态和派单日志会显示结束与结论，进展出现在该卡的待核验条目里。再发一单，从派单日志手动结束，核对旧授权被拒绝。手动结束操作只影响工作台派单，Orca 会话由 Orca 管理。

## 8. 红线与坑点

1. **Python 3.15**：默认 PATH 上的 `python` 可能是其他版本，命令一律显式用 3.15 解释器；`run_all.py` 会直接拒绝其他版本。
2. **不新增依赖**：pip 与 npm 都不加运行时依赖（Playwright 是既有的测试期依赖）。
3. **不改 main 检出**：本机正式实例跑在 main 检出目录，只在本 worktree 内改动，不直接重启正式实例。
4. **Trusted Local + CSRF**：所有 REST 变更必须走本机地址并带 `X-CSRF-Token`；不要绕过安全校验做调试后门。
5. **隔离测试实例的边界**：`WORKBENCH_MODE=test` 会拒掉写外部状态、调外部模型的动作，`/api/dispatch/send` 仅放行 `direct_chat` 通道；被拒时统一返回 403「该操作在隔离测试实例中不可用」。放行清单在 `server.py` 各 `PostRoute.test_allowed`。
6. **代理**：本机若有全局代理，回环请求要加进 `NO_PROXY`（`127.0.0.1,localhost`），否则测试会走代理失败。
7. **受保护微信子树**：`02_inbox/wechat/` 下由 `wechat.protected_subtrees` 与 `_archive_only` 标记的会话不得读取、列举、引用或上传。
8. **隐私扫描**：不要在文档、测试夹具、示例里写入真实姓名、邮箱、`wxid`、本机绝对路径或真实会话名；占位值必须登记进 `privacy_scan_test.py` 的 `WHITELIST`。
9. **路由快照**：见第 7 节，改路由必须同步更新快照并说明理由。

## 9. 发布与更新

源码包与 Windows 可执行包使用独立更新通道。打包与验收：

```powershell
.\build_release.ps1 -OutputPath .\dist\source.zip
python scripts\package_release.py .\dist\source.zip
python workbench\tests\release_acceptance_test.py .\dist\source.zip
```

编译包用 `build_compiled_release.ps1 -Packager PyInstaller|Nuitka`。安装、升级、回滚、更新的用户侧说明见 [RELEASE_README.md](RELEASE_README.md)。

## 已移除的 Google 一次性导入（#63）

v2.0 曾一次性导入 Google 日历与任务；v2.1 起工作台不再含任何 Google 代码。升级前保存的 Google 授权凭据条目（`google:bundle`）留在凭据库里，已不再被使用，可在设置「旧数据迁移」页点击“移除已保存的 Google 授权”（需二次确认，只删除这一条凭据）。

数据库 `meta.google_cutover` 与数据目录里的 `google_import.json` 是 v2.0 遗留标记：新代码不再读写，也不删除，它们存在不影响启动（`legacy_google_markers_test.py` 覆盖）。按 ADR-0021，导入器、设置页入口与 `POST /api/settings/google-import` 已在 v2.1 删除。
