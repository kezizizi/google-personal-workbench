# 个人工作台内部开发手册

源码默认使用 `WORKBENCH_PROFILE=portable`。私用实例通过 `WORKBENCH_PROFILE=private` 显式启用。私用 Google 同步需要本机 config/google_config.json，可从同目录的示例配置填写。

Windows 发行包启动与 Google 配置见 [发行版使用说明](RELEASE_README.md)。运行 build_release.ps1 生成 dist/personal-workbench.zip。


> 面向个人多线事务（学业科研、党务、兼职辅导员、求职实习、工作台基建）的**本地枢纽与多 Agent 协作调度台**。  
> 私用默认运行地址：`http://127.0.0.1:19065/`｜技术栈：纯 Python 3 标准库后端 + 原生 HTML / CSS / ESM 前端（零构建依赖）。

本文档面向所有在本仓库工作的 AI Agent（Antigravity / WorkBuddy / DeepSeek / Claude Code / Codex 等），用于在 1 分钟内看清系统边界、数据真相源、模块分工、接口与日常运维红线。

> **改前端先读 [`STYLE.md`](STYLE.md)**：颜色、圆角、字号、图标、组件结构与反模式都在里面，新组件照抄 token，不要重新发明。

---

## 1. Agent 必读硬性红线

1. **隐私隔离红线**：严禁任何 Agent 读取、列举、引用或上传 `02_inbox/wechat/zhaoqing/` 目录。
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
│   ├── orca_service.py            # Orca 本地执行底座状态探测与直发派单（Git / 普通目录双模式）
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
│   └── GEMINI_DAILY_BRIEF_SOP.md  # 每日 09:00 简报生成 SOP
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
| [orca_service.py](workbench/orca_service.py) | `get_orca_status`, `send_orca_dispatch`, `detect_workspace_mode` | 探测 Orca 运行时与已安装 CLI Agent，按 Git / 普通目录双模式注册工作区并直发拉起 `Codex` / `Antigravity` / `DeepSeek` |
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
  - `orca`（直发 Orca 本地执行底座：支持 `Codex`、`Antigravity`、`DeepSeek`，自动识别 Git 仓库与普通本地目录，不拷贝文件、不额外 `git init`。**直发目标以界面选定的「主导 Agent」为准，主导不受支持时直接报错提示，不再默认回落到 `Codex`**）
  - `direct_chat`（复制任务包直贴本机 Agent 聊天框，直读工作区）
- **Orca 启动模型与思考强度（逐 Agent）**：Orca 通道给每个已勾选且受支持的 Agent 各一行「启动模型 + 思考强度」，各自记住、切换主导不丢；直发时取主导 Agent 的设置拼成 `--model` / `--effort`（`--effort` 依赖 `--model`，未选模型时不传）。模型目录来自 `workbench/orca_models.json`，按 mtime 热加载，改完点「刷新模型目录」即时生效。
- **强度归属按 Agent 区分**：`effort_mode=model` 表示强度已含在模型名里（Antigravity 的 `gemini-4-argon-medium`、DeepSeek），页面只给模型下拉、不再多一个强度框，也不传 `--effort`；`effort_mode=separate` 才会单独选强度（Codex 的 `supported_reasoning_levels`）。未配置时自动判断：模型都带 efforts 就分开选，否则随模型。
- **模型自动发现**：`discover.type=command` 调 Agent 命令（Antigravity 走 `agy models`，默认缓存 6 小时）；`discover.type=file_json` 读本地模型缓存（Codex 读 `~/.codex/models_cache.json`，取 `slug` / `display_name` / `supported_reasoning_levels`）。都支持「自定义模型 ID」直接填新模型，不需要改代码或重启。目录见 `GET /api/orca/models?refresh=1`。

---

## 4. 核心 HTTP API 速查

### GET 接口
| 路径 | 说明 |
| :--- | :--- |
| `/api/orca/status` | 强制刷新并探测 Orca CLI、桌面运行时及本机已安装 Agent 状态 |
| `/api/orca/models?refresh=0\|1` | 返回各 Orca Agent 的启动模型与思考强度目录（`refresh=1` 强制重新自动发现） |
| `/api/wechat/recent-logs` | 获取最近 5 份非隔离区微信增量日志路径 |
| `/api/wechat/collect/status?limit=N` | 只读查询微信采集运行态及最近结束的轮次，默认 10 条、最多 20 条，见 [接口契约](docs/wechat-collect-status.md) |
| `/api/attachments/bindings?status=pending,unmatched|all` | 读取文件→事务卡绑定台账（含状态计数、最近 run 记录与卡片名映射），供后续拖拽面板使用 |
| `/api/dispatch/history?project_id=...` | 查询全局或指定卡片的派单历史 |

