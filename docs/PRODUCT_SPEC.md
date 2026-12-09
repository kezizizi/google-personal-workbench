# PRODUCT_SPEC：单一 Public 内核与本地离线闭环

- **状态**：已拍板（Phase 1 规格落盘）
- **适用对象**：Phase 2 后端与前端实现会话
- **基线**：`main`（本文落盘时的提交）
- **Supersedes**：`Profile` 的 `private` / `portable` 双档定义；本规格生效后，`Profile` 仅保留单一 `public` 语义。
- **术语来源**：根目录 `GLOSSARY.md`。本文新增或收敛的用法在该文件更新前以本文为准。

---

## 1. 决策摘要

工作台收敛为**一个源码内核、一套 HTTP/WS API、一个 `Data Dir`**。个人化能力不再靠构建档位分支，而靠 `Data Dir` 内的配置文件启用。默认安装必须是一个不包含任何个人信息、默认离线、可立即使用的本地看板与日程工具。

已拍板的五条主线：

1. **单一 Public 内核**：合并现有 `private` 与 `portable` 为 `public`；微信采集、个人日程、本机工具链全部由配置文件开启，默认空值，仓库只提供 `.example.json` 模板。
2. **Google 可完全关闭**：关闭后 `Schedule Source` 只保存在本机 `local_schedules.json`，支持完整本地 CRUD 与每日简报读取，不发起任何 Google 网络请求。
3. **Drive 可独立关闭**：即使 Calendar / Tasks 仍开启，Drive 关闭后所有工作台数据不出用户本机，包括卡片、Markdown、`local_schedules.json`、附件、回填归档与派单日志。
4. **日后开启 Google 不自动强推旧本地数据**：本地日程保持本地，只有用户显式触发同步时才可推送或拉取，且必须先预览、后确认。
5. **单人、本地优先、无云端协作**：保留行动卡看板、`Action Graph`、每日简报、`Built-in Assistant` 的 `In-Process Tool` 调用、ConPTY/WS 终端会话、`Wave` / `Steward` 编排、产物发现与微信采集运行态；不做 Gmail、云端多端/多人协作。

---

## 2. 术语与产品边界

| 术语 | 本规格中的含义 |
| --- | --- |
| `Action Card` | 一张带 `[背景]/[目标]/[进展]/[卡点]` 四段摘要、状态、分类、可选 `Action Graph` 的事务卡。 |
| `Action Graph` | 附着在 `Action Card` 上的步骤有向图，步骤状态回写到卡片摘要。 |
| `Schedule Source` | 14 天时间轴上可被 `Board Promotion` 的日程或待办来源，类型为本地、Google Calendar 或 Google Tasks。 |
| `Board Promotion` | 用户明确确认后，把 `Schedule Source` 关联到 `Action Card`；关联不等于复制，也不改写源。 |
| `Unlink Source` | 取消上版：卡片离开看板，源保留，并记录阻止其被后续合并重新上版。 |
| `Tombstone` | 有时限的删除/取消上版标记，阻止已移除卡片通过远端合并回流。 |
| `Google Sync Runtime` | Calendar、Tasks、Drive 共用的 Google 集成运行时；本规格要求它按服务独立开关，而不是整包开关。 |
| `Data Dir` | 源码检出之外的安装隔离目录，保存运行状态、日志、凭据、配置与用户数据。 |
| `Trusted Local` | 仅回环地址、预期 Host、同源校验，REST 写操作另需每进程 CSRF 令牌。 |
| `Dispatch` | 把卡片的限定上下文与提示词交给已配置助手或外部运行时，并记录结果。 |
| `Agent Catalog` | 执行助手的唯一权威注册表，含规范标识、别名与运行时能力。 |
| `Dispatch Adapter` | 可插拔执行后端，负责投递 `Dispatch` 并回报状态。 |
| `Dispatch Session` | 与一个执行助手在一个工作区内的持久会话，覆盖首次 `Dispatch` 及后续轮次。 |
| `Wave` | 按阶段推进的编排单元，每个阶段经 `Steward` 审核后进入下一阶段。 |
| `Wave Stage` | `Wave` 中的一批任务，其 `Dispatch Session` 可在上一阶段审核后并发执行。 |
| `Steward` | 审核 `Wave Stage` 的工人结果与产物，并给出下一阶段交接的角色。 |
| `Workspace Artifact` | `Dispatch Session` 轮次内，在授权工作区中创建或修改、且不在受保护微信子树内的文件。 |
| `Dispatch Receipt` | 外部助手或适配器返回的结构化完成/进展回执，被对账到 `Action Card` 或 `Action Graph`。 |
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
4. **副作用显式**：任何离开本机的写入（Google、模型 API、外部助手）必须有明确开关与用户动作；后台任务不得在开关关闭后重试。
5. **数据可迁移**：旧的 `private` / `portable` 数据目录、`google_config.json`、`wechat_config.json`、`00_profile/` 可在一次迁移中无损进入 `Data Dir`，但迁移不得把旧数据自动上传。

