---
status: superseded by ADR 0040
---

# 33. Only the confirmed Identity Profile informs analysis

ADR-0026 replaces the free-form user profile with a structured Identity Profile. Legacy text may contain ambiguous or outdated descriptions. Older WeChat archives may also lack a reliable marker for messages sent by the user.

> [ADR 0040](0040-identity-profile-is-confirmed-text.md) supersedes the storage, migration and proposal format described here.

## Decision

- The Data Dir holds one confirmed profile with names and aliases, roles, organizations and conversation-specific role descriptions. Settings and the Built-in Assistant share the same save operation. Each save requires the revision that the user edited or the assistant drafted against.
- Until the first save, Settings shows the legacy profile as a migration draft. The previous file is preserved. Saving a profile confirms the fields shown in the editor and ends the draft reminder.
- The assistant asks for missing information and can draft from messages the user identifies as their own. It presents the complete replacement as a Proposal with its reason. The user can review, edit, apply or dismiss it in the command palette or Inbox.
- Analysis receives the confirmed profile through its shared prompt context. Drafts and pending proposals are excluded. The profile informs how to interpret a person's role and does not grant access to additional conversations.

## Consequences

Existing installations can review the legacy text before confirming any identity information. Concurrent edits require a fresh read or Proposal. Assistant drafting from archived messages requires reliable authorship data, so the initial release uses excerpts supplied by the user.
