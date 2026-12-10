---
status: accepted
---

> Revised by [ADR 0044](0044-assistant-guided-scope-board.md): the assistant-guided Scope Board replaces category proposals for new setup.

> Revised by [ADR 0043](0043-backfill-confirmed-sessions.md): confirming a conversation as "collect and analyse" now also analyses its already saved messages (last 30 days, once).

# 34. Archive uncovered WeChat conversations locally and review them in the Inbox

Collection Scope in ADR 0026 requires consent before analysing a newly discovered conversation. An empty rule list used to grant analysis by default. The collector now places messages from uncovered active conversations in the protected archive. It records one review per conversation ID once messages have been saved. The Inbox resolves those reviews against the current rules, so a newly confirmed category covers all matching reviews. Previously protected messages stay in their local archives.

An explicit conversation override wins, followed by ID, exact name, and name keyword rules. System exclusions precede rules that select a whole chat kind. Legacy fixed selections supply consent when more specific collection rules leave them uncovered. When equally specific rules match, the last rule wins.

Rules stay in the local WeChat configuration shared by the collector and settings. The Built-in Assistant can ask about the user's role in each category and prepare several rules as one Proposal. Applying it merges all the rules in one atomic write. Rule setup can use descriptions and examples the user supplies in the conversation. The assistant has no access to samples from protected archives.

New ordinary archives with conversation identifiers can be checked against current scope before analysis, brief generation, or assistant retrieval. Legacy Markdown archives retain their existing handling because they lack reliable conversation identifiers. Any model call initiated from the analysis preview uses the allowed sessions for the chosen archive, and the collection UI describes the scope and model used for automatic analysis. This decision leaves analysis request strategy to ADR 0032.
