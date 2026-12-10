---
status: accepted
---

# 48. Settings cleanup: merged Assistants tab, task-type Dispatch Preferences, retired User Memory, and unified Codex naming

Amends ADR-0027, ADR-0028, and ADR-0036.

## Context

Settings had overlapping pages and inconsistent naming:
- "AI 与分工" ("各类任务交给谁") overlapped with "派单偏好" (Dispatch Preferences).
- Merging task routing out left "AI 与分工" with only assistant checkboxes, while "助手连接" held detection and MCP connection state on a separate tab.
- "个人记忆" overlapped with Identity Profile and Dispatch Preferences.
- Codex was stored under settings key `"Codex CLI"` while dropdowns offered `"Codex"`, causing `"Codex（当前值）"` fallbacks.

## Decision

1. **Settings tabs**: Settings is consolidated to **消息来源 / 模型 / 助手 / 派单偏好 / 身份档案 / 时区与更新 / 诊断** (with **旧数据迁移** shown only when legacy data is present). "AI 与分工", "助手连接", and "个人记忆" are removed.
2. **Assistants tab**: One row per assistant (`Codex`, `Claude`, `Antigravity`, `DeepSeek`) combines local installation detection, dispatch selection checkbox, account/endpoint status, and MCP connection status/actions.
3. **Dispatch Preferences & Migration**:
   - Preferences add `task_type` scope (`工程实现`, `文案与统筹`, `检索与取证`, `整理与批处理`, `审校与第二意见`) and an optional `default_agent` field; `content` is optional when `default_agent` is set.
   - Dispatch UI pre-selects `recipients` from active rules in priority order (`category` > `task_type` > `global`) until the user manually changes selection.
   - Legacy `agent_routing.json` migrates idempotently (with pre-write backup to `backups/legacy-settings-*`) into `task_type` preferences carrying `default_agent`.
4. **Retire User Memory (amends ADR-0027)**:
   - `read_memory` and system-prompt memory injection are removed.
   - `save_memory` proposes a global Dispatch Preference (or Identity Profile update when `target="identity_profile"`) instead of writing `memory.md`.
   - Existing `memory.md` files are preserved untouched; if non-empty and not yet dismissed, Dispatch Preferences displays it once in a collapsible read-only block with an "已处理，不再显示" action.
5. **Unified Codex naming (amends ADR-0028)**:
   - `agent_catalog` uses `"Codex"` as `settings_key`, while keeping `"Codex CLI"` as a readable alias in `SETTINGS_KEY_ALIASES` and `normalize_assistant_keys`.
