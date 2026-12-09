# PRODUCT_SPEC：单一 Public 内核与本地离线闭环

- **状态**：已拍板（Phase 1 规格落盘）。v2.0 的变化（本地 SQLite 存储、移除 Google 同步、内置日历、单一收件箱、一次性导入）以 ADR 0020–0029 与第 4 节为准；本文其余部分与之冲突处，以 ADR 为准。
- **适用对象**：Phase 2 后端与前端实现会话
- **基线**：`main`（本文落盘时的提交）
- **Supersedes**：`Profile` 的 `private` / `portable` 双档定义；本规格生效后，`Profile` 仅保留单一 `public` 语义。
- **术语来源**：根目录 `GLOSSARY.md`。本文新增或收敛的用法在该文件更新前以本文为准。

---

## 1. 决策摘要

工作台收敛为**一个源码内核、一套 HTTP/WS API、一个 `Data Dir`**。个人化能力不再靠构建档位分支，而靠 `Data Dir` 内的配置文件启用。默认安装必须是一个不包含任何个人信息、默认离线、可立即使用的本地看板与日程工具。

已拍板的五条主线：

1. **单一 Public 内核**：合并现有 `private` 与 `portable` 为 `public`；微信采集、个人日程、本机工具链全部由配置文件开启，默认空值，仓库只提供 `.example.json` 模板。
5. **单人、本地优先、无云端协作**：保留行动卡看板、`Action Graph`、每日简报、`Built-in Assistant` 的 `In-Process Tool` 调用、Orca 派单、卡内无界面会话与微信采集运行态；不做 Gmail、云端多端/多人协作。

---

## 2. 术语与产品边界

| 术语 | 本规格中的含义 |
| --- | --- |
| `Action Card` | 一张带 `[背景]/[目标]/[进展]/[卡点]` 四段摘要、状态、分类、可选 `Action Graph` 的事务卡。 |
| `Action Graph` | 附着在 `Action Card` 上的步骤有向图，步骤状态回写到卡片摘要。 |
| `Calendar Entry` | 内置日历里的日程：有起止时间或全天的活动，或带可选截止日的待办；分类即日历（ADR 0021）。 |
| `Inbox` | 唯一的待确认队列；候选在这里一步确认为日程、行动卡或追加到已有卡（ADR 0024）。 |
| `Store` | 唯一的数据模块，底层是 `Data Dir` 里的 SQLite 数据库（ADR 0020）。 |
| `One-time Google Import` | 首次启动 v2 时，用升级前保存的授权只读复制 Google 日历与任务；不写 Google，下个版本删除。 |
| `Schedule Source` / `Board Promotion` / `Unlink Source` | 已废弃：v1 的 Google 合并与上版概念，随 Google 同步一并删除（ADR 0021、0024）。 |
| `Data Dir` | 源码检出之外的安装隔离目录，保存运行状态、日志、凭据、配置与用户数据。 |
| `Trusted Local` | 仅回环地址、预期 Host、同源校验，REST 写操作另需每进程 CSRF 令牌。 |
| `Dispatch` | 把卡片的限定上下文与提示词交给已配置助手或外部运行时，并记录结果。 |
| `Agent Catalog` | 执行助手的唯一权威注册表，含规范标识、别名与运行时能力。 |
| `Dispatch Adapter` | 可插拔执行后端，负责投递 `Dispatch` 并回报状态。 |
| `Dispatch Session` | 与一个执行助手在一个工作区内的持久会话，覆盖首次 `Dispatch` 及后续轮次。 |
| `Workspace Artifact` | 由助手报告的派单交付文件。 |
| `Built-in Assistant` | 工作台自带的 AI 对话面，通过 `In-Process Tool` 读取本地卡片、日程、简报与采集消息。 |
| `In-Process Tool` | `Built-in Assistant` 在工作台进程内调用的命名能力，路径与权限规则与 UI 一致。 |
| `Context Fallback` | 模型拒绝工具调用时的降级回答模式，只使用最新简报与采集消息的有界快照。 |
| `User Memory` | 用户拥有的持久笔记，由助手在明确请求时扩展，用户可直接编辑。 |
| `WeChat Collector` | 把选定微信会话拉入本地档案、并登记文件原件的进程内例程。 |
| `WeChat Collection Run` | 一次被准入的完整微信采集执行，含其触发的分析、自动落地与简报生成，拥有独立生命周期。 |

