# 个人工作台功能清单（FEATURES.md）

本文档按页面列出当前前端（`src/`）所有用户可感知的功能，作为前端 UI/UX 重建第 0 阶段「功能守恒关卡」的基线清单（见 `docs/ux/WORKFLOW.md` 第 4 节）。

页面划分：
- `SHELL`：导航框架（侧栏、顶栏、全局浮层与实时同步）
- `BOARD`：看板（`#/`）
- `CARD`：行动卡详情页（`#/card/<id>`）
- `DISPATCH`：派单（行动卡内派单工作区与 `#/dispatch` 派单工作台）
- `CAL`：日历（`#/calendar`）
- `INBOX`：收件箱（`#/inbox`）
- `SETTINGS`：设置（`#/settings[/标签]`）

---

## SHELL · 导航框架与全局入口

### SHELL-01 · 区域导航与当前位置标识
代码位置：`src/App.tsx`、`src/lib/routes.ts`

- **SHELL-01.01 品牌标识回看板**：入口：宽屏左侧栏顶部「个人工作台」链接（`#/`）；效果：切换路由回看板页；隐性规则：窄屏（`<md`）隐藏品牌标识，仅在桌面端显示。
- **SHELL-01.02 五大区域导航切换**：入口：桌面左侧栏或手机底栏「工作台区域」导航中的「看板」「日历」「收件箱」「派单」「设置」链接；效果：切换 URL Hash（`#/`、`#/calendar`、`#/inbox`、`#/dispatch`、`#/settings`）并关闭当前浮层、滚回页顶；隐性规则：仅非卡片详情页时为当前区域设置 `aria-current="page"`，`#/workspace/...` 作为 `#/dispatch/...` 的旧地址别名兼容解析。
- **SHELL-01.03 收件箱待处理角标**：入口：导航栏「收件箱」旁数字角标；效果：实时展示 `overview.candidate_count` 待处理总数；隐性规则：数量为 0 时不显示。

### SHELL-02 · 全局页头与区域操作区
代码位置：`src/App.tsx`、`src/lib/overlays.ts`、`src/components/WorkbenchOverlays.tsx`

- **SHELL-02.01 页头返回看板**：入口：卡片详情页（`#/card/<id>`）页头左侧「返回看板」链接；效果：跳转回 `#/`；隐性规则：仅卡片详情页显示，其余区域页左侧显示区域一级标题 `h1`。
- **SHELL-02.02 浮层关闭与焦点归还**：入口：任意 Dialog/Sheet 右上角「关闭」按钮、遮罩层或按 `Esc` 键；效果：关闭当前浮层并把焦点归还给打开前的触发元素；隐性规则：由 Radix Dialog 统一托管。
- **SHELL-02.03 Toast 通知关闭**：入口：右上角 Toast 提示卡片的「关闭提示」按钮；效果：立即关闭该条提示；隐性规则：未手动关闭时 3.2 秒后自动消失。

### SHELL-03 · 每日简报抽屉
代码位置：`src/components/AssistantPanels.tsx`、`src/components/WorkbenchOverlays.tsx`

- **SHELL-03.01 打开每日简报抽屉**：入口：任意页面页头右侧「每日简报」图标按钮；效果：在右侧滑出抽屉展示当日简报（标准五段标题按区块卡片渲染，否则整段 Markdown 渲染）；隐性规则：无简报时显示空状态引导，处于 `local_fallback` 时显示模板降级提示。
- **SHELL-03.02 手动刷新简报**：入口：每日简报抽屉右上角「手动刷新」按钮；效果：调用 `POST /api/brief/refresh` 重新生成简报并刷新工作台概览；隐性规则：30 秒内已有刷新请求时返回 `skipped: "recent_attempt"` 并提示稍后再试，请求中按钮禁用并显示「正在生成」。

### SHELL-04 · 命令面板（全局 AI 助手与上下文感知）
代码位置：`src/components/CommandPalette.tsx`、`src/components/ProposalCard.tsx`、`src/components/DispatchCopilot.tsx`、`src/lib/paletteContext.ts`、`src/App.tsx`

- **SHELL-04.01 唤出与收起命令面板**：入口：页头右侧「命令面板」图标按钮，或全局快捷键 `Ctrl+K` / `⌘+K`；效果：打开或收起命令面板弹窗，打开时先调 `POST /api/inbox/proposals`（`defer`）转出遗留提议并调 `GET /api/llm/chat/history` 读取历史，关闭时再次 `defer` 并刷新概览；隐性规则：面板最多展示最近 30 条对话，模型未配置时徽标显示「模型未配置」。
- **SHELL-04.02 发送上下文对话**：入口：命令面板底部「消息」文本框输入后点击「发送」或按 `Ctrl/⌘+Enter`；效果：附带当前 `view`、`card_id`、`calendar_range`、`inbox_selection` 上下文调用 `POST /api/llm/chat`；隐性规则：消息上限 4000 字，空白禁止发送，`context_fallback` 模式时显示降级提示。
- **SHELL-04.03 清空助手对话**：入口：命令面板顶部「清空对话」按钮；效果：调用 `POST /api/llm/chat/clear` 清空面板历史记录；隐性规则：无对话记录或请求进行中禁用。
- **SHELL-04.04 快捷指令（设置/非卡片/卡片页）**：入口：命令面板顶部「起草身份档案」（仅 `view === "settings"`）、非卡片页「设置微信采集范围」（`!cardId`）、卡片页「派单这张卡」「总结最近派单」（`cardId`）；效果：自动发送对应预设指令给助手；隐性规则：请求进行中禁用。
- **SHELL-04.05 助手提议卡处理（面板内）**：入口：助手回复中的提议卡「不要」「修改 / 应用修改」「应用 / 应用整组规则」「查看将发出的提示词」折叠区；效果：调用 `POST /api/inbox/proposals`（`apply` / `dismiss`），若为 `save_identity_profile` 派发 `identity-profile-changed` 事件；隐性规则：身份草稿超 500 字时禁用「应用」。
- **SHELL-04.06 卡片副驾驶：Orca 提问回答**：入口：卡片详情页打开命令面板时若最近 Orca 派单有未回答提问，显示「Orca 派单 · 助手提问」区块，「回答 Orca 助手的提问」文本框 +「转达给助手」按钮；效果：每 3 秒轮询 `dispatchHistory`/`dispatchStatus`，提交调用 `POST /api/dispatch/orca/answer` 记入卡片动态；隐性规则：回答为空时禁用按钮。
- **SHELL-04.07 卡片副驾驶：内置运行回答与待核验处理**：入口：卡片详情页打开命令面板时「最近一次派单」区块内的「回答助手的提问」+「送达助手」，以及结束后的待核验「退回」「确认」按钮；效果：分别调用 `POST /api/runs`（`message`）与 `POST /api/inbox/verifications`（`confirm` / `return`）；隐性规则：退回原因可选填，无待核验条目时显示提示。

### SHELL-05 · 首次使用设置向导
代码位置：`src/components/SetupWizard.tsx`、`src/components/SetupControls.tsx`、`src/App.tsx`

- **SHELL-05.01 自动弹出首次设置向导**：入口：首次使用工作台且满足 `!setup.settings.complete && !overview.projects.length && !cardId` 时自动弹出；效果：展示五步向导（欢迎 → 消息来源 → AI 与分工 → 日程方式 → 开始使用）；隐性规则：进度随 `setup.settings.step` 恢复，可按 `Esc` 关闭。
- **SHELL-05.02 向导第 1 步欢迎与跳过**：入口：向导欢迎页「跳过，直接使用」与「开始配置」按钮；效果：「跳过」调用 `POST /api/setup/complete` 并关闭向导，「开始配置」进入第 2 步；隐性规则：无。
- **SHELL-05.03 向导第 2 步消息来源与安装采集工具**：入口：单选「先用手动建卡与粘贴 / 采集微信消息生成候选」、采集工具「一键安装采集工具」、微信模式下「采集频率」下拉框、「上一步」「下一步，连接 AI」；效果：安装调 `POST /api/setup/install-wechat-collector`，下一步调 `POST /api/setup/messages`；隐性规则：切回手动模式时保留原采集频率。
- **SHELL-05.04 向导第 3 步 AI 与任务分工**：入口：「检测本机助手」、助手复选框、「任务类别」编辑/「添加任务类别」/「删除任务类别」图标、「配置内置模型」折叠区（含常用接口示例填充与「测试并保存模型」）、「下一步，设置日程」；效果：保存助手与分工调 `POST /api/setup/ai`，测试模型调 `POST /api/setup/credential`；隐性规则：存在空名称的自定义任务类别时禁用下一步。
- **SHELL-05.05 向导第 4/5 步完成与快速起步**：入口：第 4 步「下一步」（`POST /api/setup/schedule`），第 5 步「稍后添加」「新建日程」「新建行动卡」按钮；效果：调用 `POST /api/setup/complete` 完成引导，后两者关闭向导并打开「新建事务」对应标签页；隐性规则：无。

### SHELL-06 · 实时同步、断线重连与浏览器通知
代码位置：`src/hooks/useWorkbench.ts`、`src/lib/runNotice.ts`、`src/App.tsx`

- **SHELL-06.01 WebSocket 实时同步与轮询**：入口：后台自动运行，连接失败时页顶显示「重新连接」按钮；效果：监听 `/ws/events` 的 `store_change`/`resync`（250ms 防抖刷新 `overview`/`setup` 及版本号），窗口聚焦或可见时每 15 秒轮询；隐性规则：断线后每 3 秒自动重连，点击「重新连接」立即重拉。
- **SHELL-06.02 派单浏览器桌面通知**：入口：后台监听 `/ws/events` 的 `run_notice` 事件；效果：当派单结束或助手提问且浏览器已授权通知时弹出桌面通知；隐性规则：通知权限仅在用户启动内置执行器派单时请求。

---

## BOARD · 看板（`#/`）

### BOARD-01 · 分类筛选栏
代码位置：`src/App.tsx`、`src/components/Board.tsx`

- **BOARD-01.01 分类标签筛选**：入口：看板顶部「卡片分类」导航栏中的「全部」、各自定义分类按钮、「未分类」、「已完成」；效果：切换当前展示分类（`@all` / 分类 ID / `@none` / `@done`）；隐性规则：默认选中「全部」，选中「已完成」时隐藏「此刻聚焦」并仅展示已关闭卡片，切换时若页头状态不在对应列表内则重置为「全部状态」。

### BOARD-02 · 搜索与状态筛选
代码位置：`src/App.tsx`、`src/components/Board.tsx`

- **BOARD-02.01 关键词搜索行动卡**：入口：看板页头「搜索行动卡…」输入框；效果：实时过滤名称、目标、背景、进展、负责人或下一步动作包含关键词的卡片；隐性规则：不区分大小写，仅前端过滤。
- **BOARD-02.02 按状态筛选行动卡**：入口：看板页头「行动卡状态」下拉框；效果：按所选状态过滤「此刻聚焦」与「持续推进」列表；隐性规则：选项随当前是否处于「已完成」分类自动切换为未关闭或已关闭状态集。