---

## 3. 单一 Public 配置模型

### 3.1 目录与文件

所有用户配置位于 `<Data Dir>/config/`，默认 `Data Dir` 为 `%USERPROFILE%\.personal-workbench`（便携安装为安装目录下 `data/`）。源码检出只保留模板。

| 文件 | 作用 | 默认值 |
| --- | --- | --- |
| `workbench.json` | 所有者称呼、端口偏好、时区、简报模式与时间、界面语言 | 全部空/中性值；`owner_name` 为空时 UI 显示“用户” |
| `google.json` | Google 主开关与 Calendar / Tasks / Drive 分开关、OAuth 客户端、容器映射 | `enabled: false`；三个分开关均 `false`；所有 ID 为空 |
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
- **个人日程**：本地日程永远可用，不依赖 Google；`Schedule Source` 的 Google 类型仅在对应分开关开启且已授权时出现。
- **本机工具链**：终端、Agent CLI、技能目录从 `tools.json` + `Agent Catalog` 解析；未配置时给出可操作的空状态，不猜测开发者机器路径。
- **模型**：`Built-in Assistant` 与简报生成使用配置的模型；未配置时走 `Context Fallback` 或确定性本地模板，不静默使用环境中的私人密钥。

### 3.3 迁移映射

| 旧状态 | 新状态 |
| --- | --- |
| `WORKBENCH_PROFILE=private` + 源码目录内数据 | 一次性迁移到 `Data Dir`；`private` 档行为由配置复现，不再保留档位 |
| `WORKBENCH_PROFILE=portable` / `commercial` | 直接视为 `public`；数据目录与端口契约保持 |
| `config/google_config.json` | 导入 `google.json`；真实 ID 留在 `Data Dir`，源码模板清空 |
| `scripts/wechat_config.json` | 导入 `wechat.json`；会话名与 `wxid` 只留本机 |
| 根目录 `00_profile/` | 迁入 `<Data Dir>/00_profile/`，源码树删除；不进入任何发行包 |
| 旧 `*.env` 中的模型密钥 | 导入系统凭据库；从 `.env` 与日志清除 |

迁移必须幂等、可 dry-run、有逐项报告。迁移完成后，启动日志只打印 `Data Dir`、端口与配置摘要，不打印个人值。

---

## 4. 生态开关与离线闭环

### 4.1 开关矩阵

| 配置 | Calendar | Tasks | Drive | 允许的出站请求 |
| --- | --- | --- | --- | --- |
| `google.enabled=false` | 关闭 | 关闭 | 关闭 | 无 Google 请求；不刷新 OAuth，不做健康探测 |
| `google.enabled=true`, `calendar=false`, `tasks=false`, `drive=false` | 关闭 | 关闭 | 关闭 | 仅保留凭据，不请求 |
| `google.enabled=true`, `calendar=true`, `tasks=true`, `drive=false` | 开启 | 开启 | 关闭 | 仅 Calendar / Tasks API；Drive 零请求 |
| `google.enabled=true`, `calendar=true`, `tasks=true`, `drive=true` | 开启 | 开启 | 开启 | 三服务按用户动作同步 |

约束：