### POST 接口
| 路径 | 说明 |
| :--- | :--- |
| `/api/projects/upsert` | 新建 / 更新 / 归档 / 删除卡片（支持 `workspace_dir`、`local_file_path`、`quick_progress` 等），同步 Drive 与绑定源 |
| `/api/categories/upsert` | 新增或重命名所属分类 |
| `/api/source/update` | 修改左栏日程或 Google Task（标题、时间、地点、四段备注），同步回写绑定卡片 |
| `/api/tasks/complete` | 勾选完成 Google Task 并联动更新绑定卡片 |
| `/api/wechat/collect`、`/api/collect/wechat` | 加锁执行微信增量采集及适用的自动后续流程 |
| `/api/wechat/analyze-proposals` | 用 LLM 分析指定微信增量 `.md`，输出新建或追加（`mode: "append"`）候选卡 |
| `/api/llm/parse-text-proposals` | 粘贴任意通知/聊天文本由 LLM 拆出候选卡 |
| `/api/wechat/adopt-proposals` | 采纳候选卡，批量创建日历/Task 或追加至已有卡片 |
| `/api/llm/generate-prompt` | 结合卡片上下文、选中附件、`workspace_dir` 与初筛 Skills 生成派单 Prompt |
| `/api/llm/chat` | 工作台全局 AI 助手问答 |
| `/api/handoff/save` | 将外部 Agent 结果落盘至 `04_handoff/` 与 Drive，并可选写入进展 |
| `/api/attachments/link-local` | 按原路径零拷贝绑定本机文件到卡片与工作台附件索引 |
| `/api/attachments/bindings/apply` | 人工绑定：按 `sha256` 或 `local_path` 把台账文件挂到指定卡片，状态置 `manual` |
| `/api/attachments/bindings/rollback` | 手动回退：默认撤销最近一次采集的**自动**绑定（`{preview: true}` 只预览不写盘；可传 `run_id` 指定批次），人工绑定与其他批次仍引用的路径保留 |
| `/api/system/pick-folder` / `pick-files` / `open-path` | 仅限 Loopback：弹出原生系统选择框或在资源管理器打开目录 |
| `/api/brief/refresh` | 立即重生成当日双轨简报 |

---

## 5. 本机运行环境与坑点提示

- **Python 解释器**：内部启动脚本 `workbench/start_workbench.ps1` 最低探测 Python 3.9，支持从 PATH 和 `runtime/python/` 查找解释器。开源通用入口 `python workbench/server.py` 和发行包入口 `launcher.py` 均要求 **Python 3.10+**，与 [贡献指南](CONTRIBUTING.md) 一致。启动脚本使用选中的解释器启动子进程。
  *(注意：该虚拟环境不含 `tkinter`，因此 `system_picker.py` 使用 PowerShell `-NoProfile -STA` 调用 `System.Windows.Forms`)*
  开发与自测统一写 `python3.12`（`C:\Users\gzk16\.local\bin\python3.12.exe`，由 uv 管理）；本机 PATH 上默认的 `python` 是 3.9.13。冒烟测试的完整开关组合见第 6 节。
- **测试实例的生成提示词开关**：`WORKBENCH_TEST_ALLOW_LLM=1`。隔离测试实例默认拒掉写外部状态与调外部模型的动作，`POST /api/llm/generate-prompt` 也在其中（回 403"该操作在隔离测试实例中不可用"）；本地调试要生成派单提示词时用这个开关单独放行它——它只放行提示词生成，不写 Drive、不发外部消息。
- **Node 运行时**：从 PATH 或 runtime/ 解析。
- **Orca 与本机 CLI Agent 底座**：
  - `ORCA_SUPPORTED_AGENTS` 当前支持 `Codex`（`codex`）、`Antigravity`（`antigravity` / `agy v1.5.18`）与 `DeepSeek`（`dsh`）。
  - DeepSeek Harness 在 Orca 中仅支持终端模式（启动 `dsh-tui .`）：全局使用 `@deepseek-harness-tui/dsh-tui@0.20.2` 配合 `@deepseek-ai/dsh@0.2.1-rc.2`，`dsh-tui` profile 默认路由为 Bohrium（`deepseek-v4.1-flash-1017`）。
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
$env:WORKBENCH_PROFILE = "private"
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
$env:WORKBENCH_PROFILE       = "private"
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
$env:WORKBENCH_PROFILE = "private"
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
3c. ORCA_MODELS_OK agents=3 efforts=6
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
| 用 `python3.12`（本机 `C:\Users\gzk16\.local\bin\python3.12.exe`） | 见下面"为什么用这个解释器" |
| 终端 1 带 `WORKBENCH_TEST_ALLOW_LLM=1` | 第 6a 项挂：`POST /api/llm/generate-prompt` 返回 `HTTP Error 403: Forbidden`（隔离测试实例默认拒这个接口，报"该操作在隔离测试实例中不可用"） |
| 终端 2 也带 `WORKBENCH_MODE=test` | 第 7 项挂：测试脚本自己也要按这个变量解析数据目录，不设的话它按生产路径去找台账，页面侧读的是测试目录，两边对不上，报 `AssertionError`、`items` 为空 |
| 两个终端的端口一致 | 第一项就挂：读不到 `/api/health`，或读到的是别的实例（`port` 对不上） |

**为什么用这个解释器**：本项目自己的对账一行命令也一直写 `python3.12`，本机默认的 `python` 是 3.9.13（`C:\Users\gzk16\AppData\Local\Programs\Python\Python39\python.exe`）。在 3.12 下、上面四个条件齐备时，冒烟测试实测全绿（末行 `SMOKE_TEST_ALL_PASSED`）。

> 未定论的一点，如实记下，别当成结论：任务书里说"默认解释器 3.9 会中途失败、换 3.12 才通过"。**本机实测复现不出来**——3.9 在四个条件齐备时同样全绿（服务与测试脚本都用 3.9 也全绿），两个解释器解析 `TEST_MODE` / `WECHAT_DIR` 的结果逐字相同。实测复现出来的"中途失败"只有一个原因：**终端 2 少设了 `WORKBENCH_MODE=test`**，会在第 7 项挂（换哪个解释器都一样）。所以这条按"跟着仓库里其它命令统一用 `python3.12`"执行，但**不要把失败归因于解释器版本**，先查那四个条件。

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