### 2.1 产品不变量

1. **单一代码路径**：不存在按 `private` / `portable` 改变业务能力的运行时分支。档位环境变量只允许作为一次性迁移输入，不得继续决定路径、端口、路由、默认值或功能可见性。
2. **默认空、默认离线**：空 `Data Dir` 启动后，不读任何个人文件、不探测微信、不连接 Google、不发外部请求；用户可立即建卡、建本地日程、看板与生成简报。
3. **源码即公开**：仓库、发行包、测试夹具、示例配置中不得出现个人绝对路径、邮箱、`wxid`、真实姓名、真实日历/任务/Drive ID、个人会话名或私有 SOP 文件名。
4. **副作用显式**：任何离开本机的写入（模型 API、外部助手）必须有明确开关与用户动作；后台任务不得在开关关闭后重试。
5. **数据可迁移**：旧的 `private` / `portable` 数据目录、`wechat_config.json`、`00_profile/` 可在一次迁移中无损进入 `Data Dir`，但迁移不得把旧数据自动上传。

---

## 3. 单一 Public 配置模型

### 3.1 目录与文件

所有用户配置位于 `<Data Dir>/config/`，默认 `Data Dir` 为 `%USERPROFILE%\.personal-workbench`（便携安装为安装目录下 `data/`）。源码检出只保留模板。

| 文件 | 作用 | 默认值 |
| --- | --- | --- |
| `workbench.json` | 所有者称呼、端口偏好、时区、简报模式与时间、界面语言 | 全部空/中性值；`owner_name` 为空时 UI 显示“用户” |
| `wechat.json` | `WeChat Collector` 开关、CLI 路径、会话白名单、排除规则、附件策略 | `enabled: false`；`cli_path: ""`；`sessions: []`；排除规则为空 |
| `tools.json` | 本机工具链（终端 shell、Agent CLI 路径、技能根、工作区根） | 全部为空；运行时按 `Agent Catalog` 探测 |
| `memory.md` | `User Memory` 正文 | 空文件 |

规则：

- 每个文件在仓库中对应 `*.example.json`，只含空字符串、空数组、`false` 与中性示例键，不含真实 ID、个人路径或可识别信息。
- 配置加载必须做 schema 校验；缺失文件等价于空配置，不报错、不阻断启动。
- 配置中的路径支持 `~` 与环境变量展开；相对路径一律相对 `Data Dir` 解析，禁止相对源码目录解析。
- 密钥只进系统凭据库（Windows DPAPI）或 `Data Dir` 内受控凭据文件；不得写进 JSON 明文、日志、示例或前端响应。
- 环境变量只允许覆盖安装级事实：`WORKBENCH_PORT`、`WORKBENCH_DATA_DIR`、`WORKBENCH_MODE`。`WORKBENCH_PROFILE`、`WORKBENCH_PRIVATE`、`WORKBENCH_COMMERCIAL` 只作为迁移期读取，读取后不再参与运行分支。

### 3.2 功能由配置启用

- **微信采集**：仅当 `wechat.enabled=true` 且 `cli_path` 可执行时才出现在 UI、定时任务与 API 中；否则所有入口显示“未启用”，不探测、不启动子进程。
- **个人日程**：内置日历永远可用，不依赖 Google。
- **本机工具链**：终端、Agent CLI、技能目录从 `tools.json` + `Agent Catalog` 解析；未配置时给出可操作的空状态，不猜测开发者机器路径。
- **模型**：`Built-in Assistant` 与简报生成使用配置的模型；未配置时走 `Context Fallback` 或确定性本地模板，不静默使用环境中的私人密钥。

### 3.3 迁移映射

