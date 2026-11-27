# Phase 1-B：每日简报（双轨分离）与 Google 日历高自治 SOP

> **执行平台**：Antigravity（通过 `/automation` 或 `/schedule` 每日 **09:00** 串行触发，不放在 Gemini 网页端）  
> **数据底座**：Google Drive（`kejpzi0506@gmail.com`）+ Google 日历（`gaozikai0506@gmail.com`）  
> **核心理念**：彻底拆开「**给人看（1 屏 30 秒高密度行动卡）**」与「**给 Agent 看（全量证据链与共享进度）**」；严禁把 Boss 已知或已闭环的琐事塞进人看版。

---

## 一、运行频率与串口采集

- **触发时机**：每日一次，**09:00**（标称窗口：前一日 `09:00` ~ 当日 `09:00`）。
- **Step 1（串行前置）**：运行独立采集上传脚本：
  ```powershell
  & "C:/Users/gzk16/.workbuddy/binaries/python/envs/wechat/Scripts/python.exe" "e:\Kezi\9-vibecoding\谷歌个人工作台\scripts\wechat_collector.py"
  ```
  - 按 `02_inbox/wechat/_watermark.json` 自动计算窗口（关机/休眠错过时自动补扫，上限 7 天）。
  - 拉取两层会话（18 主监控会话 + 窗口内全部活跃非公众号私聊，不设人数上限、不脱敏），自动分流 `isolated_sessions`（如「照晴宝宝」）。
  - 主归档 `YYYY-MM-DD_HHMM_wechat_raw.md` 上传至 Drive `02_inbox/wechat/`（Folder ID `1T-IHRFY3FyK4PKJMqfZjayy6djoRsLyD`）；分流会话上传至 `02_inbox/wechat/zhaoqing/`（Folder ID `1ELZgqcAJXwwh8nvY7YyD-rBhYPFQHqbC`）。
  - 同时自动提取非对象会话中 **小于 2MB 的办公/文本文件**（`.docx`/`.xlsx`/`.pptx`/`.pdf`/`.md`/`.txt`/`.csv`/`.json`），按日期去重上传至 `02_inbox/attachments/YYYY-MM-DD/`（根目录 ID `1O-KOmp38RwsIT41FwDB73YopffiTHV8J`），并生成正文预提取索引 `YYYY-MM-DD_HHMM_attachments.md`。

> **隔离硬规则（每日简报禁止读取对象私聊）**：  
> 日常产出每日简报时，**只读取 `02_inbox/wechat/` 根目录下的 `*_wechat_raw.md` 与 `*_attachments.md`，严禁读取 `02_inbox/wechat/zhaoqing/` 子目录**；仅当 Boss 明确指令某 Agent 处理对象相关事务时才按需读取。

---

## 二、读取上下文（Drive + 七分类日历 + Google Tasks）

1. **读取 Google Drive**：
   - `00_profile/USER_PROFILE.md`（ID `1a8bhDh3ok2P1D65nLR9lgW0f-f4tydaF`）
   - `01_state/ACTIVE_PROJECTS.json`（ID `1Zo9TCkGTQIR7Bzr4Ei5KpMGmhCjhgv-y`）
   - `02_inbox/wechat/` 根目录最新 `*_wechat_raw.md` 及同窗口 `*_attachments.md`（如有）
2. **读取 Google Tasks（账号 `gaozikai0506@gmail.com`，覆盖所有未完成任务）**：
   ```powershell
   & "C:/Users/gzk16/.workbuddy/binaries/python/envs/wechat/Scripts/python.exe" "e:\Kezi\9-vibecoding\谷歌个人工作台\scripts\gtasks_cli.py" upcoming --days 7 --json
   ```
   - 将 **「逾期 + 今日 + 未来 48h 未完成 Tasks」** 与 Google Calendar 硬日程合并进人看版 `① 今日日程速览`，并避免重复建日历提醒。