### BOARD-03 · 新建事务弹窗（新建行动卡 / 日程与待办）
代码位置：`src/App.tsx`、`src/components/WorkbenchOverlays.tsx`、`src/components/BoardForms.tsx`

- **BOARD-03.01 打开新建事务弹窗**：入口：看板页头「新建」按钮，或工作台无卡片时「此刻聚焦」空状态内的「新建」按钮；效果：打开「新建事务」对话框（含「行动卡」「日程与待办」两个标签页）；隐性规则：`overview` 未就绪时禁用。
- **BOARD-03.02 新建「持续推进」行动卡**：入口：「新建事务 → 行动卡」标签页表单（标题、分类、状态、目标）与「新建行动卡」按钮；效果：调用 `POST /api/projects/upsert`（`action: "create"`）创建无日期行动卡并跳转至 `#/card/<id>`；隐性规则：标题为空时禁用提交，默认分类为当前筛选分类或首个分类。
- **BOARD-03.03 新建日程与待办（看板入口）**：入口：「新建事务 → 日程与待办」标签页表单（名称、类型、分类、日期类型、开始/截止时间含 `DatePicker`/`TimePicker` 与「清除时间」、结束时间、地点、备注）与「创建日程」按钮；效果：调用 `POST /api/local-schedules/upsert`（`action: "create"`）并刷新概览；隐性规则：名称为空或类型为活动且未填开始时间时禁用提交。

### BOARD-04 · 管理分类与删除分类弹窗
代码位置：`src/App.tsx`、`src/components/BoardForms.tsx`、`src/components/CategoryDeleteDialog.tsx`

- **BOARD-04.01 添加或编辑分类**：入口：看板分类栏末尾「分类」按钮打开「管理分类」弹窗，选择「添加分类」或已有分类，编辑名称、选择 10 种图标与 8 种颜色后点击「添加分类 / 保存分类」；效果：调用 `POST /api/categories/upsert`（`create`/`rename`）并重置筛选为「全部」；隐性规则：名称为空时禁用保存。
- **BOARD-04.02 删除分类及日程处理方式**：入口：「管理分类」弹窗选中已有分类后点击「删除分类」打开确认框，单选「只删除分类」或「同时删除其下日程」后点击「删除分类 / 删除分类和日程」（或「取消」）；效果：打开时先调 `GET /api/store/categories?id=<id>&usage=1` 统计用量，确认后调 `POST /api/categories/upsert`（`delete`）；隐性规则：每次打开默认选中「只删除分类」不记忆上次选择，选同时删除日程时显示不可撤销警示，用量未返回前禁用操作。

### BOARD-05 · 此刻聚焦（置顶、取消置顶、拖拽排序与视差悬停）
代码位置：`src/App.tsx`、`src/components/Board.tsx`、`src/components/BoardDrag.tsx`

- **BOARD-05.01 置顶卡片到此聚焦（上限 3 张）**：入口：「持续推进」卡片右上角图钉按钮（`置顶 <卡名>`），或将非置顶卡片拖入「此刻聚焦」虚线区；效果：写入 `localStorage`（`workbench.view.pins`）并弹出 Toast；隐性规则：最多置顶 3 张，满 3 张时阻止并弹出错误 Toast，已关闭卡片自动过滤。
- **BOARD-05.02 取消置顶**：入口：「此刻聚焦」卡片右上角「已置顶」按钮（`取消置顶 <卡名>`）；效果：从 `workbench.view.pins` 移除并弹出 Toast；隐性规则：无。
- **BOARD-05.03 置顶卡拖拽排序**：入口：非触屏设备按下「此刻聚焦」内卡片（避开内部按钮）拖动超过 6px 至同区另一卡片位置；效果：更新 `workbench.view.pins` 顺序；隐性规则：触屏设备禁用拖拽，卡片悬停时有 3D 微倾与高光效果。
- **BOARD-05.04 从此刻聚焦进入派单**：入口：「此刻聚焦」卡片右下角「派单」按钮；效果：跳转至 `#/card/<id>`；隐性规则：无。

### BOARD-06 · 持续推进列表、拖拽排序与快捷标记完成
代码位置：`src/App.tsx`、`src/components/Board.tsx`、`src/components/BoardDrag.tsx`

- **BOARD-06.01 快捷标记卡片完成**：入口：「此刻聚焦」或「持续推进」卡片右上角勾选图标按钮（`标记完成 <卡名>`）；效果：调用 `POST /api/projects/upsert`（`status: "done"`），同时移出置顶列表并弹出 Toast；隐性规则：已关闭卡片不显示此按钮。
- **BOARD-06.02 持续推进卡片拖拽排序**：入口：非触屏设备在「持续推进」列表按下卡片拖动超过 6px 至同区另一卡片位置；效果：更新顺序并持久化至 `localStorage`（`workbench.view.ongoing`）；隐性规则：触屏设备禁用。
- **BOARD-06.03 展开卡片详情**：入口：「持续推进 / 已完成及归档」卡片右下角「展开」按钮；效果：跳转至 `#/card/<id>`；隐性规则：无。

---

## CARD · 行动卡详情页（`#/card/<id>`）

### CARD-01 · 行动卡基本信息编辑与保存
代码位置：`src/components/CardWorkspace.tsx`

- **CARD-01.01 编辑基本信息与核心文本**：入口：卡片详情页「标题」「状态」「分类」「背景」「目标」「完成标准」「进展」输入/选择框；效果：记录未保存变更到局部 `edited` 状态；隐性规则：状态下拉兼容显示未知历史状态值。
- **CARD-01.02 保存卡片修改**：入口：卡片详情页底部「保存修改」按钮；效果：等待行动图保存队列完成后调用 `POST /api/projects/upsert`（`action: "update"`）并刷新概览；隐性规则：无未保存修改或请求中禁用，标题为空时拦截报错。
- **CARD-01.03 未保存离开提醒**：入口：存在未保存修改时点击侧栏导航、页头「返回看板」或浏览器后退，或刷新/关闭标签页；效果：站内离开弹出应用内确认对话框（「保存并离开」「不保存，离开」「留在这里」，`Esc` 等于「留在这里」），刷新或关闭标签页触发浏览器 `beforeunload` 提示；隐性规则：切换「行动图 / 派单」标签页不提示。

### CARD-02 · 快速追加进展
代码位置：`src/components/CardWorkspace.tsx`

- **CARD-02.01 页头快速追加进展**：入口：卡片详情页右上角「记录进展」输入框（`Enter` 提交）或「记录」按钮；效果：等待行动图保存队列后调用 `POST /api/projects/upsert`（`add_progress`）并清空输入框；隐性规则：输入为空时禁用「记录」。

### CARD-03 · 关联日程区块
代码位置：`src/components/CalendarCardLinks.tsx`、`src/App.tsx`

- **CARD-03.01 查看并跳转关联日程**：入口：卡片详情页「关联日程」区块内的日程条目按钮；效果：读取 `GET /api/store/calendar-entries?card_id=<id>` 展示关联活动/待办，点击条目跳转至 `#/calendar` 并自动打开该日程编辑弹窗；隐性规则：已完成条目标题带删除线。

### CARD-04 · 行动图（步骤画布、编辑、连线、框选与自动排版）
代码位置：`src/components/ActionGraph.tsx`、`src/hooks/useCardGraph.ts`

- **CARD-04.01 新建步骤**：入口：行动图工具栏「新建步骤」按钮；效果：在画布末尾新增默认步骤（`新步骤`、`agent`、`todo`）并自动选中进入编辑态，队列保存；隐性规则：无。
- **CARD-04.02 选定助手步骤**：入口：行动图工具栏「选定助手步骤」按钮；效果：一键选中所有 `owner === "agent"` 的步骤；隐性规则：无。
- **CARD-04.03 自动排版**：入口：行动图工具栏「自动排版」按钮；效果：按有向分层布局重新计算所有节点坐标并保存；隐性规则：节点数少于 2 个时禁用。
- **CARD-04.04 仅派发选定步骤**：入口：选中至少 1 个步骤后工具栏出现的「仅派发选定步骤」按钮；效果：切换卡片页签至「工作区」并将所选步骤带入派单面板；隐性规则：未选中任何步骤时不显示。
- **CARD-04.05 步骤节点选择与画布框选**：入口：点击步骤节点单选、`Shift/Ctrl/Meta+点击` 多选，或在画布空白处按下左键拖动框选；效果：更新选中步骤列表并同步到派单草稿；隐性规则：触屏设备禁用画布框选。
- **CARD-04.06 拖动移动步骤节点**：入口：非触屏设备按下步骤节点拖动超过 4px；效果：移动节点坐标，松手后自动保存；隐性规则：最小坐标限制为 8px，触屏设备禁用。
- **CARD-04.07 拖拽端口或点击连线**：入口：悬停步骤节点出现上下左右 4 个端口圆点并拖向目标节点松手，或在底部编辑区点击「连线」后再点击目标节点；效果：创建有向依赖连线并保存；隐性规则：同向重复连线或起止相同不创建，触屏设备禁用端口拖拽。
- **CARD-04.08 选择与删除连线**：入口：点击画布连线，底部出现「已选连线」条，点击「取消选择」或「删除连线」；效果：删除连线并保存；隐性规则：未选中连线时不显示操作条。
- **CARD-04.09 编辑与删除选中步骤**：入口：选中步骤后底部「编辑步骤」栏（步骤内容文本框支持 `Ctrl/⌘+Enter` 或失焦保存、步骤负责人可选「人负责 / 助手负责」、步骤状态、负责助手可选「选择助手」或已启用助手、阻塞原因支持 `Enter` 或失焦保存、「删除步骤」按钮）；效果：更新或删除节点及相关连线并自动保存；隐性规则：步骤内容清空失焦会恢复原文本，仅 `owner === "agent"` 时显示「负责助手」下拉框，原指派助手若已停用仍以「`<name>` · 原指派」禁用项保留。

### CARD-05 · 工作区标签页与执行目录绑定
代码位置：`src/components/CardWorkspace.tsx`

- **CARD-05.01 切换行动图与工作区标签页**：入口：卡片详情页中部「行动图」「工作区」标签页；效果：切换行动图画布与派单工作区；隐性规则：URL 带 `?dispatch` 或存在未发送派单草稿时默认进入「工作区」。
- **CARD-05.02 选择、输入与打开执行目录**：入口：「工作区」标签页顶部「执行目录」输入框、「选择工作区」按钮、「打开工作区」按钮；效果：「选择工作区」调 `POST /api/system/pick-folder` 并立即保存刷新，「打开工作区」调 `POST /api/system/open-path` 打开目录；隐性规则：目录为空时禁用「打开工作区」，取消选择系统弹窗时提示「未选择目录」。
- **CARD-05.03 跳转派单工作台**：入口：「工作区」标签页内「打开派单工作台」按钮；效果：跳转至 `#/dispatch/<cardId>`；隐性规则：无。