- **Drive OFF 是独立开关**，不能靠撤销全部 Google 授权实现。关闭 Drive 不得清除 Calendar / Tasks 凭据，不得改变其授权状态。
- **Google OFF 是非破坏性开关**：保留 OAuth 凭据与容器映射，供用户重新开启；不得像现有“断开 Google”一样清空全部凭据。
- 出站请求必须经过统一网关（`Google Sync Runtime` 内部适配层）；关闭状态下网关直接返回“未启用”，不得由各调用点自行判断。
- 关闭后，后台刷新、定时任务、连接健康检查、附件上传、回填归档、派单日志上传全部停止；已在途请求不得重试。
- UI 必须显示真实状态：`Google 未启用`、`Drive 本地保存`、`Calendar 已连接` 等，不能以缓存或旧关联元数据冒充在线。

### 4.2 Google OFF：纯本地日程闭环

关闭 Google 后：

1. `Schedule Source` 只来自 `<Data Dir>/01_state/local_schedules.json`。
2. 本地日程支持完整 CRUD：创建活动/待办、修改时间地点标题、绑定/解绑卡片、完成、删除、按状态过滤。
3. 每日简报从 `local_schedules.json` 读取今日与未来 48 小时日程、逾期/今日/待办，不读取 Google 缓存。
4. `Board Promotion`、`Unlink Source`、`Tombstone` 对本地源同样生效；本地源删除不得连带删除卡片，取消上版不得删除本地源。
5. 时间轴、看板、`Action Graph`、`Built-in Assistant` 的日程类 `In-Process Tool` 均使用本地源。
6. 没有 Google 配置错误提示；空配置是合法默认状态。
7. 关闭状态下不允许出现“Google 写入结果待核对”一类阻断本地操作的提示。

### 4.3 Drive OFF：所有数据不出本机

Drive 关闭后，以下数据只写 `Data Dir`，不读不写 Drive：

- `Action Card` 状态文件 `ACTIVE_PROJECTS.json` 与其 Markdown 导出；
- `local_schedules.json`；
- 附件原件与绑定台账；
- `04_handoff/` 回填归档；
- `05_dispatch_logs/` 派单日志；
- `00_profile/` 画像与 `User Memory`。

必须移除的隐式行为：

- 连接了 Drive 就自动上传 `ACTIVE_PROJECTS.json` / `.md` / `local_schedules.json`；
- 任意卡片保存后无条件调用 Drive 异步同步；
- 启动、刷新、OAuth 回调后自动 `include_drive=True` 拉取；
- 附件开关只控制附件，却仍上传状态文件；
- Drive 关闭后仍在后台保留重试与错误状态。

### 4.4 日后开启 Google 的手动同步

首次开启或重新开启 Google 时：

1. 只建立连接与容器映射，**不上传**任何既有本地数据。
2. 提供显式动作：
   - **推送本地日程**：展示将创建的条数、目标日历/清单、冲突项，用户确认后执行；每条写入带幂等键，失败可重试。
   - **从 Google 拉取**：展示远端条数与时间范围，用户确认后合并；本地较新的修改不被旧远端覆盖。
   - **推送卡片状态**（仅 Drive 开启时）：独立动作，不与日程推送捆绑。
3. 未显式触发前，本地日程保持 `local` 类型，不自动生成 Google 事件/任务。
4. 推送/拉取必须记录 `Dispatch Receipt` 式结果（成功、跳过、冲突、失败原因），可在 UI 回看。
5. 冲突策略：`Tombstone` 优先；同 ID 以更新时间较新者为准；无法判定时保留双方并标记待用户选择，禁止静默覆盖。

---

## 5. 核心工作流

### 5.1 行动卡看板

- 卡片包含：ID、分类、名称、状态、背景、目标、进展、卡点、`Action Graph`、`Schedule Source` 关联、附件、负责人、来源。
- 状态至少覆盖：待办、进行中、待核验、待决策、阻塞、完成、归档。
- 看板支持按分类、状态、时间筛选；卡片详情可编辑四段摘要与步骤图。
- 所有写操作经 `Trusted Local` + CSRF；并发写使用状态锁与原子替换，失败回滚内存与磁盘。

### 5.2 Action Graph

- 步骤节点含标题、状态、负责人、依赖边、可选日程绑定。
- 步骤完成/阻塞必须回写卡片摘要与下一步。
- `Dispatch` 可选择部分步骤形成 `Dispatch scope`；回执只更新被选步骤，不覆盖其他步骤。
- 图数据损坏时回退到 `next_actions` / `blockers` 的旧字段投影，不丢卡。

