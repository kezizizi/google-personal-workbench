# 代码地图（CODEMAP）

给 worker 的开工前索引：先查本页定位文件，再动手，不要全仓乱搜。路径均相对仓库根；`scripts/check_codemap.py` 会逐条核对反引号里的路径是否真实存在。

通用安全规则：不碰真实 Data Dir 与端口 19065；测试只在 `WORKBENCH_MODE=test` 加全新 `WORKBENCH_DATA_DIR` 下跑；不删功能（每个 `data-feature` 都要保留）；详见 `AGENTS.md`、`DEVELOPMENT.md`。

## 1. 按页面

每页都有「旧版」与「新版」两套组件，由按页开关选择（见第 3 节）；新版组件文件名以 `Next` 开头，样式在 `src/styles/next-*.css`。后端路由全部登记在 `workbench/server.py` 的路由表里，各领域处理方法在 `workbench/*_routes.py`。

### SHELL 导航框架

- 新版：`src/components/NextShell.tsx`；旧版外壳在 `src/App.tsx` 内（`LegacyShell`）
- 外壳与路由：`src/App.tsx`、`src/lib/routes.ts`、`src/lib/overlays.ts`
- 样式：`src/styles/next-tokens.css`、`src/styles/next-ui.css`、`src/index.css`
- 相关 lib/hook：`src/hooks/useWorkbench.ts`、`src/lib/paletteContext.ts`
- 后端：`workbench/overview.py`（`/api/overview`）、`workbench/server.py`（`/ws/events` 实时同步）
- 测试：`src/lib/routes.test.mjs`、`src/lib/overlays.test.mjs`、`workbench/tests/next_shell_browser_test.py`、`workbench/tests/react_shell_browser_test.py`
- 决定文档：`docs/ux/pages/shell.md`

### BOARD 看板

- 新版：`src/components/NextBoard.tsx`、`src/components/NextBoardDialogs.tsx`、`src/components/NextBoardStatus.tsx`
- 旧版：`src/components/Board.tsx`、`src/components/BoardDrag.tsx`、`src/components/BoardForms.tsx`、`src/components/CategoryDeleteDialog.tsx`
- 样式：`src/styles/next-board.css`
- 相关 lib/hook：`src/lib/nextBoardHelpers.ts`、`src/lib/model.ts`
- 后端：`workbench/action_cards.py`、`workbench/overview.py`、`workbench/store_routes.py`（`/api/projects/upsert`、`/api/categories/upsert`、`/api/tasks/complete`）
- 测试：`src/lib/nextBoardHelpers.test.mjs`、`workbench/tests/next_board_browser_test.py`、`workbench/tests/category_delete_test.py`、`workbench/tests/category_delete_browser_test.py`
- 决定文档：`docs/ux/pages/board.md`

### CARD 行动卡

- 新版：`src/components/NextCardPage.tsx`、`src/components/NextActionGraph.tsx`；派单面板 `src/components/NextDispatchPanel.tsx`；运行时间线 `src/components/NextRunTimeline.tsx`
- 旧版：`src/components/CardWorkspace.tsx`、`src/components/ActionGraph.tsx`、`src/components/CardActivity.tsx`、`src/components/RunTimeline.tsx`、`src/components/CalendarCardLinks.tsx`
- 样式：`src/styles/next-card.css`、`src/styles/next-dispatch-panel.css`
- 相关 lib/hook：`src/hooks/useCardGraph.ts`、`src/lib/cardActivity.ts`、`src/lib/calendarCardLinks.ts`、`src/lib/actionGraphLayout.ts`、`src/lib/dispatchDrafts.ts`、`src/lib/leaveGuard.ts`
- 后端：`workbench/action_graph.py`、`workbench/action_cards.py`、`workbench/card_verification.py`、`workbench/attachments.py`、`workbench/attachment_routes.py`、`workbench/store_routes.py`（`/api/store/activity`）
- 测试：`src/lib/cardActivity.test.mjs`、`src/lib/dispatchDrafts.test.mjs`、`workbench/tests/next_card_browser_test.py`、`workbench/tests/verification_test.py`、`workbench/tests/verification_browser_test.py`、`workbench/tests/verbatim_source_test.py`
- 决定文档：`docs/ux/pages/card.md`

### DISPATCH 派单