### CARD-06 · 历史进展记录、参考原件与卡片动态折叠区
代码位置：`src/components/CardWorkspace.tsx`、`src/components/CardActivity.tsx`

- **CARD-06.01 展开查看历史进展**：入口：卡片中下部「进展记录 N 条」折叠按钮；效果：展开或收起按序号排列的 `card.completed` 列表；隐性规则：默认折叠。
- **CARD-06.02 展开查看卡片动态**：入口：卡片中下部「动态」折叠按钮；效果：展开时调用 `GET /api/store/activity?card_id=<id>&limit=100` 展示由新到旧的变更动态时间线；隐性规则：默认折叠。
- **CARD-06.03 参考原件管理（上传/本地/路径/打开）**：入口：卡片中下部「参考原件 N 份」折叠按钮展开后，点击「上传附件」「选择本地原件」、输入路径点「绑定本地文件」或点击已挂路径；效果：分别调 `POST /api/attachments/upload`、`POST /api/system/pick-files` + `link-local`、`link-local`、`POST /api/system/open-path`；隐性规则：上传附件上限 8 MiB，默认折叠。
- **CARD-06.04 从微信原件中选择弹窗**：入口：「参考原件」折叠区内点击「从微信原件中选择」按钮；效果：调 `GET /api/attachments/candidates` 打开弹窗，支持「搜索微信原件」过滤、复选框多选，点「加入本卡」调 `link-local` 挂载（或点「取消」关闭）；隐性规则：未选任何文件时禁用「加入本卡」，本机缺失文件标注「文件已不在本机」。

### CARD-07 · 卡片置顶开关、标记完成/恢复与删除行动卡
代码位置：`src/components/CardWorkspace.tsx`、`src/App.tsx`

- **CARD-07.01 卡片内置顶焦点开关**：入口：标题行右侧「置顶焦点」Switch 开关；效果：读写 `localStorage`（`workbench.view.pins`）置顶或取消置顶当前卡片；隐性规则：已置顶达 3 张时开关不变灰，点击后弹出 Top Layer Toast 提示「最多置顶 3 张，请先取消一张」；已关闭卡片不可置顶并旁注原因。
- **CARD-07.02 标记完成 / 恢复进行中**：入口：卡片底部「标记完成 / 恢复进行中」主按钮；效果：保存未提交修改并将状态切换为 `done` 或 `in_progress`；隐性规则：请求中显示「标记完成中… / 恢复中…」。
- **CARD-07.03 删除行动卡（含二次确认）**：入口：卡片底部「删除行动卡」按钮打开确认弹窗，点击「确认删除」或「取消」；效果：调用 `POST /api/projects/upsert`（`action: "delete"`），刷新概览并返回看板；隐性规则：删除必须经弹窗二次确认。

---

## DISPATCH · 派单（`#/card/<id>` 工作区与 `#/dispatch`）

### DISPATCH-01 · 执行助手选择、派单通道与执行模式配置
代码位置：`src/components/Dispatch.tsx`、`src/lib/dispatchDrafts.ts`

- **DISPATCH-01.01 选择执行助手**：入口：派单面板「选择执行助手 / 已选 N 位助手」摘要按钮展开复选框浮层；效果：勾选或取消勾选已启用助手（内置通道显示 CLI 可用状态），未手动选择且有匹配分类偏好时自动预选默认助手；隐性规则：所有草稿按卡片 ID 持久化在 `localStorage`（`workbench.dispatchDraft.v1.<id>`）。
- **DISPATCH-01.02 切换派单通道与 Orca 配置**：入口：「派单通道」下拉框（内置执行器 / 发送到 Orca），选 Orca 时显示「Orca 工作区」「Orca 首发助手」下拉框与「发送后聚焦到 Orca」复选框；效果：选 Orca 时调 `GET /api/dispatch/orca/options` 加载工作区与可用助手；隐性规则：未选定有效工作区或 Orca 首发助手时禁用发送。
- **DISPATCH-01.03 选择模型、推理强度与查看额度**：入口：各目标/主导助手旁的「模型」「推理强度」下拉框；效果：调 `GET /api/assistant-accounts` 获取可用模型、强度选项及剩余额度；隐性规则：模型与推理强度下拉默认提供「使用助手默认模型」与「默认强度」空值选项（留空由助手自身配置决定），所选模型或强度不可用时标注「（不可用）」并拦截发送。
- **DISPATCH-01.04 多助手指定主导助手**：入口：内置执行器模式下选中 `>= 2` 位助手时出现的「主导助手」下拉框；效果：指定负责拆分任务与启动分工（最多 3 个）的主导助手；隐性规则：多助手派单未选定有效主导助手时禁用发送。
- **DISPATCH-01.05 派单模式开关（先出方案/隔离工作区/内置生成）**：入口：派单面板「先出方案」「隔离工作区」（仅内置通道）、「使用内置助手生成」三个 Switch 开关（含悬停提示）；效果：更新派单草稿对应偏好；隐性规则：「使用内置助手生成」默认值取自 `overview.model_configured`。

### DISPATCH-02 · 补充交付要求、`/` 唤起本地 Skill 与生成派单指令
代码位置：`src/components/Dispatch.tsx`、`src/components/DispatchSkillField.tsx`、`src/lib/dispatchDrafts.ts`

- **DISPATCH-02.01 `/` 唤起本地 Skills 自动补全**：入口：在「补充交付要求」或「派单提示词」输入框输入 `/` 加关键词；效果：弹出最多 8 条匹配的本地 Skills 列表，支持 `ArrowUp`/`ArrowDown` 移动、`Enter` 插入、`Esc` 关闭；隐性规则：选中后加入「已手选 Skills」区，点击标签按钮（`取消关联 <name>`）可移除。
- **DISPATCH-02.02 生成指令与取消生成**：入口：「生成指令 / 重新生成」按钮与生成中出现的「取消生成」按钮；效果：先保存卡片与行动图，再调 `POST /api/llm/generate-prompt` 生成提示词并填充目标/完成标准/匹配 Skills；取消则中止请求；隐性规则：派单条件变化导致 `promptScope !== scopeKey` 时显示「派单条件已变更，请重新生成」。
- **DISPATCH-02.03 同步编辑目标、完成标准与提示词**：入口：生成后展开的「目标」「完成标准」输入框与「派单提示词」文本框；效果：修改目标或完成标准时自动同步更新提示词正文对应段落；隐性规则：目标或完成标准为空时提示缺失字段并禁用发送按钮。

### DISPATCH-03 · 发起派单（内置执行器 / Orca）
代码位置：`src/components/Dispatch.tsx`

- **DISPATCH-03.01 发送到内置执行器或 Orca**：入口：派单面板主按钮「发给助手」或「发送到 Orca」；效果：若无有效提示词则先触发生成；若有目标/完成标准改动先写回卡片；内置通道请求通知权限并调 `POST /api/runs`（`start`）后跳转 `#/dispatch/<cardId>/<runId>`；Orca 通道调 `POST /api/dispatch/send` 并展示启动回执；隐性规则：内置通道要求已配置 `workspace_dir` 且助手支持内置执行器；Orca 通道按载荷指纹生成幂等 `client_key` 防重。

### DISPATCH-04 · 卡片内派单历史与日志详情
代码位置：`src/components/DispatchHistory.tsx`

- **DISPATCH-04.01 展开派单历史与刷新**：入口：卡片「工作区」标签页底部「派单历史」按钮及展开后的「刷新历史」按钮；效果：调 `GET /api/dispatch/history?project_id=<id>` 列出历史派单记录；隐性规则：默认折叠。
- **DISPATCH-04.02 查看单条派单日志与结束 Orca 派单**：入口：历史记录行点击「查看派单日志 / 收起派单日志」，日志内可点「刷新状态」与「结束 Orca 派单」；效果：调 `GET /api/dispatch/status` 展示状态、会话句柄、结论、生成稿、终稿；点击「结束 Orca 派单」调 `POST /api/dispatch/orca/end`；隐性规则：仅 `channel === "orca"` 且状态为 `launched` 或 `unknown` 时显示「结束 Orca 派单」。

### DISPATCH-05 · 派单工作台：工作区列表、已归档切换与运行时间线
代码位置：`src/components/DispatchDesk.tsx`、`src/components/RunTimeline.tsx`、`src/hooks/useRuns.ts`

- **DISPATCH-05.01 回行动卡派单快捷跳转**：入口：派单工作台顶部「回行动卡派单」按钮；效果：跳转至 `#/card/<cardId>?dispatch`；隐性规则：仅选中活跃卡片且非归档视图时显示。
- **DISPATCH-05.02 工作区列表折叠与运行选择**：入口：派单工作台左侧「工作区列表」点击卡片项展开/折叠，点击具体运行条目；效果：读取 `GET /api/runs` 与 `GET /api/runs/events` 并订阅 `/ws/events` 实时更新，切换 URL `#/dispatch/<cardId>/<runId>`；隐性规则：主导运行在前、子分工缩进紧随其后，排队中显示「第 N 位」。
- **DISPATCH-05.03 切换已归档工作区**：入口：工作区列表底部「已归档工作区 / 返回工作区」按钮；效果：在活跃卡片与已关闭/已删除卡片工作区之间切换；隐性规则：若 URL 指向已归档卡片则自动切入已归档视图。
- **DISPATCH-05.04 中断、取消排队与继续/恢复运行**：入口：时间线顶部「中断 / 取消排队」按钮、「继续 / 恢复会话 / 再来一轮」按钮；效果：分别调 `POST /api/runs` 的 `interrupt` 与 `resume`；隐性规则：仅 `running`/`queued` 显示中断/取消排队，仅非运行态且具备 `native_session_id` 或首轮运行支持恢复。
- **DISPATCH-05.05 时间线事件折叠与父子运行跳转**：入口：时间线内「展开提示词」「思考」「输出」`<details>` 折叠区，以及分工事件「查看分工时间线」和子分工顶部「回到主导助手的时间线」按钮；效果：展开详情或切换当前查看的运行时间线；隐性规则：新事件到达自动滚动到底部。
- **DISPATCH-05.06 追加消息与回答助手提问**：入口：时间线底部「追加一句话」文本框与「发送」按钮；效果：调用 `POST /api/runs`（`action: "message"`）回答提问、给运行中助手排队补话或让已结束助手继续；隐性规则：文本为空或既未运行又不可恢复时禁用发送。

---

## CAL · 日历（`#/calendar`）

### CAL-01 · 日/周/月视图切换与时间导航
代码位置：`src/components/CalendarWeek.tsx`

- **CAL-01.01 切换日/周/月视图**：入口：日历顶部「日」「周」「月」按钮；效果：切换视图并持久化至 `localStorage`（`workbench.calendar.view`），按新区间请求 `calendar-entries` 与 `lunar` 接口；隐性规则：默认周视图。
- **CAL-01.02 翻页、回到今天与错误重试**：入口：日历顶部「今天」「上一天/周/月」「下一天/周/月」按钮及加载失败时的「重试」按钮；效果：按当前视图步长前后翻页或回到今日并滚动网格到当前时间附近；隐性规则：主视图跨月时同步更新迷你月历月份。