| 旧状态 | 新状态 |
| --- | --- |
| `WORKBENCH_PROFILE=private` + 源码目录内数据 | 一次性迁移到 `Data Dir`；`private` 档行为由配置复现，不再保留档位 |
| `WORKBENCH_PROFILE=portable` / `commercial` | 直接视为 `public`；数据目录与端口契约保持 |
| `scripts/wechat_config.json` | 导入 `wechat.json`；会话名与 `wxid` 只留本机 |
| 根目录 `00_profile/` | 迁入 `<Data Dir>/00_profile/`，源码树删除；不进入任何发行包 |
| 旧 `*.env` 中的模型密钥 | 导入系统凭据库；从 `.env` 与日志清除 |

迁移必须幂等、可 dry-run、有逐项报告。迁移完成后，启动日志只打印 `Data Dir`、端口与配置摘要，不打印个人值。

---

## 4. 本地存储、内置日历与一次性导入

v2.0 把卡片、步骤图、分类、日程、候选卡和卡片动态存进 `Data Dir` 里的单个 SQLite 数据库 `workbench.db`（ADR 0020）；简报、归档、附件登记和配置仍是文件。没有 Google 同步：日程、待办由内置日历拥有，分类就是日历，重复规则只支持每天、每周指定星期、每月指定日（ADR 0021）。待确认的东西只有一个收件箱（ADR 0024）。

**首次启动 v2** 依次执行：

1. 旧 `01_state/` 里的 JSON 文件整体校验后在单个事务里迁入数据库，原文件移入 `backups/legacy-<时间戳>/`；任何一份损坏则拒绝启动，原文件不动。
2. 同一步里，先把旧 Google 绑定（日程的远端标识、卡片 `linked_source` 的来源标识）记入数据库，再清除 Google 同步遗留字段（卡片的 `drive_conflicts`、`attachment_bindings`、`deleted_projects` 墓碑；`linked_source` 下的待推送、冲突、同步时间等；日程的 `remote_primary`、`pending_push`、`remote_conflict`、`google_write`、`google_retryable`）。`linked_source` 的来源标识与本地关联保留。
3. 启动完成后，如果升级前保存过 Google 授权，在后台只读导入一次日历和任务（每个 Google 日历或任务列表一个分类），已有旧绑定的条目不重复导入。没有授权则跳过并记录；导入失败不阻止启动。自动导入只发生一次，之后只能在设置的「旧数据迁移」里手动重新导入并查看最近一次报告。

导入器发起的日历和任务请求均为 GET，不向 Google 写入任何内容；它是 v2 里仅存的 Google 代码，下个版本删除。详见 [ADR-0021](adr/0021-remove-google-integration-and-build-in-calendar.md)。

派单在 v2.0 保留 Orca 派单与卡内无界面会话；ADR 0022 的内置执行器（Built-in Runner）属于 v2.1，不在 v2.0 内。

## 5. 核心工作流

### 5.1 行动卡看板

- 卡片包含：ID、分类、名称、状态、背景、目标、进展、卡点、`Action Graph`、`Schedule Source` 关联、附件、负责人、来源。
- 状态至少覆盖：待办、进行中、待核验、待决策、阻塞、完成、归档。
- 看板支持按分类、状态、时间筛选；卡片详情可编辑四段摘要与步骤图。
- 任何分类都可以删除（ADR 0030）：默认其下行动卡和日程转入“未分类”，一条不丢；确认框写明张数和条数，并提供第二项“同时删除其下日程”（永久删除、不是默认项、每次重新选择），行动卡无论如何只转入“未分类”。没有“至少保留一个分类”的限制。被删除的分类名不会被 Google 重新导入再次建出。
- 所有写操作经 `Trusted Local` + CSRF；并发写使用状态锁与原子替换，失败回滚内存与磁盘。

### 5.2 Action Graph

- 步骤节点含标题、状态、负责人、依赖边、可选日程绑定。
- 步骤完成/阻塞必须回写卡片摘要与下一步。
- `Dispatch` 可选择部分步骤形成 `Dispatch scope`，并将选定的步骤与内部关系交给助手。
- 图数据损坏时回退到 `next_actions` / `blockers` 的旧字段投影，不丢卡。

### 5.3 每日简报