- 新版：`src/components/NextDispatchDesk.tsx`（派单台）、`src/components/NextDispatchPanel.tsx`、`src/components/NextDispatchHistory.tsx`、`src/components/NextDispatchSkillField.tsx`、`src/components/NextRunTimeline.tsx`
- 旧版：`src/components/Dispatch.tsx`、`src/components/DispatchDesk.tsx`、`src/components/DispatchHistory.tsx`、`src/components/DispatchCopilot.tsx`、`src/components/DispatchPreferences.tsx`、`src/components/DispatchSkillField.tsx`
- 样式：`src/styles/next-dispatch.css`、`src/styles/next-dispatch-panel.css`
- 相关 lib/hook：`src/hooks/useRuns.ts`、`src/lib/dispatchDeskHelpers.ts`、`src/lib/dispatchDrafts.ts`、`src/lib/runNotice.ts`
- 后端：`workbench/dispatch_routes.py`、`workbench/card_dispatch_routes.py`、`workbench/run_routes.py`、`workbench/builtin_runner.py`、`workbench/orca_dispatch.py`、`workbench/dispatch_brief.py`、`workbench/dispatch_prompt.py`、`workbench/dispatch_history.py`、`workbench/dispatch_preferences.py`、`workbench/dispatch_copilot.py`
- 测试：`src/lib/dispatchDeskHelpers.test.mjs`、`workbench/tests/next_dispatch_desk_browser_test.py`、`workbench/tests/next_dispatch_panel_browser_test.py`、`workbench/tests/dispatch_wiring_browser_test.py`、`workbench/tests/builtin_runner_test.py`、`workbench/tests/orca_dispatch_test.py`、`workbench/tests/dispatch_preferences_test.py`
- 决定文档：`docs/ux/pages/dispatch.md`、`docs/api-dispatch-v2.md`

### CAL 日历

- 新版：`src/components/NextCalendar.tsx`、`src/components/NextCalendarGrid.tsx`、`src/components/NextCalendarEntryDialog.tsx`
- 旧版：`src/components/CalendarWeek.tsx`、`src/components/CalendarMonth.tsx`、`src/components/CalendarTimeGrid.tsx`、`src/components/CalendarMini.tsx`、`src/components/CalendarEntryDialog.tsx`
- 样式：`src/styles/next-calendar.css`
- 相关 lib/hook：`src/lib/nextCalendar.ts`、`src/lib/calendarWeek.ts`、`src/lib/calendarCardLinks.ts`
- 后端：`workbench/schedule_routes.py`、`workbench/local_schedules.py`、`workbench/calendar_recurrence.py`、`workbench/lunar_calendar.py`
- 测试：`src/lib/nextCalendar.test.mjs`、`src/lib/calendarViews.test.mjs`、`workbench/tests/next_calendar_browser_test.py`、`workbench/tests/calendar_recurrence_test.py`、`workbench/tests/calendar_entry_card_test.py`、`workbench/tests/lunar_calendar_test.py`
- 决定文档：`docs/ux/pages/calendar.md`

### INBOX 收件箱

- 新版：`src/components/NextInbox.tsx`、`src/components/NextInboxCandidate.tsx`、`src/components/NextInboxImport.tsx`、`src/components/NextInboxParts.tsx`、`src/components/NextInboxSuggestions.tsx`
- 旧版：`src/components/InboxQueue.tsx`、`src/components/ImportPanel.tsx`、`src/components/ProposalCard.tsx`、`src/components/LearningSuggestion.tsx`
- 样式：`src/styles/next-inbox.css`
- 相关 lib/hook：`src/hooks/useNextInbox.ts`、`src/hooks/useNextWechat.ts`、`src/lib/nextInbox.ts`
- 后端：`workbench/inbox.py`、`workbench/inbox_routes.py`、`workbench/candidate_landing.py`、`workbench/learning_suggestions.py`、`workbench/wechat_routes.py`、`workbench/wechat_pipeline.py`
- 测试：`src/lib/nextInbox.test.mjs`、`workbench/tests/next_inbox_browser_test.py`、`workbench/tests/inbox_candidates_test.py`、`workbench/tests/inbox_browser_test.py`、`workbench/tests/learning_suggestions_test.py`
- 决定文档：`docs/ux/pages/inbox.md`

### SETTINGS 设置