### CAL-02 · 迷你月历与分类可见性/删除
代码位置：`src/components/CalendarMini.tsx`、`src/components/CalendarWeek.tsx`、`src/components/CategoryDeleteDialog.tsx`

- **CAL-02.01 迷你月历翻月与跳日**：入口：左侧「迷你月历」的「上个月」「下个月」按钮与日期格子；效果：翻看月份或点击日期跳转主视图锚点；隐性规则：周视图高亮所在整周，日视图高亮当天。
- **CAL-02.02 分类日历显隐过滤**：入口：左侧「日历分类」复选框列表（含「未分类」）；效果：切换对应分类日程与逾期待办的可见性，持久化到 `localStorage`（`workbench.calendar.hidden`）；隐性规则：分类被删除后自动移出隐藏列表。
- **CAL-02.03 日历侧栏删除分类**：入口：非「未分类」行右侧垃圾桶按钮（`删除分类 <名称>`）；效果：打开 `CategoryDeleteDialog` 删除分类并刷新日历；隐性规则：同 `BOARD-04.02`。

### CAL-03 · 时间网格（日/周视图）：全天区、当前时间线与拖拽操作
代码位置：`src/components/CalendarTimeGrid.tsx`、`src/lib/calendarWeek.ts`

- **CAL-03.01 全天区与时间格展示及点击编辑**：入口：日/周视图顶部全天区及 24 小时时间格内的日程条目按钮；效果：展示全天/定时条目、农历与当前时间红线，点击条目打开编辑弹窗；隐性规则：全天区固定限高超出垂直滚动，同时间多事件自动分列排布。
- **CAL-03.02 时间格拖拽新建日程**：入口：在空白时间格按下左键拖动（15 分钟吸附）；效果：松手打开「新建日程」弹窗并预填起止时间；隐性规则：触屏设备禁用，移动阈值 4px。
- **CAL-03.03 拖拽移动日程与改时长**：入口：拖动单日定时非重复活动本体移动时间/日期，或拖动其底部边缘手柄（`data-resize-handle`）改时长（15 分钟吸附）；效果：松手调 `POST /api/store/calendar-entries`（`update`）保存；隐性规则：跨天、全天或重复日程不支持拖动（拖动重复日程松手时提示请在编辑中修改），无结束时间事件默认按 30 分钟计算。

### CAL-04 · 月视图网格与溢出展开
代码位置：`src/components/CalendarMonth.tsx`

- **CAL-04.01 月视图查看与单日展开**：入口：月视图格子内的日程条目、日期数字按钮及「还有 N 项」按钮；效果：点击条目打开编辑弹窗，点击日期数字或「还有 N 项」跳转到该日「日视图」；隐性规则：每格最多直接展示 3 条，超出部分折叠。

### CAL-05 · 逾期的待办与无截止日期的待办区块
代码位置：`src/components/CalendarWeek.tsx`

- **CAL-05.01 逾期的待办与无截止日期待办列表**：入口：日历网格下方「逾期的待办」「无截止日期的待办」区块内的条目按钮；效果：点击打开编辑弹窗；隐性规则：逾期待办按逾期天数降序排列且排除重复待办，受分类显隐控制。

### CAL-06 · 新建/编辑日程弹窗、重复规则与「设为行动卡」
代码位置：`src/components/CalendarEntryDialog.tsx`

- **CAL-06.01 打开新建/编辑日程弹窗**：入口：日历页头「新建日程」、时间格拖拽、点击日历/待办条目、卡片「关联日程」跳转或收件箱「查看结果」；效果：打开 `CalendarEntryDialog`；隐性规则：编辑时锁定「类型（活动/待办）」不可修改。
- **CAL-06.02 填写时间、常用时间栏与待办完成态**：入口：名称、类型、分类、备注、全天开关、起止/截止时间（含「开始/结束/截止常用时间」快捷按钮及 `+30 分钟/+1 小时/+2 小时` 偏移按钮）、地点、非重复待办「已完成」复选框；效果：编辑表单字段，点击「保存」调 `POST /api/store/calendar-entries`（`create`/`update`）；隐性规则：结束时间不得早于开始时间，并发冲突（409/404）提示关闭重开，若原所属分类已被删除则分类下拉保留显示「原分类已移除」占位项。
- **CAL-06.03 重复规则与单次发生完成**：入口：「重复」下拉框（不重复/每天/每周多选星期/每月几日）、重复结束日期，以及从具体发生点开重复待办时顶部的「完成本次 / 撤销本次完成」按钮；效果：配置重复系列或调用 `occurrence_completion` 切换单日完成状态；隐性规则：每周重复至少选一天，重复待办截止日期必填。
- **CAL-06.04 关联行动卡与「设为行动卡」**：入口：「关联行动卡」下拉框（含「不关联」与各未归档行动卡）、「设为行动卡」按钮、「查看行动卡」按钮；效果：「设为行动卡」在单事务中保存日程并创建关联卡片（`op: "create_card"`）且不关闭弹窗；点击「查看行动卡」跳转 `#/card/<id>`；隐性规则：未保存的新建日程禁用「设为行动卡」，若原关联行动卡已删除则下拉框保留显示「原行动卡已删除」占位项并提示失去关联。
- **CAL-06.05 删除日程（含二次确认）**：入口：编辑弹窗左下角「删除」→「确认删除 / 返回」；效果：调用 `POST /api/store/calendar-entries`（`op: "delete"`）删除日程（重复日程删除整个系列）；隐性规则：必须经二次确认。

---

## INBOX · 收件箱（`#/inbox`）

### INBOX-01 · 收件箱状态切换、类型筛选与批量操作
代码位置：`src/components/InboxQueue.tsx`

- **INBOX-01.01 切换待处理/已处理与条目类型筛选**：入口：收件箱左侧「待处理 / 已处理」标签页与「条目类型」筛选按钮组（全部 + 各类型）；效果：调用 `GET /api/inbox?state=...&type=...` 切换列表；隐性规则：仅待处理标签页显示数量角标。
- **INBOX-01.02 批量确认/忽略候选卡**：入口：待处理列表顶部「全选」复选框、「确认所选」「忽略所选」按钮；效果：调用 `POST /api/inbox/candidates` 批量落地或忽略所选候选卡；隐性规则：选中项 ID 同步到命令面板上下文，失败条目单独报错。
- **INBOX-01.03 批量确认新会话采集策略**：入口：存在待确认新会话时顶部「全选新会话」复选框与「保留仅归档」「采集并分析」「今后不采集」按钮；效果：调用 `POST /api/setup/messages` 批量保存；隐性规则：无。

### INBOX-02 · 候选卡审阅、编辑落地与恢复/查看
代码位置：`src/components/InboxQueue.tsx`

- **INBOX-02.01 候选卡落地设置与明细编辑**：入口：候选卡内「落地方式」（建为日程/追加到某张卡）、「目标行动卡」、单选「原文」文本框、附件复选框、「来源消息」`<details>` 折叠区，以及点击「编辑 / 收起」展开标题/分类/日程类型/时间/地点/追加进展字段；效果：配置落地参数；隐性规则：原文超 3000 字后端截断，追加模式未选目标卡时禁用确认。
- **INBOX-02.02 确认、忽略、恢复与查看结果**：入口：候选卡「忽略原因（可选）」输入框、「忽略」「确认：建为日程/追加到某张卡」按钮，已忽略卡「恢复待处理」按钮，已应用卡「查看结果」按钮；效果：调 `POST /api/inbox/candidates` 执行确认/忽略/恢复，「查看结果」跳转对应日程或卡片；隐性规则：忽略原因上限 400 字。

### INBOX-03 · 待核验条目审阅（助手回写确认/退回）
代码位置：`src/components/InboxQueue.tsx`

- **INBOX-03.01 核验助手回写内容**：入口：待核验卡片内点击行动卡名称跳转、点击「确认：应用到行动卡」、或点击「退回 / 取消退回」填写「退回原因」后点击「确认退回」；效果：调用 `POST /api/inbox/verifications`（`confirm` / `return`）；隐性规则：退回原因助手可见。

### INBOX-04 · 助手提议卡、学习建议、派单偏好建议与回顾触发
代码位置：`src/components/InboxQueue.tsx`、`src/components/LearningSuggestion.tsx`、`src/components/ProposalCard.tsx`

- **INBOX-04.01 处理助手提议卡**：入口：收件箱内 `proposal` 条目（「不要」「修改 / 应用修改」「应用 / 应用整组规则」「查看将发出的提示词」）；效果：调用 `POST /api/inbox/proposals`；隐性规则：同 `SHELL-04.05`。
- **INBOX-04.02 处理学习建议**：入口：`suggestion` 条目内「不要」「修改 / 收起」「采用 / 采用修改后的内容」按钮（修改时可改身份内容/会话角色或规则范围/匹配内容/处理方式）；效果：调用 `POST /api/inbox/suggestions`；隐性规则：必填字段为空时禁用采用，拒绝后不再提议。
- **INBOX-04.03 处理派单偏好建议**：入口：`preference` 条目内「不要」「修改 / 收起」「采用 / 采用修改后的偏好」按钮（修改时可改范围与内容）；效果：调用 `POST /api/inbox/preferences`；隐性规则：内容为空或非全局未选子值时禁用采用，拒绝后不再提议。
- **INBOX-04.04 触发派单回顾与学习回顾**：入口：`review` 条目「开始回顾」按钮、`learning_review` 条目「开始分析」按钮；效果：分别调 `POST /api/dispatch-preferences`（`review`）与 `POST /api/learning-suggestions`（`review`）生成建议；隐性规则：请求中禁用按钮。

### INBOX-05 · 新会话待确认与补分析进度
代码位置：`src/components/InboxQueue.tsx`

- **INBOX-05.01 单个新会话策略确认**：入口：`collection_scope` 条目复选框与「保留仅归档」「采集并分析」「今后不采集」按钮；效果：调用 `POST /api/setup/messages`；隐性规则：确认为「采集并分析」后已保存的近 30 天消息进入补分析队列。
- **INBOX-05.02 新会话补分析控制**：入口：队列上方「新会话补分析」面板「开始补分析 / 重试补分析」「收起」按钮；效果：调用 `POST /api/wechat/backfill`（`start` / `dismiss`），运行期间每 2 秒轮询进度；隐性规则：超过 30 天的消息自动跳过，失败保留现场可重试。

### INBOX-06 · 智能导入：文本提案解析
代码位置：`src/components/ImportPanel.tsx`

- **INBOX-06.01 粘贴文本解析提案**：入口：收件箱右侧「智能导入 → 文本提案」标签页「待解析文本」文本框与「解析提案」按钮；效果：调用 `POST /api/llm/parse-text-proposals`，生成提案后刷新概览并平滑滚动到左侧「待我处理」队列；隐性规则：文本为空时禁用按钮，请求中禁止切换标签页。

### INBOX-07 · 智能导入：微信采集、水位线管理与归档分析
代码位置：`src/components/ImportPanel.tsx`、`src/components/WechatArchive.tsx`