- 模式：每日定时、微信采集后、关闭、手动刷新。
- 固定五节，标题逐字稳定；无内容写“暂无”，不编造。
- 数据源：`Action Card`、`Schedule Source`（本地）、微信摘要、最近一轮自动落地回执。
- 模型不可用或拒绝工具调用时，用确定性模板生成 `local_fallback`，并记录生成模式与错误。
- 简报文件写 `Data Dir`，同日手动刷新覆盖当日文件，不删除历史。

### 5.4 Built-in Assistant

- 单人本地对话，不建设云端会话同步。
- 通过 `In-Process Tool` 读写卡片、日程、简报、采集消息、`User Memory`；工具执行与 UI 使用同一路径/权限规则。
- 工具调用失败或模型不支持时进入 `Context Fallback`，明确告知用户当前为降级回答。
- `User Memory` 只能由用户直接编辑或在用户明确要求时追加；不得把聊天记录当训练数据。
- 不引入 MCP 作为内置助手的必需依赖；MCP 仅作为外部客户端接入面保留。

### 5.5 Dispatch v2

- `Agent Catalog` 是助手身份、别名、能力的唯一来源；UI 与后端不得各维护一份。v2 只保留 Antigravity（agy）、DeepSeek Harness（dsh）、Codex、Claude Code 四个执行助手，设置、安装向导、派单、账号与步骤指派只出现这四个；旧卡片、步骤与会话里其他助手名保留原文显示，不报错。
- `MCP Binding`：用户在设置的「本机工具与技能」里给指定助手装载工作台 MCP，使该助手被派单时能直接读卡片、取派单上下文并回写进展。装载只写入 `personal-workbench` 一条服务器，写入前备份，卸载不留残留；配置文件位置与格式随助手而定（四个助手里 Codex 用 TOML，Claude 用 JSON，Antigravity 与 DeepSeek 没有稳定的配置文件约定），检测不到配置目录的助手显示为不可用而不是猜测路径。同一处可按本机真实路径生成一段提示词，一键复制后粘给任意支持 MCP 的助手（含本工作台之外的 CLI 与 IDE），让它自己把同一条服务器接上。
- `Dispatch Adapter` 至少覆盖：本机 CLI、直接聊天、深链/剪贴板信封；适配器能力必须可探测并显示“可用/不可用/无法确认/未接入”。
- `Dispatch Session` 持久化会话、工作区、轮次与状态；支持后续追问，不因页面刷新丢失。
- 会话：可从卡片发起无界面执行，通过卡内会话查看结果、追问、交接或结束。工作区路径受保护目录校验。

### 5.6 微信采集