2. **读取 Google 日历（账号 `gaozikai0506@gmail.com`，近 7 天日程，显式传带 `+08:00` 时区的 RFC3339 时间；Windows 版 CLI 不传 `--timezone Asia/Shanghai`）**：
   - `primary`: `gaozikai0506@gmail.com`
   - `科研工作`: `e713e968b2eb27bc37f9e3d36f69805b7428868e527b8ba5643b8353e9c108b7@group.calendar.google.com`
   - `实习工作`: `e708489ed4851bce33035fc8b58a2db2abcfe1cad4b546cf9a9966346a408cb2@group.calendar.google.com`
   - `新生辅导员工作`: `6e128d65c9d8576bc2c390c05c3900a105a94acb3f972b7c2d422b3f1265e4c1@group.calendar.google.com`
   - `兼职辅导员工作`: `a88ab2b9b773233805e8890ca7f707cfc0f02c466f589d47ba8e42b57f79bb97@group.calendar.google.com`
   - `学习备忘`: `6b57cc0a48065089b48aa4c567b5c80d8ab8df30d5ee6b446da86e66f48ae05a@group.calendar.google.com`
   - `党支部工作`: `bcd1d28d6cd08e6b4de24b6f4e6b435be8d032647e27123d73214de0d7806782@group.calendar.google.com`
   - `个人安排`: `e96cdb160ec1ade7f5db8f635c2c89710e4589c387aefd49a82231b43f6cff82@group.calendar.google.com`
   - `已完成`（归档只读参考）: `6d3c94131bbce16712ae71368ab36cc92e9e9aad754cef889c713a520a2adfbf@group.calendar.google.com`
   ```powershell
   gcalendar readonly events --cal "<CALENDAR_ID>" --start "<TODAY>T00:00:00+08:00" --end "<TODAY+7D>T23:59:59+08:00" --max 50 --json
   ```

---

## 三、双轨彻底分离产出规范

### 轨道 A：Agent 版（静默写 Drive，Boss 平时不看）
1. **文件位置**：`03_daily_briefs/YYYY-MM-DD_agent.md`（上传至 Drive Folder ID `18JhztkWUH1AumgSzv9QTkvqskpKDXtJn`）。
2. **内容要求**：
   - 全量跨会话事件脉络汇总（含已闭环、纯知会、各群最新进展）。
   - 完整原始证据锚点：`〔会话名 · 时间 · 发言人 · 原话片段〕`。
   - 本次 Google 日历与 `ACTIVE_PROJECTS` 的自动变更明细与幂等记录。
3. **共享进度原位更新**：
   - 同步更新 `01_state/ACTIVE_PROJECTS.md`（ID `1MF3TUkJz8cjCPFdfWEY8QRBPCr6birpz`）与 `ACTIVE_PROJECTS.json`（ID `1Zo9TCkGTQIR7Bzr4Ei5KpMGmhCjhgv-y`），使用 `gdrive mutate update` 原位覆盖（保持 ID 不变）。
   - 若微信或日历/Tasks 中冒出**全新事务**，以 `"status": "proposed"` 新增进 `ACTIVE_PROJECTS.json` 并填好 `"linked_keywords"`，以便 Web 工作台自动绑定左栏日程并在顶部提示 Boss 一键「纳管 / 忽略」。
   - 已彻底完结的事项及时标记 `done` 或 `archived`，防止上下文膨胀。

### 轨道 B：人看版（1 屏极简，直接呈现于 Antigravity + 存档 Drive）
1. **文件位置**：`03_daily_briefs/YYYY-MM-DD_human.md`（同时在 Antigravity 对话直接输出）。
2. **硬过滤门槛（以下内容严禁进人看版，全部静默进 Agent 版）**：
   - Boss 本人已经在微信里回复闭环的对话；
   - 纯知会、群内闲聊、无行动要求的转发公告；
   - Boss 已知且本窗口内没有任何实质新变化的旧进度。
3. **固定 5 小块（无内容的小块直接省略，总篇幅控制在 1 屏内）**：
   - **① 今日日程速览**：来自七分类日历，今日 + 48h 内硬节点（3~5 行，标出所属分类与时间）。
   - **② 今日行动建议**：结合日程空档与高优未闭环事务，给出 2~3 条最值得做的具体建议（每条 1 行）。
   - **③ 需你拍板 / 回复**：仅列尚未闭环且需要 Boss 决策、对外回复、批准删除手动重复日程的事项（每条 ≤ 2 行，带拟好草稿或选项）。
   - **④ 新增硬 DDL / 突发变动**：本次窗口刚冒出的新截止日、改期或改地点。
   - **⑤ 自动执行回执**：1 行概括本次静默新增/更新了哪几条日历或进度（改期/改地点高亮标出）。

