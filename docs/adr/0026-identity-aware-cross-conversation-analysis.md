---
status: accepted
---

> Revised by [ADR 0044](0044-assistant-guided-scope-board.md): the Collection Scope is now set on a flat three-column board from conversation names only, not by categories or message samples.

# 26. WeChat analysis is identity-aware and works per Matter, across conversations

WeChat analysis produced candidates the user had nothing to do with and duplicated the same matter across conversations. The causes are in the method: the model knows the user only as a display name (the richer user profile is read by the Built-in Assistant but never by analysis); each chunk holds one conversation and is analysed alone, without the other chunks' findings or the Inbox's pending candidates; and duplicates are merged only when conversation, wording, time and evidence all match. v2 analyses in two passes against an Identity Profile and turns each real-world Matter into one candidate that keeps collecting evidence.

## Decision

- **Identity Profile.** The user describes themselves once: names and titles others use for them, roles, organizations, and their role in particular conversations (for example "in this course group I am the teacher; the TA posts homework for students"). The Built-in Assistant can draft it by asking questions and from the user's own recent messages; the user confirms it. It replaces the free-form user profile file, and every analysis prompt includes it.
- **Pass 1, per conversation:** extract Clues, each a single mention with its evidence lines, who asked whom, any time, and the user's relation to it (the user must act, the user assigned it to others, the user is only informed).
- **Pass 2, per run:** group the run's Clues with existing Action Cards, Calendar Entries and pending Import Candidates into Matters. One Matter yields at most one candidate; a Clue that belongs to a pending candidate updates that candidate instead of creating another. Candidates show their Clues in time order across conversations.
- Only Matters where the user must act become create-candidates by default; Matters the user assigned to others become follow-up suggestions on the related card; information-only Matters are dropped unless the user asks for them.
- Analysis reads structured message records (sender, time, whether the user sent it, quoted message), not the rendered Markdown archive.
- **Collection Scope is set up by conversation categories, not one by one.** The Built-in Assistant proposes a scope by asking about the user's roles and grouping conversations by name and a small sample of recent messages; the user confirms each group in one action, and the result is stored as rules so new conversations follow them. A new conversation that no rule covers is archived without analysis and listed for review, so nothing is lost and nothing is analysed without consent.
- When the user dismisses a candidate they may pick a reason; repeated reasons produce suggested changes to the Identity Profile or the Collection Scope, applied only when the user accepts them.

## Consequences

Analysis costs one extra, compact model call per run. Supersedes the per-chunk proposal merging described in ADR-0009. Sending conversation samples to the model for scope setup is shown to the user before it happens.