- `WeChat Collector` 默认关闭。手动、定时和独立 CLI 采集共用启用开关和工具路径配置。
- 每次获准执行都创建独立的 `WeChat Collection Run`。新归档、附件索引、候选和回执共享带秒级时间与轮次 ID 的前缀。历史分钟级归档仍可读取。
- 阶段至少覆盖：准备、会话发现、历史拉取、归档、附件、隔离会话、绑定、水位线、分析、自动落地、简报。
- `GET /api/wechat/collect/status?limit=N` 返回活跃轮次与最近 N 次结束轮次，N 的上限为 20。活跃轮次的 `finished_at` 为 `null`。终态包含结束时间，`artifact_paths` 仅列出本轮允许公开的归档目录相对路径。
- 手动采集及其别名在开关关闭时返回 `403 wechat_collect_disabled`，工具配置无效时返回 `400 wechat_cli_unavailable`，进程锁或文件锁被占用时返回 `409 wechat_collect_busy`。拒绝请求不会创建轮次或推进水位线。
- 界面走异步入口：`POST /api/wechat/collect/start` 与 `POST /api/wechat/analyze/start` 立即返回 `202` 与任务 ID，进度和结果从 `GET /api/wechat/jobs/<id>` 读取；任务 ID 同时是采集轮次 ID，只有采集任务写运行态 journal，分析任务不写。准入失败在上述异步入口同样返回 `202`，错误码落在任务回执里。任务回执保留 3600 秒、最多 20 条。
- 归档文件按采集窗口名以分钟精度命名（`YYYY-MM-DD_HHMM_wechat_raw.md/json`），同一分钟内的第二次采集追加 `-2`、`-3`；附件索引、候选与自动落地回执共享同一名前缀。仅归档会话写入归档根目录下自己的子目录，不进入主归档。
- 整轮执行期限为 30 分钟，涵盖自动分析、落地与简报。超时会终止活跃 CLI 进程树，将轮次持久化为 `interrupted` 并释放锁。手动请求返回 `504 wechat_collect_timeout`。
- 轮次和阶段记录稳定的 `error_code` 与脱敏后的 `error_detail`。GET 对崩溃进程只读投影为 `interrupted`，由下一个锁持有者补记终态。
- 受保护会话子树使用归档根目录下的有效相对路径。受保护路径及重解析点禁止作为隔离归档写入目标；唯一的例外是默认的仅归档子树 `_archive_only` 本身，它既是受保护子树，也是采集器写入仅归档会话的位置。状态查询和回执读取遵循同样的路径边界。
- 最近一轮的水位线推进可在归档锁内撤销（`POST /api/wechat/collect/undo-watermark`），需要同时匹配轮次 ID 与当前水位线端点，已落盘的归档和被应用的结果不受影响。
- 附件策略是「只登记不搬运」：采集只记录微信自己下载目录里的文件名与绝对路径，不复制、不迁移、不上传，也不抽正文；因此没有体积与后缀上限。登记项由卡片「参考原件」手动勾选后零拷贝挂到卡片，采集不做 LLM 自动绑定。文件被清理后该引用失效，这是不搬运的既定代价。
- 自动落地在逐项失败或缺失结果时记录 `partial`。账本写入失败时保留已写回执并继续生成简报，重试以卡片的 `applied_keys` 去重。
- 分片分析的时间预算按分片数给（`analysis_budget_seconds`），不是所有归档共用一个固定上限；上限为 1 小时的硬顶。预算用完或模型连续三次分片超时时，已拿到的分片照常返回：结果标为 `partial`，`unprocessed_chunks` 记下没分析的分片数，`incomplete_reason` 区分 `budget` 与 `model_unavailable`。分析结果只要 `ok` 就落盘；再次请求分析时，只有完整成功（`status=success`）的那一份才当缓存复用，部分成功的那份会被重算。
- 分片请求显式要求模型不要先推理（OpenAI 兼容接口的 `reasoning_effort: "none"`）。照格式抄候选不需要推理：实测同一片内容开着推理要 51~288 秒、隐藏推理 token 1156~4804，关掉之后 0.6~12 秒，候选条数与字段质量不降。这份归档从 1524 秒、20/22 分片降到 150 秒、22/22 分片。接口不认这个字段时去掉它重试一次，不因为一个可选开关让整轮失败；简报、助手这类真需要思考的调用不受影响。
- 分析结果同时记录输入覆盖：`archive_chars`（归档自己多少字）、`input_chars`（交给分析的字数）、`analyzed_chars`（本轮真正读的字数）与 `truncated`。单轮输入上限为 100000 字，只作极端大包的兜底（分片本身已限长），界面按 `archive_chars` 说「归档共多少字」、按 `analyzed_chars` 说「读了其中多少」，不能把截断过的一轮说成整份归档。
- 被配置成「仅归档」或「不采集」的会话，其正文在分析前整段剔除，规则取自 `wechat_rules.effective_rules`（三态规则与旧设置组都翻译到这一份）。同一层保护同样用在简报摘录上：两处都从归档原文取字，只挡一处等于没挡。结果里的 `excluded_sessions` 记被剔除的会话名（界面只显示个数）、`unresolved_off_model_rules` 记归档这层判断不了的规则条数——正文里只有会话名、没有用户名，按 ID 或关键词写的规则在这里判断不了，如实上报而不是假装挡住了。
- 分片结果里的 `chunks.failed` 数的是「没产出结果的分片数」（等于 `total - succeeded`），`unprocessed_chunks` 只数连试都没试的分片；`chunk_failures` 里可能有一行代表一段区间。
- 归档明细 `GET /api/wechat/archive?md_path=<路径>`（也接受 `filename`）回答「这份归档是什么、分析了什么、落地了什么」：实际窗口与跨度、消息数、会话分布、这轮分析的分片结果与候选、自动落地逐条的新建 / 更新 / 跳过 / 失败。路径必须是归档根目录下的 `*_wechat_raw.md`。
- `GET /api/wechat/recent-logs` 的每一项也带窗口、消息数、会话数与落地计数，界面据此把列表里的一行对上具体归档。