---

## 四、Google 日历高自治 + 手动重复日程审批收敛

> **操作前置铁律**：任何写入/修改前，必先用 `gcalendar readonly events` 检查当日冲突。

### 1. 自动执行（直接落盘并在人看版「自动执行回执」高亮）
- **幂等追加备注**：对已有日程的 `description` 按日期幂等追加最新微信进展（避免重复追加）。
- **新建明确单人日程 / DDL**：时间明确、无受邀嘉宾（`guests`）的新增活动或硬截止日，直接建入对应的七分类日历（标题或备注标注 `[AI]`，方便区分手动与 AI 创建）。
- **自动更新改期 / 改地点**：微信群内明确通知的既定活动改期或改地点，直接更新对应日程并在回执中**高亮提示**。

### 2. 必须 Boss 拍板（严禁擅自执行）
- **任何删除操作**（`mutate delete` 无撤回，绝不静默删）。
- **任何带受邀嘉宾（`guests`）的日程**（防止误发邮件邀请）。
- **时间待定 / 多选一的候选日程**（如 11-28/29/30 候选会期）。
- **重复日程收敛规则**：若检测到 Boss 自己已手动在日历中创建了某任务的日程，**绝不擅自删除 Boss 建的旧条**；应生成规范版方案或标记差异，并在「需你拍板」里**建议 Boss 批准删除他手动建的旧日程、统一使用 AI 创建的规范日程**，以防 AI 理解偏差误删关键信息。

---

## 五、零打字「选择题签收」交互规则

- 每次呈现完「人看版」简报后，如果「需你拍板 / 回复」中有任何待确认事项（包括：**批准删除手动旧日程**、**确认外发回复草稿**、**多选一时间敲定**、**待确认日历变更**等）：
  - **严禁让 Boss 打字回复编号指令**；
  - 必须立即调用 `ask_question` 逐项（或按事项分组）发起**选择题**，把最稳妥的推荐选项放在第一位并加 `(Recommended)`，让 Boss 全程点击选项即可完成审批并由 Antigravity 立即执行。

---

## 六、v2 日历/Task 统一规范备注与无日程候选推荐

1. **统一四段式备注**：每日自动化在 Google 日历或 Google Tasks 新建/更新任何条目时，必须严格写入 `[背景] / [目标] / [进展] / [卡点]` 四段式结构，便于 Boss 拖入工作台时直接拆解成独立卡片并支持后续双向同步。
2. **禁止新建旧式总卡 & 禁止关键词字段**：严禁新建合并多件事的大杂烩总卡，严禁写入 `linked_keywords`。
3. **不在日历内的事务推荐**：对于确实不在 Google 日历中的长期重要事务，才以 `"status": "proposed"` 推荐进工作台，等待 Boss 点「纳管」；已有日历/Task 的具体事项交由 Boss 自己在左栏 14 天时间轴拖入工作台。

### Action graph synchronization

When a card has `action_graph`, keep it as the authoritative step model and submit canvas edits through `POST /api/projects/upsert` with `action: "update"`, the card `id`, and the complete `action_graph`. The API projects active nodes and blockers to `next_actions` and `blockers` before writing `ACTIVE_PROJECTS.json` / `ACTIVE_PROJECTS.md` and syncing bound Calendar or Tasks notes.

Legacy integrations may continue to submit `next_actions` and/or `blockers` without `action_graph`. The workbench reconciles those changes into the graph, preserving node positions, ownership, and relations while marking removed steps done and adding new steps. For direct JSON/Markdown edits in Drive, retain `action_graph` when possible; if an older script omits it, the Drive merge compares the legacy projection and reconciles detected changes into the local graph. A valid `nodes: []` is an intentional empty canvas and must not be replaced by legacy fields.

For a step-scoped dispatch, send `selected_node_ids` to `/api/llm/generate-prompt`. The server excludes the card goal, unselected steps, blockers, and all edges that touch unselected nodes from the LLM context.