### 5.3 每日简报

- 模式：每日定时、微信采集后、关闭、手动刷新。
- 固定五节，标题逐字稳定；无内容写“暂无”，不编造。
- 数据源：`Action Card`、`Schedule Source`（本地或 Google，取决于开关）、微信摘要、最近一轮自动落地回执。
- 模型不可用或拒绝工具调用时，用确定性模板生成 `local_fallback`，并记录生成模式与错误。
- 简报文件写 `Data Dir`，同日手动刷新覆盖当日文件，不删除历史。
- Google OFF 时简报只读本地日程，且不产生 Google 警告。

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
- 终端：原生 ConPTY + WebSocket；会话有明确生命周期、尺寸、退出码与清理；禁止把 shell 输出写入受保护微信子树。
- `Wave` / `Wave Stage` / `Steward`：阶段串行、阶段内并发；`Steward` 审核工人结果与 `Workspace Artifact` 后才能推进；失败阶段可重试或终止。
- 产物发现：每轮 `Dispatch Session` 前后对授权工作区做快照 diff，产出 `Workspace Artifact` 列表；受保护子树与重解析点必须排除。
- `Dispatch Receipt`：结构化回执对账到卡片/图，记录成功、跳过、失败与原因；重复回执幂等。

### 5.6 微信采集

- `WeChat Collector` 默认关闭。手动、定时和独立 CLI 采集共用启用开关和工具路径配置。
- 每次获准执行都创建独立的 `WeChat Collection Run`。新归档、附件索引、候选和回执共享带秒级时间与轮次 ID 的前缀。历史分钟级归档仍可读取。
- 阶段至少覆盖：准备、会话发现、历史拉取、归档、附件、隔离会话、上传（仅 Drive 开启）、绑定、水位线、分析、自动落地、简报。
- `GET /api/wechat/collect/status?limit=N` 返回活跃轮次与最近 N 次结束轮次，N 的上限为 20。活跃轮次的 `finished_at` 为 `null`。终态包含结束时间，`artifact_paths` 仅列出本轮允许公开的归档目录相对路径。
- 手动采集及其别名在开关关闭时返回 `403 wechat_collect_disabled`，工具配置无效时返回 `400 wechat_cli_unavailable`，进程锁或文件锁被占用时返回 `409 wechat_collect_busy`。拒绝请求不会创建轮次或推进水位线。
- 界面走异步入口：`POST /api/wechat/collect/start` 与 `POST /api/wechat/analyze/start` 立即返回 `202` 与任务 ID，进度和结果从 `GET /api/wechat/jobs/<id>` 读取；任务 ID 同时是采集轮次 ID，只有采集任务写运行态 journal，分析任务不写。准入失败在上述异步入口同样返回 `202`，错误码落在任务回执里。任务回执保留 3600 秒、最多 20 条。
- 普通消息归档上传到 `<Drive 根目录>/02_inbox/wechat`：这是工作台的固定目录规范，由工作台按需创建，不由用户选择文件夹；目录必须属于本人「我的云端硬盘」。上传结果不确定时可按同一 Drive 文件 ID 重试（`POST /api/wechat/drive/retry`）。本地归档与水位线的成功不依赖上传成功。
- 连接并启用 Drive 后，工作台自动在根目录下建立整套 `Personal_Workbench` 目录树（`00_profile` ～ `06_attachments`），并在启动时与运行中补齐缺失目录；用户不需要、也不应该在界面里指定目录。配置里记下的根目录若已失效，按名称重新解析，不静默失败。所有用户得到同样的目录结构。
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
- 日程：`/api/schedules/create`、`/api/local-schedules/upsert`、`/api/tasks/complete`、`/api/source/update`、`/api/source/delete`；
- 简报与助手：`/api/brief/refresh`、`/api/llm/chat`、`/api/llm/chat/history`、`/api/memory`；
- 微信：`/api/wechat/collect`、`/api/wechat/collect/start`、`/api/wechat/collect/status`、`/api/wechat/collect/undo-watermark`、`/api/wechat/recent-logs`、`/api/wechat/archive`、`/api/wechat/sessions`、`/api/wechat/jobs/<id>`、`/api/wechat/analyze-proposals`、`/api/wechat/analyze/start`、`/api/wechat/adopt-proposals`、`/api/wechat/drive/folder`、`/api/wechat/drive/retry`；
- 安装/生态：`/api/setup`、`/api/settings`、`/api/setup/google`、`/api/setup/schedule`、`/api/setup/google-preferences`；
- 派单：`/api/dispatch/*`、`/api/sessions/*`、`/api/waves/*`、`/ws/*`；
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
| `workbench/tests/google_sync_review_test.py` | 三服务开关、Drive 独立关闭、无自动上传、手动同步预览与幂等。 |
| `workbench/tests/daily_brief_test.py` | 五节稳定、模式/定时/并发、Google OFF 与本地日程读取。 |
| `workbench/tests/wechat_collect_status_test.py` | `WeChat Collection Run` 阶段、进度、终态、单实例锁、状态 API。 |
| `workbench/tests/pty_session_test.py` | ConPTY/WS 生命周期、尺寸、退出码、受保护路径与清理。 |
| `workbench/tests/wave_orchestrator_test.py` | `Wave` 阶段推进、`Steward` 审核、并发、失败重试、产物交接。 |
| `workbench/tests/security_hardening_test.py` | `Trusted Local`、CSRF、Host/Origin、路径穿越、权限边界。 |
| `workbench/tests/release_acceptance_test.py` | 公开发行包验收：无个人串、模板可启动、本地闭环、端口/数据目录契约。 |

