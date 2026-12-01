# AGENTS.md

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
