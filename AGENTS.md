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