### 6.3 新增/改造测试的最小要求

- `google_off_test.py`：`google.enabled=false` 时，mock 网络层断言零调用；本地日程 CRUD 与简报仍通过。
- `drive_off_test.py`：Calendar/Tasks 开启、`drive.enabled=false` 时，卡片保存/启动/刷新均不触发 Drive；本地状态文件字节不变。
- `manual_sync_test.py`：首次开启 Google 不上传；显式推送带预览与幂等；冲突不被静默覆盖。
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

### C. Google OFF 闭环

- `google.enabled=false` 时，网络层零 Google 请求；无 OAuth 刷新、无健康探测、无后台重试。
- 本地日程创建、修改、完成、删除、绑定/解绑、简报读取全部通过。
- 简报含本地日程与待办；无 Google 错误提示。

### D. Drive OFF 独立生效

- Calendar/Tasks 正常、`drive.enabled=false` 时，卡片、Markdown、`local_schedules.json`、附件、回填归档、派单日志均不读写 Drive。
- UI 显示“本地保存”；无 Drive 重试与错误噪音。
- 重新开启 Drive 后，只有用户显式动作才上传。

### E. 手动同步

- 首次开启 Google 不上传旧本地数据。
- 推送/拉取均有预览、确认、逐条结果与幂等键。
- 冲突按 `Tombstone` + 更新时间策略处理，无法判定时保留双方待选。

### F. 核心工作流

- `Action Card` + `Action Graph` + 每日简报 + `Built-in Assistant` 工具调用 + `Context Fallback` + `User Memory` 通过端到端测试。
- ConPTY/WS `Dispatch Session` 可创建、追问、退出、清理；`Wave` / `Wave Stage` / `Steward` 可推进并产出 `Workspace Artifact`。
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
5. 其他：移动端原生 App、公开 SaaS 托管、团队权限模型、Gmail/Drive 之外的 Google 服务。

---

## 10. Phase 2 实施顺序（供新 worktree 会话）

1. **配置内核**：新增统一配置加载与 schema；空模板；移除运行期档位分支；迁移器。
2. **生态网关**：Google 主开关 + 三服务分开关；Drive 独立关闭；出站统一收口；状态与错误模型。
3. **本地日程闭环**：`local_schedules.json` CRUD、卡片绑定、简报、`Board Promotion` / `Unlink Source` / `Tombstone` 全链路去掉档位依赖。
4. **手动同步**：预览、确认、幂等、冲突与回执。
5. **隐私清理**：个人串替换为配置；`00_profile/` 与真实配置迁出源码树；打包 allowlist 与测试夹具清理。
6. **回归**：按第 6.2 / 6.3 节补齐并跑通；更新 `README.md`、`GLOSSARY.md` 中已过时的 `Profile` 定义。

每一步都以 HTTP/WS API + `Data Dir` 接缝验证，不以内部函数单测替代端到端验收。
