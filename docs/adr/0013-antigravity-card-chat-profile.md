# Antigravity card chat uses structured CLI sessions and an optional isolated profile

状态：已接受。无头会话的工具权限与沙箱适用范围由 [ADR 0014](0014-headless-full-tool-access.md) 修订。

Card chat and coordination use Antigravity's local JSON-streaming CLI so the Workbench can persist native conversation IDs, read structured replies, and run every headless session with full tool access; only a plan-first Dispatch keeps Antigravity Plan mode with sandboxing until the plan is approved. On Windows, `WORKBENCH_AGY_USERPROFILE` optionally directs only these card-chat subprocesses to a dedicated user profile when the normal profile stalls; this isolates Antigravity settings and conversation files, so the path must remain stable for continuations. The agent catalog owns the structured-chat executable separately from generic CLI dispatch to preserve existing command selection.