详见[微信采集运行态接口](wechat-collect-status.md)。

---

## 6. API 与测试接缝

### 6.1 最高层接缝

Phase 2 的实现与回归以 **HTTP/WS API + `Data Dir` 存储**为最高接缝，不直接测内部函数作为主契约。

必须稳定存在的 API 族：

- 看板：`/api/overview`、`/api/projects/upsert`、`/api/categories/upsert`；
- 日程：`/api/schedules/create`、`/api/local-schedules/upsert`、`/api/tasks/complete`；
- 简报与助手：`/api/brief/refresh`、`/api/llm/chat`、`/api/llm/chat/history`、`/api/memory`；
- 微信：`/api/wechat/collect`、`/api/wechat/collect/start`、`/api/wechat/collect/status`、`/api/wechat/collect/undo-watermark`、`/api/wechat/recent-logs`、`/api/wechat/archive`、`/api/wechat/sessions`、`/api/wechat/jobs/<id>`、`/api/wechat/analyze-proposals`、`/api/wechat/analyze/start`、`/api/wechat/adopt-proposals`；
- 安装/生态：`/api/setup`、`/api/settings`、`/api/setup/schedule`、`/api/settings/google-import`；
- 派单：`/api/dispatch/*`、`/api/sessions/*`、`/ws/events`；
- 健康：`/api/health`。

约定：

- 每个响应必须有稳定 `ok`/错误结构；错误信息可读、可行动，不泄露个人路径与凭据。
- 所有写路由必须校验 `Trusted Local`、Host、同源与 CSRF。
- 测试实例使用独立 `Data Dir`（系统临时目录下的 `personal-workbench-tests/<install-id>/<port>`）与独立端口，不触碰生产数据。
- 配置开关关闭时，相关路由返回“未启用”而非 500；读取类接口返回空集合。

### 6.2 必保留的测试入口

| 测试 | 职责 |
| --- | --- |
| `workbench/tests/default_profile_test.py` | 空 `Data Dir` 启动即 `public`；无个人信息；setup 向导可用；默认离线。 |
| `workbench/tests/private_profile_test.py` | 旧 `private` 数据/配置一次性迁移到 `public` 的兼容测试；断言不再存在档位分支。 |
| `workbench/tests/daily_brief_test.py` | 五节稳定、模式/定时/并发、本地日程读取。 |
| `workbench/tests/wechat_collect_status_test.py` | `WeChat Collection Run` 阶段、进度、终态、单实例锁、状态 API。 |
| `workbench/tests/headless_session_test.py` | 无界面会话创建、原生续聊、退出与重启恢复。 |
| `workbench/tests/security_hardening_test.py` | `Trusted Local`、CSRF、Host/Origin、路径穿越、权限边界。 |
| `workbench/tests/release_acceptance_test.py` | 公开发行包验收：无个人串、模板可启动、本地闭环、端口/数据目录契约。 |

### 6.3 新增/改造测试的最小要求

- `public_config_test.py`：空模板可启动；所有个人字段为空；配置校验给出可读错误。

---

## 7. 安全与隐私

1. **Trusted Local**：仅监听 `127.0.0.1`；校验 Host 与 Origin；REST 写操作要求每进程 CSRF；WebSocket 同样校验 Origin。
2. **路径边界**：所有用户提供的路径必须 resolve 后位于允许根内；拒绝符号链接/重解析点；受保护微信子树与 `Data Dir` 之外的个人目录不可读。
3. **源码隐私**：
   - `workbench/`、`scripts/`、`config/`、测试与发行包中不得出现个人绝对路径、真实姓名、邮箱、`wxid`、真实日历/任务/Drive ID、个人会话名、私有 SOP 文件名。
   - 现有个人会话名（不在此记录具体名称）必须改为配置项（如 `wechat.protected_subtrees`），默认空。
   - `00_profile/`、`config/google_config.json`、`scripts/wechat_config.json` 只存在于 `Data Dir`，不进入源码树与发行包。