- 新版：`src/components/NextSettings.tsx`，分区为 `src/components/NextSettingsAssistants.tsx`、`src/components/NextSettingsMessages.tsx`、`src/components/NextSettingsModels.tsx`、`src/components/NextSettingsPreferences.tsx`、`src/components/NextSettingsSystem.tsx`、`src/components/NextSettingsParts.tsx`；另有 `src/components/NextIdentityField.tsx`、`src/components/NextWechatScope.tsx`、`src/components/NextScopeAssistant.tsx`、`src/components/NextSetupWizard.tsx`
- 旧版：`src/components/SettingsPanels.tsx`、`src/components/AssistantAccounts.tsx`、`src/components/AssistantConnections.tsx`、`src/components/ModelSettings.tsx`、`src/components/EndpointProfiles.tsx`、`src/components/IdentityProfile.tsx`、`src/components/WechatArchive.tsx`、`src/components/WechatSessionRules.tsx`、`src/components/ScopeBoard.tsx`、`src/components/ScopeAssistant.tsx`、`src/components/SetupWizard.tsx`、`src/components/UpdatePanel.tsx`、`src/components/DiagnosticsPanel.tsx`、`src/components/InterfaceVersionPanel.tsx`
- 样式：`src/styles/next-settings.css`
- 相关 lib/hook：`src/lib/nextSettings.ts`、`src/lib/setup.ts`、`src/lib/connections.ts`
- 后端：`workbench/settings_routes.py`、`workbench/onboarding.py`、`workbench/assistant_routes.py`、`workbench/connection_routes.py`、`workbench/diagnostics_routes.py`、`workbench/endpoint_profiles.py`、`workbench/identity_profile.py`、`workbench/wechat_scope_board.py`、`workbench/store_backup.py`
- 测试：`src/lib/nextSettings.test.mjs`、`src/lib/setup.test.mjs`、`src/lib/connections.test.mjs`、`workbench/tests/next_settings_browser_test.py`、`workbench/tests/assistant_connections_test.py`、`workbench/tests/identity_profile_test.py`、`workbench/tests/setup_wizard_browser_test.py`
- 决定文档：`docs/ux/pages/settings.md`

### 全局浮层

- 新版：`src/components/NextOverlays.tsx`（命令面板、创建、分类、工具类浮层）
- 旧版：`src/components/WorkbenchOverlays.tsx`、`src/components/CommandPalette.tsx`
- 样式：`src/styles/next-overlays.css`
- 相关 lib：`src/lib/overlays.ts`、`src/lib/paletteContext.ts`
- 测试：`src/lib/overlays.test.mjs`、`src/lib/paletteContext.test.mjs`、`workbench/tests/next_overlays_browser_test.py`、`workbench/tests/command_palette_browser_test.py`

## 2. 共享组件（`src/components/next-ui/`）

新版页面唯一的共享组件库，样式在 `src/styles/next-ui.css`，统一从 `src/components/next-ui/index.ts` 导入；页面 CSS 里不重写这些类（`npm run lint:css` 强制）。组件目录页：构建后打开 `#/__next-ui`（只是前端路由，不进导航），源码 `src/components/next-ui/NextCatalog.tsx`，测试 `workbench/tests/next_ui_browser_test.py`。新增或改共享组件时，同时更新目录页。

| 组件 | 用途 | 主要使用者 |
| :--- | :--- | :--- |
| `src/components/next-ui/NextButton.tsx` | 按钮（主/次/幽灵等变体与尺寸） | 几乎所有新版组件 |
| `src/components/next-ui/NextSelect.tsx` | 下拉选择 | 看板对话框、行动卡、派单面板、设置各区、收件箱候选 |
| `src/components/next-ui/NextSwitch.tsx` | 开关 | 行动卡、派单面板、设置的消息与偏好、微信范围 |
| `src/components/next-ui/NextCheckbox.tsx` | 勾选框 | 日历、收件箱、设置助手、首次设置向导 |
| `src/components/next-ui/NextTabs.tsx` | 标签页 | 行动卡、收件箱 |
| `src/components/next-ui/NextSegmented.tsx` | 分段控件 | 日历、派单面板、设置系统区 |
| `src/components/next-ui/NextDialog.tsx` | 弹窗 | 看板对话框、日历条目、行动卡、范围助手 |
| `src/components/next-ui/NextDrawer.tsx` | 抽屉 | 收件箱、旧浮层 |
| `src/components/next-ui/NextPopover.tsx` | 通用浮层 | 日历 |
| `src/components/next-ui/NextMenu.tsx` | 浮层菜单 | 看板 |
| `src/components/next-ui/NextToast.tsx` | Toast 与 `useNextToast` | 看板、行动卡、设置 |
| `src/components/next-ui/NextDisclosure.tsx` | 折叠区 | 行动卡、派单面板、收件箱、设置 |
| `src/components/next-ui/NextEmpty.tsx` | 空状态 | 各页 |
| `src/components/next-ui/NextReason.tsx` | 禁用原因提示 | 收件箱、时间选择器 |
| `src/components/next-ui/NextTimePicker.tsx` | 时间选择器 | 日历条目、收件箱、设置 |
| `src/components/next-ui/NextNotice.tsx` | 提示条 | 收件箱、设置、浮层、范围助手 |
| `src/components/next-ui/NextProgress.tsx` | 进度条 | 收件箱导入 |
| `src/components/next-ui/popover.ts` | 浮层定位回退与开合判断 | 菜单、浮层、时间选择器 |

## 3. 跨页机制