- **INBOX-07.01 微信前置条件引导跳转**：入口：「智能导入 → 微信采集」标签页未开启或未安装时显示的「前往安装采集工具 / 前往检测采集工具 / 前往设置」按钮；效果：跳转至 `#/settings/messages`；隐性规则：仅未就绪时显示。
- **INBOX-07.02 水位线保留与撤销推进**：入口：「本次采集保留当前水位线」复选框、「撤销最近一次推进 → 确认撤销推进 / 取消」按钮；效果：控制采集是否推进水位线或调用 `POST /api/wechat/collect/undo-watermark` 回退；隐性规则：仅存在 `undo_run_id` 且未在采集中时显示撤销按钮，需二次点击确认。
- **INBOX-07.03 采集增量消息与进度监控**：入口：「采集增量消息」按钮及下方「近期采集轮次」`<details>` 折叠详情；效果：调 `POST /api/wechat/collect/start`，`sessionStorage` 持久化 `job_id` 并每 2 秒轮询 `collectionJob`、每 2.5 秒轮询 `wechatRuns`；隐性规则：未开启或采集中禁用按钮。
- **INBOX-07.04 查看近期归档与分析结果**：入口：「查看近期归档」按钮，列表内「查看分析结果」「分析 / 分析本轮提案」按钮；效果：调 `GET /api/wechat/recent-logs` 与 `GET /api/wechat/archive` 展示归档概要与提案；隐性规则：受保护子树归档拒绝分析。
- **INBOX-07.05 预览发送范围、确认分析与取消分析**：入口：点击分析后弹出的「确认发送范围」面板「确认分析 / 取消」按钮，分析进行中显示的「取消分析」按钮；效果：确认后调 `POST /api/wechat/analyze/start` 并轮询 `analysisJob`，取消调 `POST /api/wechat/analyze/cancel`；隐性规则：无可用会话或未配置模型时禁用「确认分析」。

---

## SETTINGS · 设置（`#/settings[/标签]`）

### SETTINGS-01 · 消息来源：启用开关、调度方式与采集工具管理
代码位置：`src/components/SettingsPanels.tsx`、`src/components/SetupControls.tsx`

- **SETTINGS-01.01 启用微信采集与调度配置**：入口：「设置 → 消息来源」标签页「启用微信采集」开关、「采集调度方式」下拉框（仅手动/固定间隔/每日定点）、「间隔小时数」下拉框、定点 `TimePicker`（「添加时间点」「移除时间点」按钮）与「保存消息来源」按钮；效果：调用 `POST /api/setup/messages`；隐性规则：开关关闭时禁用调度控件，定点时间最少 1 个、最多 6 个。
- **SETTINGS-01.02 检测与安装采集工具**：入口：「检测采集工具」按钮、未安装时「一键安装采集工具」按钮、检测未就绪且有旧迁移时「前往旧数据迁移」按钮；效果：分别调 `POST /api/setup/probe-wechat`、`POST /api/setup/install-wechat-collector` 或切换至 `legacy` 标签页；隐性规则：无。

### SETTINGS-02 · 消息来源：助手引导的采集范围看板与撤销
代码位置：`src/components/WechatSessionRules.tsx`、`src/components/ScopeAssistant.tsx`、`src/components/ScopeBoard.tsx`

- **SETTINGS-02.01 启动与撤销采集范围助手**：入口：「采集范围」区块「让助手帮我设置」按钮与「撤销最近一次应用」按钮；效果：打开全屏向导弹窗或调 `POST /api/wechat/scope`（`undo`）恢复规则；隐性规则：仅 `undo_available` 为真时显示撤销按钮。
- **SETTINGS-02.02 四步扫描、披露与身份确认**：入口：弹窗内「开始只读扫描 / 取消」「同意并发送 / 不发送，退出」「确认并保存身份 / 退出，不保存」及失败时「重试生成看板」；效果：依次调 `scopeScan`、`scopeIdentity`、`scopeConfirmIdentity`（派发 `identity-profile-changed`）与 `scopeClassify`；隐性规则：中途关闭自动调 `scopeDecline`，身份超 500 字禁用确认。
- **SETTINGS-02.03 三列看板拖拽、批量选择与屏蔽关键词应用**：入口：三列看板内「按会话名搜索」、每列「全选」、复选框与「清除选择」、HTML5 拖拽单个或多个会话、单条「移除」、屏蔽关键词「接受并移到不采集」、底部「应用 / 取消，不写入 / 完成」；效果：调用 `POST /api/wechat/scope`（`apply`）一次性写入规则；隐性规则：关键词建议绝不匹配「采集并分析」列会话。

### SETTINGS-03 · 消息来源：高级规则与单会话状态管理
代码位置：`src/components/WechatSessionRules.tsx`

- **SETTINGS-03.01 展开高级规则与群/私聊总开关**：入口：「高级规则」折叠按钮、展开后「包含群聊」「包含私聊」Switch 开关；效果：立即调用 `POST /api/setup/messages` 保存；隐性规则：默认折叠。
- **SETTINGS-03.02 批量规则编辑器**：入口：「管理规则（N）」按钮展开编辑器，「新增规则」「匹配方式」「作用范围」「匹配内容」「状态」「删除规则」「保存规则」；效果：调用 `POST /api/setup/messages` 保存规则列表；隐性规则：按 会话 ID > 会话名 > 关键词 优先级生效，`match === "kind"` 时隐藏匹配内容输入框。
- **SETTINGS-03.03 读取近期会话与单会话覆盖/移除**：入口：「读取近期微信会话」按钮、状态筛选按钮组（全部/采集/仅归档/不采集）、「搜索会话」输入框、行内状态下拉框与「移除」按钮；效果：调 `GET /api/wechat/sessions` 加载列表，修改或移除立即调 `POST /api/setup/messages`；隐性规则：「移除」仅将当前会话改为 `pending` 待确认，不影响同组其他会话。

### SETTINGS-04 · 模型：模型来源选择、API 服务配置与助手账号/额度管理
代码位置：`src/components/ModelSettings.tsx`、`src/components/SetupControls.tsx`、`src/components/AssistantAccounts.tsx`、`src/components/EndpointProfiles.tsx`

- **SETTINGS-04.01 模型来源选择**：入口：「设置 → 模型」标签页「对话」「后台工作」下拉框与「保存模型来源」按钮；效果：调用 `POST /api/setup/model-sources` 保存；隐性规则：后台工作模型来源默认选中「跟随对话」（随对话来源同步），「Antigravity 订阅 · 暂不可用」选项禁用，未修改时禁用保存。
- **SETTINGS-04.02 API 服务配置与测试**：入口：「API 服务」卡片「接口地址 Base URL」、常用接口示例快捷按钮（硅基流动/玻尔/DeepSeek/OpenRouter）、「模型名称」「API 密钥」与「测试并保存模型」；效果：调用 `POST /api/setup/credential`；隐性规则：密钥留空沿用已保存密钥，地址或模型为空时禁用提交。
- **SETTINGS-04.03 Codex / Antigravity 账号与额度管理**：入口：「助手账号与额度」区块内「刷新额度」、Codex「Codex 账号名称 + 添加账号并登录」「登录」「启用」「删除」、Antigravity「Antigravity 账号名称 + 保存当前 agy 登录」「启用」「删除」，以及切换受影响运行时的「确认切换 / 取消」；效果：调用 `/api/assistant-accounts` 对应动作并派发 `assistant-account-changed`；隐性规则：每 30 秒及窗口聚焦自动轮询，非 Windows 平台禁用 Antigravity 凭据槽保存。
- **SETTINGS-04.04 DeepSeek 计费平台档案管理**：入口：「DeepSeek」区块内已保存档案的「启用」「删除」、切换受影响运行时的「确认切换 / 取消」、以及新增表单（平台名称、平台、接口地址、默认模型、API 密钥、「保存平台档案」）；效果：调用 `/api/endpoint-profiles` 查询余额、保存（DPAPI 密封密钥）、切换或删除；隐性规则：未接入本机执行的平台标记为不可启用、仅查余额不参与派单。

### SETTINGS-05 · 助手：启用助手、本机探测与 MCP 连接/令牌管理
代码位置：`src/components/AssistantConnections.tsx`

- **SETTINGS-05.01 探测与保存启用助手**：入口：「设置 → 助手」标签页「检测本机助手」按钮、4 个助手复选框与「保存启用助手」按钮；效果：探测调 `POST /api/setup/detect-agents` 并自动勾选已安装助手，保存调 `POST /api/setup/ai`（`preserve_routes: true`）；隐性规则：无。
- **SETTINGS-05.02 MCP 连接配置与长期令牌管理**：入口：各助手卡片右侧「安装/更新」「移除」「撤销令牌」「重新生成令牌」「移除旧条目」按钮及展开的「确认修改 / 取消」确认组；效果：调 `POST /api/assistant-connections`；隐性规则：除「撤销令牌」直接执行外，其余改动配置文件操作均需内联二次确认。

### SETTINGS-06 · 派单偏好：规则增删改与旧记忆只读折叠区
代码位置：`src/components/DispatchPreferences.tsx`

- **SETTINGS-06.01 旧记忆只读查看与忽略**：入口：「设置 → 派单偏好」标签页顶部「旧记忆（只读，可复制）」`<details>` 折叠区与「已处理，不再显示」按钮；效果：展示旧 `memory.md` 只读文本，点击按钮调 `POST /api/setup/dismiss-legacy-memory` 隐藏；隐性规则：仅存在未忽略内容时显示。
- **SETTINGS-06.02 编辑、启停、删除与新增派单偏好**：入口：偏好卡片「启用」开关、「偏好范围」与子值选择器、「默认交给」下拉框、「偏好内容」文本框、「保存修改」「删除」按钮，及底部「新增偏好」表单「添加偏好」按钮；效果：调用 `POST /api/dispatch-preferences`（`create`/`update`/`delete`）；隐性规则：已有偏好卡片中「默认交给」使用「默认交给：不指定」（新增表单对应「不指定」）表示不自动预选助手，内容与默认交给不可同时为空，非全局范围必须选子值，未修改时禁用「保存修改」。

### SETTINGS-07 · 身份档案：编辑与保存个人身份描述
代码位置：`src/components/IdentityProfile.tsx`

- **SETTINGS-07.01 编辑与保存身份档案**：入口：「设置 → 身份档案」标签页「身份档案」文本框、「保存档案」按钮、出错时「放弃修改并重新读取」或「重试」按钮；效果：读写 `/api/identity-profile`（带 `expected_revision` 乐观锁），并监听 `identity-profile-changed` 自动刷新无改动草稿；隐性规则：按 Unicode 码点限 500 字，超限禁用保存并显示红色警示。

### SETTINGS-08 · 时区与更新：时区设置、简报定时与软件更新
代码位置：`src/components/SettingsPanels.tsx`、`src/components/UpdatePanel.tsx`

