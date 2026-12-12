# AGENTS.md

## Repository facts

- Python 3.15 only. Run every backend and acceptance test with `python workbench/tests/run_all.py` (it also builds the frontend); do not trust the default `python` on PATH, which may be an older version.
- One frontend: React in `src/`, built to `workbench/static/dist`. There is no native fallback interface. `npm run typecheck` and `npm run build` must pass before delivery.
- The HTTP/WS API is frozen by `workbench/tests/api_routes.snapshot`. Update the snapshot only for a deliberate, reviewed route change.
- Runtime state lives in the `Data Dir` (`~/.personal-workbench` by default), never in the source checkout.
- Do not add npm or pip dependencies, and do not write real personal data, local paths, or credentials into docs or fixtures (`privacy_scan_test.py` enforces this).

See `DEVELOPMENT.md` for the module map, commands, and release operations, and `STYLE.md` for frontend conventions.

## Frontend rebuild (overrides the workspace AGENTS.md section 2)

Any UI/frontend work follows `docs/ux/WORKFLOW.md`: feature conservation gate, page-by-page grill-me decisions, per-page old/new switch, patrol, PR flow. During the rebuild `main` takes only bug fixes and tickets from that workflow.

- Skills for UI work: `gemini-frontend-design` (`%USERPROFILE%\.gemini\config\plugins\demolab`) for design and visual implementation, `modern-web-guidance` (`%USERPROFILE%\.gemini\config\skills\modern-web-guidance`) for HTML/CSS/client JS, `zikai-product-audit` for judging patrol output. These replace `oil-ui`; `impeccable` is not used.
- Every existing feature keeps a `FEATURES.md` ID and a `data-feature` marker unless its page decision doc records the user's approval to delete it.
- `axe-core` is the one approved dev-dependency exception, for the patrol only. `stylelint` is the second user-approved dev-dependency exception (Issue #107), for enforcing `DESIGN.md` CSS rules (`lint:css`).
- All changes land through a GitHub PR.

## Agent skills

### Issue tracker

GitHub issues on kezizizi/google-personal-workbench (via `gh`). See `docs/agents/issue-tracker.md`.

### Triage labels

Canonical five-role triage vocabulary (`needs-triage`, `needs-info`, `ready-for-agent`, `ready-for-human`, `wontfix`). See `docs/agents/triage-labels.md`.

### Domain docs

Single-context (`GLOSSARY.md` + `docs/adr/` at repo root). See `docs/agents/domain.md`.

### Workflow triggers (Matt Pocock engineering skills)

All agents (AGY, Codex, dsh) working in this repo must follow these triggers without requiring user reminders:

- **Before merging to `main` (required)**: Run `code-review` (dual-axis Standards + Spec review) against the branch diff and target issue acceptance criteria before merging any feature or fix branch.
- **On architecture, security boundary, or domain term changes (required)**: Use `domain-modeling` to record or update `GLOSSARY.md` and `docs/adr/` at repo root when introducing or changing system boundaries, profiles, or core concepts.
- **PRs & issue closure**: Use `pr` when drafting pull request descriptions; after merging, comment with commit/test evidence and close the corresponding GitHub issues following `docs/agents/issue-tracker.md`.
- **Requirements & implementation**: Run `grilling` before large design changes with open decisions; prefer `tdd` for core logic and bug fixes; use `diagnose` for hard bugs or regressions.

## 多 worker 协作：工单上下文与测试分工（2026-12-12，用户确定）

适用于协调者（派单、审查、合并的 Claude）与所有被派单的 worker。

### 工单怎么写
- **工单自带上下文**：把相关决定摘要、验收点、要改的文件路径直接写进工单，worker 不必自己去找。
- **按任务裁剪必读清单**：每张票只列与本票相关的 3 到 6 个必读文件（只给本页的决定文档，不给全部页面；不相关的巡检、审计文件不列）。通用安全规则（不碰真实数据、测试只能怎么跑、不删功能）合成一页短文放在开头，不让 worker 翻长文档。
- **维护一份代码地图**：仓库里保留一份简短的模块索引（`docs/CODEMAP.md`，按页面列出组件、样式、测试、共享组件位置），改动模块结构时同步更新；worker 先查地图再动手，不要全仓乱搜。

### 谁跑什么测试
- **worker 只跑**：类型检查、样式检查、单元测试、构建、功能核对，再加**和自己改动相关**的浏览器测试与后端测试。**不再整体跑 `run_all`**（改动覆盖全部测试的票除外，工单里会明说）。
- **完整测试只由协调者在合并前跑一次**，即在合并后的结果上跑。
  - 合并要把握时机：不是一有 worker 做完就合并；把相近的改动攒成一批、在一个稳定的集成结果上跑一次完整测试再上线。
  - 如果 worker 的分支基于最新主线、协调者合并又没有冲突，且 worker 已报告完整测试通过，就直接信它的结果，不重跑。
- **最终验收前**和**删除旧版代码前**，各做一次完整测试，不省略。
- 完整测试偶发的拆除错误（例如 Windows 清理临时目录时数据库文件被占用）要在隔离环境单独复跑确认，并在记录里写明，不得当作通过忽略。