- **按页新旧开关**：`src/lib/pageSwitch.ts`（`PAGE_SWITCH_ITEMS` 七个页面 id、`localStorage` 键 `workbench.ui.pageVersions`、新版注册表与回落）与 `src/lib/pageRegistry.tsx`（各页 props 类型 `PageComponentMap`、`resolvePageComponent`、测试占位）。新版组件文件末尾调用 `registerNextPage(id, 组件)`，`src/App.tsx` 顶部 `import "@/components/Next…"` 触发注册，并用 `resolvePageComponent` 选版本。测试：`src/lib/pageSwitch.test.mjs`、`workbench/tests/page_switch_browser_test.py`。开关界面在设置页（`src/components/InterfaceVersionPanel.tsx`）。
- **离开保护**：`src/lib/leaveGuard.ts`（`LeaveGuardContext`、`useLeaveGuard`），由 `src/App.tsx` 提供，行动卡页使用。
- **Toast**：新版用 `src/components/next-ui/NextToast.tsx`；旧版用 `src/components/ui/toast.tsx`。
- **命令面板**：新版在 `src/components/NextOverlays.tsx`，旧版 `src/components/CommandPalette.tsx`；上下文取自 `src/lib/paletteContext.ts`；测试 `workbench/tests/command_palette_browser_test.py`。
- **主题令牌**：`src/styles/next-tokens.css`（唯一令牌来源）、规则文档 `DESIGN.md`、前端约定 `STYLE.md`；CSS 规则由 `stylelint.config.mjs` 守护（`npm run lint:css`）；设计方向原型在 `docs/ux/design-direction/`。
- **功能守恒**：功能 ID 清单 `docs/ux/FEATURES.md`，DOM 标记 `data-feature`，检查脚本 `scripts/check_features.py`，流程 `docs/ux/WORKFLOW.md`。

## 4. 要改某类东西先看哪里

| 想做什么 | 先看 |
| :--- | :--- |
| 改或加 `data-feature` | 先在 `docs/ux/FEATURES.md` 登记或确认 ID，再在组件里加标记；用 `scripts/check_features.py` 与 `workbench/tests/feature_check_test.py` 核对；删除功能需页面决定文档记录用户批准 |
| 改后端路由 | 路由表在 `workbench/server.py`，处理方法在对应 `workbench/*_routes.py`；API 冻结，快照 `workbench/tests/api_routes.snapshot` 只在经审查的路由变更时更新；测试 `workbench/tests/api_routes_test.py` |
| 加前端单测 | 在 `src/lib/` 加以 .test.mjs 结尾的文件，并把它登记进 `package.json` 的 `test` 脚本（脚本里是逐个列出的） |
| 加后端或浏览器测试 | 在 `workbench/tests/` 加以 _test.py 结尾的文件（`workbench/tests/run_all.py` 自动收集）；浏览器测试参考 `workbench/tests/next_board_browser_test.py`；隔离实例与端口见 `workbench/tests/live_server.py`；临时目录用 `workbench/tests/workspace_temp.py`；数据夹具 `workbench/tests/store_fixtures.py` |
| 跑哪些测试 | worker 只跑：`npm run typecheck`、`npm run lint:css`、`npm test`、`npm run build`，加与自己改动相关的单个测试，例如 `py -3.15 workbench/tests/<名称>_test.py`（先设 `WORKBENCH_MODE=test` 和全新 `WORKBENCH_DATA_DIR`）；不整体跑 `workbench/tests/run_all.py`，完整测试由协调者在合并前跑一次 |
| 起一个合成数据实例看效果 | `py -3.15 workbench/fixture_instance.py --background`（`--reset` 重置，`--stop` 关闭），实现见 `workbench/fixture_instance.py`、`workbench/fixture_data.py`；绝不使用正式端口 19065 |
| 视觉巡检 | `py -3.15 workbench/patrol.py --start-fixture`，状态清单 `docs/ux/patrol-states.json` |
| 查决策与术语 | `GLOSSARY.md`、`docs/adr/`、`docs/PRODUCT_SPEC.md`、各页决定文档 `docs/ux/pages/*.md` |
| 隐私扫描 | `workbench/tests/privacy_scan_test.py`：文档与夹具不写真实姓名、邮箱、本机路径 |

## 5. 维护规则

- 改模块结构（新增、改名、移动、删除组件、样式、lib、后端模块或测试）的 PR，必须同步更新本文。
- 本文每条反引号路径必须真实存在；检查：`py -3.15 scripts/check_codemap.py`，对应测试 `workbench/tests/codemap_test.py`（随 `workbench/tests/run_all.py` 执行）。
- 路径一律写相对仓库根的相对路径；不写真实个人数据与本机绝对路径。