- **SETTINGS-08.01 时区与每日简报定时设置**：入口：「设置 → 时区与更新」标签页「时区」下拉框与「保存时区」按钮、「简报生成」下拉框、「每日生成时间」`TimePicker` 与「保存简报设置」按钮；效果：分别调 `POST /api/setup/timezone` 与 `POST /api/setup/brief`；隐性规则：无。
- **SETTINGS-08.02 软件检查更新与下载校验**：入口：「软件更新」区块「检查更新」按钮与有新版本后出现的「下载并校验」按钮；效果：调 `POST /api/update` 检查或下载校验更新包；隐性规则：校验完成提示重启工作台以备份并应用更新。

### SETTINGS-09 · 旧数据迁移与移除旧 Google 授权
代码位置：`src/components/SettingsPanels.tsx`

- **SETTINGS-09.01 移除旧 Google 授权**：入口：「设置 → 旧数据迁移」标签页「移除已保存的 Google 授权」→「确认移除 / 取消」；效果：调 `POST /api/setup/remove-google-credential`；隐性规则：仅 `setup.keys` 含 `google:bundle` 时显示，需二次确认。
- **SETTINGS-09.02 执行旧版数据无损迁移**：入口：「旧数据迁移」标签页「确认迁移」按钮；效果：调 `POST /api/migration/legacy`（`dry_run: false`）执行迁移并展示结果；隐性规则：仅 `googleCredentialPresent || hasMigration` 时显示该标签页。

### SETTINGS-10 · 诊断：按派单号或采集轮次号查询事件流
代码位置：`src/components/DiagnosticsPanel.tsx`

- **SETTINGS-10.01 查询派单或采集事件流**：入口：「设置 → 诊断」标签页「记录类型」下拉框（派单/微信采集）、「派单编号 / 采集轮次编号」输入框、「查询」按钮及每条事件的「查看详情」`<details>` 折叠区；效果：调 `GET /api/diagnostics?kind=...&id=...` 展示摘要与事件时间线；隐性规则：切换类型时清空输入与结果，编号上限 128 字符。

---

## 疑点（代码观察记录，只记录不修）

1. **日程编辑弹窗的「已完成」与重复待办处理不一致**：`CalendarEntryDialog.tsx` 中，非重复待办提供「已完成」复选框；但重复待办隐藏该复选框，仅当用户从日历网格具体某次发生点开（带 `occurrence_date`）时，顶部才出现「完成本次 / 撤销本次完成」按钮。若用户从行动卡「关联日程」或收件箱「查看结果」跳转定位打开重复待办（`openSeries` 未传 `instance`），`occurrenceDay` 为空，弹窗内没有任何方式标记某次完成，且顶部提示「保存将更新整个重复系列」。此外，`CalendarWeek.tsx` 的「逾期的待办」列表显式排除了所有重复待办（`!entry.recurrence`），导致已过期的重复待办不会出现在逾期区。
2. **两套「新建日程」表单与接口并存**：从看板页头「新建 → 日程与待办」进入的是 `BoardForms.tsx` 中的 `ScheduleForm`，调用旧接口 `POST /api/local-schedules/upsert`，使用自定义 `DatePicker`/`TimePicker` 且不支持重复规则和关联行动卡；从日历页头「新建日程」进入的是 `CalendarEntryDialog.tsx`，调用新接口 `POST /api/store/calendar-entries`（`op: "create"`），使用原生 `<Input type="date/datetime-local">` 且支持重复规则和关联行动卡。两处入口的字段能力、表单校验和接口路径不一致。
3. **卡片详情页与派单草稿的目标/完成标准状态分离**：`CardWorkspace.tsx` 将「目标」「完成标准」编辑保存在组件局部 `edited` 状态，而 `Dispatch.tsx` 在生成提示词后于 `dispatchDraft`（`localStorage`）中独立维护 `goal` 与 `completionCriteria`，直到用户点击「发给助手 / 发送到 Orca」时才比对并写回卡片。若用户在派单面板修改了目标或完成标准但未点发送，卡片上方表单与派单面板草稿之间会出现状态不一致。
4. **看板残留未使用的日程排序状态**：`App.tsx` 仍从 `localStorage` 读写 `workbench.view.schedule`（`ordering`）并传给 `Board`，`BoardDrag.tsx` 也保留了 `"schedule"` 分区类型，但 `Board.tsx` 已不再渲染独立的日程分区，`ordering` 参数在 `Board` 内实际未被使用。
5. **看板与卡片详情页「置顶」满额提示不一致**：在看板点击置顶第 4 张卡时，`App.tsx` 的 `pinCard` 会弹出红色 Toast「此刻聚焦最多置顶 3 张卡片，请先取消一张」；而在 `CardWorkspace.tsx` 中，已满 3 张时「置顶焦点」开关直接被禁用并仅显示静态小字「最多置顶 3 张」。
6. **派单主按钮在未生成/条件变更时的隐式降级行为**：`Dispatch.tsx` 中，当提示词为空、无 `evidence` 或 `promptScope !== scopeKey` 时，点击主按钮「发给助手 / 发送到 Orca」不会真正发起派单，而是转而执行 `generate()` 生成提示词，但按钮文案本身未作区分提示。
7. **命令面板快捷按钮与当前页面语义不完全匹配**：`CommandPalette.tsx` 中的「起草身份档案」按钮仅判断 `view === "settings"`（无论当前在设置的哪个标签页都会显示）；「设置微信采集范围」按钮仅判断 `!cardId`（在日历、派单等非设置页面也会显示）。**已在新版导航框架修复（#142，见 `docs/ux/pages/shell.md`）。**
8. **全局快捷键 `Ctrl/⌘+K` 未屏蔽已打开的局部弹窗**：`App.tsx` 在 `window` 上全局监听 `Ctrl/⌘+K` 切换 `overlay` 为 `"palette"`，未判断当前是否有组件内弹窗（如 `CalendarEntryDialog`、`ScopeAssistant`、`CategoryDeleteDialog`）处于打开状态，触发时可能与局部弹窗叠层或覆盖当前 `overlay` 状态。**已在新版导航框架修复（#142）：已有弹窗或抽屉打开时不再叠出命令面板。**
9. **设置页「旧数据迁移」跳转按钮的条件不对称**：`SettingsPanels.tsx` 中，`HumanReport` 在检测微信采集工具未就绪时，仅在 `hasMigration` 为真时传入 `onGoLegacy` 显示「前往旧数据迁移」按钮；而「旧数据迁移」标签页本身在 `googleCredentialPresent || hasMigration` 时即显示。
10. **模型来源与派单「使用内置助手生成」的默认判定**：`ModelSettings.tsx` 允许将对话与后台模型来源设为「Claude Code 订阅」或「Codex 订阅」而不配置 API 服务；而 `Dispatch.tsx` 中「使用内置助手生成」开关的默认开启状态仍直接依赖 `overview.model_configured`。

---

## 附录：界面文案对照

下表基于对 `src/` 目录下全部 `.tsx` / `.ts` 文件（不含测试文件）的实际扫描结果整理，覆盖全部用户可见按钮、链接、标签页（`Tabs`/`TabsTrigger`）、菜单项、开关（`Switch`）、复选框（`Checkbox`）、下拉选项（`option`/`SelectItem`）、表单标签（`Field`/`Label`/`label`）、折叠摘要（`summary`）及 `aria-label` 与原子功能编号的映射关系。