4. **凭据**：OAuth 令牌、模型密钥、微信 CLI 凭据不写日志、不回传前端、不进示例；泄露过的令牌必须吊销重发。
5. **发行包**：`package_release.py` 的 allowlist 必须包含公开模板，排除一切个人文件；打包时对路径与文件名做拒绝式校验。
6. **历史清洗不在本规格**：不做 `git filter-repo`；只保证当前与后续提交干净，并对已泄露凭据做吊销。

---

## 8. 验收标准

### A. 单一 Public 内核

- 代码中不存在按 `private` / `portable` 改变业务能力的运行时分支；`WORKBENCH_PROFILE` 仅在迁移读取处出现。
- 空 `Data Dir` 启动：`/api/health` 返回单一 `public`；无 setup 阻断；可建卡、建本地日程、生成简报。
- `default_profile_test.py` 与迁移后的 `private_profile_test.py` 通过。

### B. 配置驱动与源码洁净

- 仓库无个人路径、邮箱、`wxid`、真实 ID、个人会话名、私有 SOP 文件名（含测试夹具中的真实串）。
- 每个配置文件有对应 `.example.json`，默认值为空/关闭；示例可启动。
- 发行包包含模板，不包含 `00_profile/`、真实 `google_config.json`、`wechat_config.json`、`.env`、令牌与个人数据。

### C. 本地日程与导入

- 日历条目可创建、编辑、删除和完成。简报读取本地日程与待办。
- 首次启动迁移旧 JSON 后自动执行一次后台 Google 只读导入；之后只有设置的「旧数据迁移」保留一次性导入的 Google 入口（重试并更新报告），全局导航没有任何 Google 入口。
- 重复启动不会再次迁移、清理或自动导入；旧绑定的条目不会被重复导入。

### F. 核心工作流

- `Action Card` + `Action Graph` + 每日简报 + `Built-in Assistant` 工具调用 + `Context Fallback` + `User Memory` 通过端到端测试。
- Orca 派单保留启动结果，卡内无界面会话可创建、追问、退出和清理。
- `WeChat Collection Run` 状态 API 返回阶段、进度、终态与错误；单实例锁生效。

### G. 回归

- 第 6.2 节全部测试通过；新增第 6.3 节测试通过。
- `release_acceptance_test.py` 在源码包与编译包两条通道均通过。

---

## 9. Out of Scope

以下明确不在本规格与 Phase 2 范围内：

1. **Gmail**：不开发读取、发送、归档或任何 Gmail 集成。
2. **云端多端 / 多人协作**：不做账号体系、共享看板、多人实时编辑、云端会话同步。
3. **v0.3 DSH 插件壳**：不实现插件化外壳、插件市场或 DSH 宿主集成。
4. **`git filter-repo` 历史清洗**：不改写既有提交历史；只做当前树与后续提交的隐私清理。
5. 其他：移动端原生 App、公开 SaaS 托管、团队权限模型、持续云端集成。

---

## 10. Phase 2 实施顺序（供新 worktree 会话）

1. **配置内核**：新增统一配置加载与 schema；空模板；移除运行期档位分支；迁移器。
2. **本地日程闭环**：日程 CRUD、卡片关联、简报与一次性导入（v2 起存于 SQLite，见第 4 节）。
3. **隐私清理**：个人串替换为配置；`00_profile/` 与真实配置迁出源码树；打包 allowlist 与测试夹具清理。
4. **回归**：按第 6.2 / 6.3 节补齐并跑通；更新 `README.md`、`GLOSSARY.md` 中已过时的 `Profile` 定义。

每一步都以 HTTP/WS API + `Data Dir` 接缝验证，不以内部函数单测替代端到端验收。