| 文件 | 类型 | 界面文案 / aria-label | 对应原子编号 | 未对应原因（如有） |
| :--- | :--- | :--- | :--- | :--- |
| `src/App.tsx` | 链接 | 个人工作台 | `SHELL-01.01` | — |
| `src/App.tsx` | 导航容器 | `aria-label="工作台区域"` | — | 无障碍导航区域容器标签 |
| `src/App.tsx` | 链接 | 看板 / 日历 / 收件箱 / 派单 / 设置 | `SHELL-01.02` | — |
| `src/App.tsx` | 角标 | `overview.candidate_count` | `SHELL-01.03` | — |
| `src/App.tsx` | 链接 | 返回看板 | `SHELL-02.01` | — |
| `src/App.tsx` | 按钮 | `每日简报`（aria-label） | `SHELL-03.01` | — |
| `src/App.tsx` | 按钮 | `命令面板`（aria-label / Tooltip `命令面板 (Ctrl+K)`） | `SHELL-04.01` | — |
| `src/App.tsx` | 按钮 | 重新连接 | `SHELL-06.01` | — |
| `src/App.tsx` | 输入框 | `aria-label="搜索行动卡"` | `BOARD-02.01` | — |
| `src/App.tsx` | 下拉框/选项 | `aria-label="行动卡状态"` / 全部状态 / `{label}` | `BOARD-02.02` | — |
| `src/App.tsx` | 按钮 | 新建 | `BOARD-03.01` | — |
| `src/App.tsx` | 导航容器 | `aria-label="卡片分类"` | — | 无障碍筛选导航容器标签 |
| `src/App.tsx` | 按钮 | 全部 / `{item.name}` / 未分类 / 已完成 | `BOARD-01.01` | — |
| `src/App.tsx` | 按钮 | 分类 | `BOARD-04.01` | — |
| `src/App.tsx` | 按钮 | 新建日程 | `CAL-06.01` | — |
| `src/App.tsx` | 区块 | `aria-label="候选卡"` / `aria-label="智能导入"` / `aria-label="设置"` | — | 无障碍区域容器标签 |
| `src/components/ui/dialog.tsx` | 按钮 | `aria-label="关闭"` | `SHELL-02.02` | — |
| `src/components/ui/toast.tsx` | 按钮 | `aria-label="关闭提示"` | `SHELL-02.03` | — |
| `src/components/ui/tabs.tsx` | 标签容器 | `aria-label="切换内容"`（默认） | — | 无障碍标签页容器默认标签 |
| `src/components/ui/datetime.tsx` | 按钮/选择 | `上个月` / `下个月` / `今天` / `清除` / `小时` / `分钟` / `{h} 时` / `{m} 分` | `BOARD-03.03`、`SETTINGS-01.01`、`SETTINGS-08.01` | — |
| `src/components/AssistantPanels.tsx` | 按钮 | 手动刷新 / 正在生成 | `SHELL-03.02` | — |
| `src/components/CommandPalette.tsx` | 按钮 | 起草身份档案 | `SHELL-04.04` | — |
| `src/components/CommandPalette.tsx` | 按钮 | 清空对话 | `SHELL-04.03` | — |
| `src/components/CommandPalette.tsx` | 区块/按钮 | `aria-label="派单副驾驶"` / 派单这张卡 / 总结最近派单 | `SHELL-04.04` | — |
| `src/components/CommandPalette.tsx` | 按钮 | 设置微信采集范围 | `SHELL-04.04` | — |
| `src/components/CommandPalette.tsx` | 区域/文本框 | `aria-label="对话"` / `aria-label="消息"` | `SHELL-04.02` | — |
| `src/components/CommandPalette.tsx` | 按钮 | 发送 | `SHELL-04.02` | — |
| `src/components/ProposalCard.tsx` | 区块 | `aria-label="提议：..."` | — | 无障碍提议卡片容器标签 |
| `src/components/ProposalCard.tsx` | 折叠区 | 查看将发出的提示词 / `aria-label="派单提示词预览"` | `SHELL-04.05`、`INBOX-04.01` | — |
| `src/components/ProposalCard.tsx` | 按钮 | 不要 / 修改 / 应用修改 / 应用 / 应用整组规则 | `SHELL-04.05`、`INBOX-04.01` | — |
| `src/components/DispatchCopilot.tsx` | 区块/文本框/按钮 | `Orca 派单的提问` / `回答 Orca 助手的提问` / 转达给助手 | `SHELL-04.06` | — |
| `src/components/DispatchCopilot.tsx` | 区块/文本框/按钮 | `派单进展` / `派单结果` / `回答助手的提问` / 送达助手 / `退回原因` / 退回 / 确认 | `SHELL-04.07` | — |
| `src/components/SetupWizard.tsx` | 列表 | `aria-label="配置步骤"` | — | 无障碍进度步骤容器标签 |
| `src/components/SetupWizard.tsx` | 按钮 | 跳过，直接使用 / 开始配置 | `SHELL-05.02` | — |
| `src/components/SetupWizard.tsx` | 单选/下拉/折叠/按钮 | 仅手动触发 / 每 N 小时采集一次 / 每天 ... 采集 / `aria-label="采集频率"` / 上一步 / 下一步，连接 AI | `SHELL-05.03` | — |
| `src/components/SetupWizard.tsx` | 折叠区/按钮 | 配置内置模型（可稍后在设置中填写） / 下一步，设置日程 | `SHELL-05.04` | — |
| `src/components/SetupWizard.tsx` | 按钮 | 下一步 / 稍后添加 / 新建日程 / 新建行动卡 | `SHELL-05.05` | — |
| `src/components/Board.tsx` | 按钮 | `aria-label="标记完成 ..."` | `BOARD-06.01` | — |
| `src/components/Board.tsx` | 按钮 | `aria-label="取消置顶 ..."`（已置顶） | `BOARD-05.02` | — |
| `src/components/Board.tsx` | 按钮 | 派单 | `BOARD-05.04` | — |
| `src/components/Board.tsx` | 按钮 | 新建（空状态） | `BOARD-03.01` | — |
| `src/components/Board.tsx` | 按钮 | `aria-label="置顶 ..."` | `BOARD-05.01` | — |
| `src/components/Board.tsx` | 按钮 | 展开 | `BOARD-06.03` | — |
| `src/components/BoardForms.tsx` | 标签页 | 行动卡 / 日程与待办 | `BOARD-03.01` | — |
| `src/components/BoardForms.tsx` | 表单/选项/按钮 | 行动卡标题 / 分类 / 状态 / 目标 / 未分类 / 新建行动卡 / 创建中… | `BOARD-03.02` | — |
| `src/components/BoardForms.tsx` | 表单/选项/按钮 | 事项名称 / 类型（活动 / 待办）/ 分类（未分类）/ 日期类型（指定时间 / 全天）/ 开始时间 / 截止日期 / 结束时间 / 地点 / 备注 / `aria-label="清除时间"` / 创建日程 / 保存中… | `BOARD-03.03` | — |
| `src/components/BoardForms.tsx` | 表单/选项/按钮 | 添加分类 / 分类名称 / 选择图标 / 分类颜色 / 图标选择按钮（`item.label`）/ 颜色选择按钮（`item.label`）/ 保存分类 / 添加分类 / 删除分类 | `BOARD-04.01`、`BOARD-04.02` | — |
| `src/components/CategoryDeleteDialog.tsx` | 单选组/按钮 | `aria-label="删除方式"` / 只删除分类 / 同时删除其下日程 / 取消 / 删除分类 / 删除分类和日程 | `BOARD-04.02`、`CAL-02.03` | — |
| `src/components/CardWorkspace.tsx` | 区块/表单 | `aria-label="行动卡编排"` / `aria-label="记录进展"` / 记录 | `CARD-01.01`、`CARD-02.01` | — |
| `src/components/CardWorkspace.tsx` | 标签页 | 行动图 / 工作区 | `CARD-05.01` | — |
| `src/components/CardWorkspace.tsx` | 按钮 | 选择工作区 / 选择中… / 打开工作区 | `CARD-05.02` | — |
| `src/components/CardWorkspace.tsx` | 按钮 | 打开派单工作台 | `CARD-05.03` | — |
| `src/components/CardWorkspace.tsx` | 按钮/开关 | 进展记录 N 条 / 参考原件 N 份 / 动态 / 置顶焦点 | `CARD-06.01`、`CARD-06.02`、`CARD-06.03`、`CARD-07.01` | — |
| `src/components/CardWorkspace.tsx` | 按钮/输入框 | 上传附件 / 选择本地原件 / `选择上传附件` / `本地附件路径` / 绑定本地文件 / `{path}` | `CARD-06.03` | — |
| `src/components/CardWorkspace.tsx` | 按钮/输入框 | 从微信原件中选择 / `搜索微信原件` / 取消 / 加入本卡 | `CARD-06.04` | — |
| `src/components/CardWorkspace.tsx` | 按钮 | 删除行动卡 / 取消 / 确认删除 | `CARD-07.03` | — |
| `src/components/CardWorkspace.tsx` | 按钮 | 保存修改 / 保存中… | `CARD-01.02` | — |
| `src/components/CardWorkspace.tsx` | 按钮 | 标记完成 / 恢复进行中 | `CARD-07.02` | — |
| `src/components/CalendarCardLinks.tsx` | 区块/按钮 | `aria-label="关联日程"` / 关联日程条目按钮 | `CARD-03.01` | — |
| `src/components/CardActivity.tsx` | 区块 | `aria-label="卡片动态"` | `CARD-06.02` | — |
| `src/components/ActionGraph.tsx` | 按钮 | 新建步骤 | `CARD-04.01` | — |
| `src/components/ActionGraph.tsx` | 按钮 | 选定助手步骤 | `CARD-04.02` | — |
| `src/components/ActionGraph.tsx` | 按钮 | 自动排版 | `CARD-04.03` | — |
| `src/components/ActionGraph.tsx` | 按钮 | 仅派发选定步骤 | `CARD-04.04` | — |
| `src/components/ActionGraph.tsx` | 节点按钮 | 步骤节点卡片（点击/框选/拖动） | `CARD-04.05`、`CARD-04.06` | — |
| `src/components/ActionGraph.tsx` | 端口 | 4 个连线端口圆点（`data-port`） | `CARD-04.07` | — |
| `src/components/ActionGraph.tsx` | 按钮 | 取消选择 / 删除连线 | `CARD-04.08` | — |
| `src/components/ActionGraph.tsx` | 表单/选项/按钮 | `步骤内容` / `步骤负责人`（人负责 / 助手负责）/ `步骤状态` / `负责助手`（选择助手 / `{step.agents[0]} · 原指派` / `{agent.name}`）/ `阻塞原因` / 连线 / `删除步骤` | `CARD-04.07`、`CARD-04.09` | — |
| `src/components/Dispatch.tsx` | 区块/摘要 | `aria-label="派单工作区"` / 选择执行助手 / 已选 N 位助手 | `DISPATCH-01.01` | — |
| `src/components/Dispatch.tsx` | 下拉/复选/选项 | `派单通道`（内置执行器 / 发送到 Orca）/ `Orca 工作区` / `Orca 首发助手`（选择 Orca 首发助手）/ 发送后聚焦到 Orca | `DISPATCH-01.02` | — |
| `src/components/Dispatch.tsx` | 下拉框/选项 | `${target.name} 模型`（使用助手默认模型 / `{model}（不可用）`）/ `${target.name} 推理强度`（默认强度 / `{effort}（不可用）`） | `DISPATCH-01.03` | — |
| `src/components/Dispatch.tsx` | 下拉框 | `aria-label="主导助手"` | `DISPATCH-01.04` | — |
| `src/components/Dispatch.tsx` | 开关 | 先出方案 / 隔离工作区 / 使用内置助手生成 | `DISPATCH-01.05` | — |
| `src/components/Dispatch.tsx` | 按钮/表单 | 目标 / 完成标准 / 补充交付要求 / 派单提示词 / 生成指令 / 重新生成 / 生成中… / 取消生成 | `DISPATCH-02.02`、`DISPATCH-02.03` | — |
| `src/components/Dispatch.tsx` | 按钮 | `取消关联 ${name}` / `{name} ×` / `aria-label="已手选 Skills"` | `DISPATCH-02.01` | — |
| `src/components/Dispatch.tsx` | 按钮 | 发给助手 / 发送到 Orca / 发送中… | `DISPATCH-03.01` | — |
| `src/components/DispatchSkillField.tsx` | 列表 | `aria-label="本地 Skills"` | `DISPATCH-02.01` | — |
| `src/components/DispatchHistory.tsx` | 区块/按钮 | `aria-label="派单历史"` / 派单历史 / 刷新历史 | `DISPATCH-04.01` | — |
| `src/components/DispatchHistory.tsx` | 按钮/文本区 | 查看派单日志 / 收起派单日志 / 刷新状态 / 结束 Orca 派单 / `派单结论` / `派单生成稿` / `派单终稿` | `DISPATCH-04.02` | — |
| `src/components/DispatchDesk.tsx` | 区块/按钮 | `aria-label="派单工作台"` / 回行动卡派单 | `DISPATCH-05.01` | — |
| `src/components/DispatchDesk.tsx` | 侧栏/按钮 | `aria-label="工作区列表"` / 卡片展开按钮 / 运行条目按钮 | `DISPATCH-05.02` | — |
| `src/components/DispatchDesk.tsx` | 按钮 | 已归档工作区 / 返回工作区 | `DISPATCH-05.03` | — |
| `src/components/RunTimeline.tsx` | 区块/按钮 | `aria-label="... 运行时间线"` / 中断 / 取消排队 / 继续 / 恢复会话 / 再来一轮 | `DISPATCH-05.04` | — |
| `src/components/RunTimeline.tsx` | 折叠/按钮 | 展开提示词 / 思考 / 输出 / 查看分工时间线 / 回到主导助手的时间线 / `事件时间线` | `DISPATCH-05.05` | — |
| `src/components/RunTimeline.tsx` | 表单/按钮 | `aria-label="追加一句话"` / 发送 | `DISPATCH-05.06` | — |
| `src/components/CalendarWeek.tsx` | 区域/按钮 | `日历视图` / 日 / 周 / 月 / 今天 / 上一天(周/月) / 下一天(周/月) / 重试 | `CAL-01.01`、`CAL-01.02` | — |
| `src/components/CalendarWeek.tsx` | 导航/复选/按钮 | `日历导航` / `日历分类` / 分类复选框 / `删除分类 ...` | `CAL-02.02`、`CAL-02.03` | — |
| `src/components/CalendarWeek.tsx` | 区块 | `逾期的待办` / `无截止日期的待办` | `CAL-05.01` | — |
| `src/components/CalendarMini.tsx` | 组/按钮 | `迷你月历` / 上个月 / 下个月 / `跳转到...` | `CAL-02.01` | — |
| `src/components/CalendarTimeGrid.tsx` | 网格/按钮/线 | 每日(周)日程网格 / 日程条目按钮 / `当前时间 ...` | `CAL-03.01`、`CAL-03.02`、`CAL-03.03` | — |
| `src/components/CalendarMonth.tsx` | 网格/按钮 | `每月日程网格` / `查看...` / 还有 N 项 | `CAL-04.01` | — |
| `src/components/CalendarEntryDialog.tsx` | 表单/选项/按钮 | 名称 / 类型（活动 / 待办）/ 分类（未分类 / 原分类已移除）/ 全天 / 开始日期 / 开始时间 / 最后一天（可选）/ 结束时间（可选）/ 地点 / 截止日期 / 截止日期（可选）/ 截止时间（可选）/ `开始常用时间` / `结束常用时间` / `截止常用时间` / `+30 分钟` / `+1 小时` / `+2 小时` / 已完成 / 备注 / 保存 / 取消 | `CAL-06.02` | — |
| `src/components/CalendarEntryDialog.tsx` | 表单/选项/按钮 | 重复（不重复 / 每天 / 每周 / 每月）/ `每周重复日期` / 每月几日 / 重复结束日期（可选）/ 完成本次 / 撤销本次完成 | `CAL-06.03` | — |
| `src/components/CalendarEntryDialog.tsx` | 表单/选项/按钮 | `关联行动卡`（不关联 / 原行动卡已删除）/ 设为行动卡 / 查看行动卡 | `CAL-06.04` | — |
| `src/components/CalendarEntryDialog.tsx` | 按钮 | 删除 / 返回 / 确认删除 | `CAL-06.05` | — |
| `src/components/InboxQueue.tsx` | 标签页/按钮 | `收件箱状态`（待处理/已处理）/ `条目类型`（全部 + 各类型） | `INBOX-01.01` | — |
| `src/components/InboxQueue.tsx` | 复选/按钮 | `批量处理` / 全选 / 确认所选 / 忽略所选 | `INBOX-01.02` | — |
| `src/components/InboxQueue.tsx` | 复选/按钮 | `批量确认新会话` / 全选新会话 / 批量三态按钮 | `INBOX-01.03` | — |
| `src/components/InboxQueue.tsx` | 表单/选项/按钮 | 原文 / 附件 / `落地方式`（请选择）/ `目标行动卡`（选择行动卡）/ `追加的进展` / 标题 / 分类（不设分类）/ 日程类型（活动 / 待办）/ 地点 / 来源消息 / 编辑 / 收起 / `忽略原因（可选）` / 忽略 / 确认 / 恢复待处理 / 查看结果 | `INBOX-02.01`、`INBOX-02.02` | — |
| `src/components/InboxQueue.tsx` | 区块/按钮 | `拟变更内容` / 卡片名按钮 / `退回原因` / 退回 / 取消退回 / 确认退回 / 确认：应用到行动卡 | `INBOX-03.01` | — |
| `src/components/InboxQueue.tsx` | 区块/按钮 | `派单回顾`（开始回顾）/ `学习回顾`（开始分析）/ `派单偏好建议`（不要/修改/采用） | `INBOX-04.03`、`INBOX-04.04` | — |
| `src/components/InboxQueue.tsx` | 按钮/区块 | 单会话三态按钮 / `新会话补分析`（开始补分析/重试补分析/收起） | `INBOX-05.01`、`INBOX-05.02` | — |
| `src/components/LearningSuggestion.tsx` | 区块/按钮 | `学习建议：...` / `依据` / 内容 / 会话名称 / 你的角色 / 匹配内容 / 范围 / 处理方式 / 不要 / 修改 / 收起 / 采用 / 采用修改后的内容 | `INBOX-04.02` | — |
| `src/components/ImportPanel.tsx` | 标签页/按钮 | 文本提案 / 微信采集 / `待解析文本` / 解析提案 | `INBOX-06.01` | — |
| `src/components/ImportPanel.tsx` | 区块/按钮 | `微信采集前置条件` / 前往安装采集工具 / 前往检测采集工具 / 前往设置 | `INBOX-07.01` | — |
| `src/components/ImportPanel.tsx` | 区块/按钮 | `当前水位线` / 本次采集保留当前水位线 / 撤销最近一次推进 / 确认撤销推进 / 取消 | `INBOX-07.02` | — |
| `src/components/ImportPanel.tsx` | 按钮/折叠 | 采集增量消息 / 轮次详情 `<summary>` | `INBOX-07.03` | — |
| `src/components/ImportPanel.tsx` | 按钮 | 查看近期归档 / 查看分析结果 / 分析 / 分析本轮提案 | `INBOX-07.04` | — |
| `src/components/ImportPanel.tsx` | 区块/按钮 | `确认发送范围` / 确认分析 / 取消 / 取消分析 | `INBOX-07.05` | — |
| `src/components/SettingsPanels.tsx` | 标签页 | 消息来源 / 模型 / 助手 / 派单偏好 / 身份档案 / 时区与更新 / 旧数据迁移 / 诊断 | `SETTINGS-01`..`SETTINGS-10` | — |
| `src/components/SettingsPanels.tsx` | 控件/选项/按钮 | 启用微信采集 / 采集调度方式（仅手动触发 / 按固定间隔 / 每日定点采集）/ 间隔小时数（每 N 小时）/ 添加时间点 / `移除时间点` / 保存消息来源 | `SETTINGS-01.01` | — |
| `src/components/SettingsPanels.tsx` | 按钮 | 检测采集工具 / 前往旧数据迁移 | `SETTINGS-01.02` | — |
| `src/components/SettingsPanels.tsx` | 控件/选项/按钮 | 时区（自动跟随浏览器时区等）/ 保存时区 / 简报生成（每日定时 / 微信采集后 / 关闭定时生成）/ `每日生成时间` / 保存简报设置 | `SETTINGS-08.01` | — |
| `src/components/SettingsPanels.tsx` | 区块/按钮 | `已保存的 Google 授权` / 移除已保存的 Google 授权 / `确认移除 Google 授权` / 确认移除 / 取消 | `SETTINGS-09.01` | — |
| `src/components/SettingsPanels.tsx` | 按钮 | 确认迁移 | `SETTINGS-09.02` | — |
| `src/components/SetupControls.tsx` | 按钮 | 检测本机助手 / 添加任务类别 / `删除任务类别` | `SHELL-05.04` | — |
| `src/components/SetupControls.tsx` | 按钮 | 一键安装采集工具 | `SHELL-05.03`、`SETTINGS-01.02` | — |
| `src/components/SetupControls.tsx` | 按钮/表单 | 硅基流动 / 玻尔 / DeepSeek / OpenRouter / 测试并保存模型 | `SHELL-05.04`、`SETTINGS-04.02` | — |
| `src/components/WechatSessionRules.tsx` | 按钮 | 让助手帮我设置 / 撤销最近一次应用 | `SETTINGS-02.01` | — |
| `src/components/WechatSessionRules.tsx` | 按钮/开关 | 高级规则 / 包含群聊 / 包含私聊 | `SETTINGS-03.01` | — |
| `src/components/WechatSessionRules.tsx` | 按钮/下拉 | 管理规则（N）/ 新增规则 / `匹配方式` / `作用范围` / `匹配内容` / `状态` / `删除规则` / 保存规则 | `SETTINGS-03.02` | — |
| `src/components/WechatSessionRules.tsx` | 按钮/筛选 | 读取近期微信会话 / `按状态筛选会话` / 搜索会话 / 行内状态下拉 / 移除 | `SETTINGS-03.03` | — |
| `src/components/ScopeAssistant.tsx` | 按钮/列表 | 开始只读扫描 / 取消 / `将发送的会话` / 关闭 / 同意并发送 / 不发送，退出 / 确认并保存身份 / 退出，不保存 / 重试生成看板 | `SETTINGS-02.02` | — |
| `src/components/ScopeAssistant.tsx` | 区块/按钮 | `屏蔽关键词建议` / 接受并移到不采集 / 应用 / 取消，不写入 / 完成 | `SETTINGS-02.03` | — |
| `src/components/ScopeBoard.tsx` | 输入/按钮 | `搜索会话` / 清除选择 / `全选「...」里显示的会话` / `移除 ...` | `SETTINGS-02.03` | — |
| `src/components/ModelSettings.tsx` | 区块/选项/按钮 | `模型来源` / `对话` / `后台工作`（API 服务 / Claude Code 订阅 / Codex 订阅 / `Antigravity 订阅 · 暂不可用` / 跟随对话）/ 保存模型来源 | `SETTINGS-04.01` | — |
| `src/components/AssistantAccounts.tsx` | 区块/表单/按钮 | `助手账号与额度` / 刷新额度 / `Codex 账号名称` / 添加账号并登录 / 登录 / 启用 / 删除 / `Antigravity 账号名称` / 保存当前 agy 登录 / `确认切换 ... 账号` / 确认切换 / 取消 | `SETTINGS-04.03` | — |
| `src/components/EndpointProfiles.tsx` | 表单/按钮 | 启用 / 删除 / `确认切换 DeepSeek 平台` / 确认切换 / 取消 / `平台名称` / `平台` / `接口地址` / `默认模型` / `API 密钥` / 保存平台档案 | `SETTINGS-04.04` | — |
| `src/components/AssistantConnections.tsx` | 按钮/复选 | 检测本机助手 / 保存启用助手 / 助手复选框 | `SETTINGS-05.01` | — |
| `src/components/AssistantConnections.tsx` | 按钮/确认 | 安装 / 更新 / 移除 / 撤销令牌 / 重新生成令牌 / 移除旧条目 / `确认修改 ... 的配置` / 确认修改 / 取消 | `SETTINGS-05.02` | — |
| `src/components/DispatchPreferences.tsx` | 折叠/按钮 | 旧记忆（只读，可复制）/ `旧记忆内容` / 已处理，不再显示 | `SETTINGS-06.01` | — |
| `src/components/DispatchPreferences.tsx` | 表单/选项/按钮 | 启用 / `偏好范围`（请选择）/ `默认交给`（默认交给：不指定）/ `偏好内容` / 保存修改 / 删除 / `新增派单偏好` / 范围 / `默认交给（可选）`/`新偏好默认交给`（不指定）/ `内容（可选）`/`新偏好内容` / 添加偏好 | `SETTINGS-06.02` | — |
| `src/components/IdentityProfile.tsx` | 表单/按钮 | `aria-label="身份档案"` / 保存档案 / 放弃修改并重新读取 / 重试 | `SETTINGS-07.01` | — |
| `src/components/UpdatePanel.tsx` | 按钮 | 检查更新 / 下载并校验 | `SETTINGS-08.02` | — |
| `src/components/DiagnosticsPanel.tsx` | 表单/选项/折叠 | `诊断` / `记录类型`（派单 / 微信采集）/ 查询 / `查询结果` / 查看详情 | `SETTINGS-10.01` | — |
