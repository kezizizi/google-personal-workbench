---
status: accepted
---

# 40. Messages saved before a conversation is confirmed are analysed when the user confirms it

ADR 0034 archives messages from conversations no rule covers and lists them in the Inbox as New Conversation Review. It said previously protected messages stay in their local archives. The collector's watermark moves past them, so the first messages of every new conversation could never be analysed: confirming "collect and analyse" only affected later collections. In one real run 21 uncovered conversations held 127 messages and 7 were analysed.

## Decision

This revises the last sentence of the first paragraph of ADR 0034 only. Consent is still required before any chat content reaches a model; what changes is that giving consent now covers what was already saved.

- **Trigger.** Every write of the Collection Scope goes through `onboarding.save_wechat_filters`. It compares each saved conversation's action before and after the write; a conversation that becomes `collect` (Inbox confirmation, one or many; rule changes in Settings; the scope board; keyword rules; assistant or learning-suggestion rules) is queued for backfill. A conversation that stops being `collect` leaves the queue.
- **One batch, one analysis.** The queued conversations' unanalysed messages are rendered in the normal archive shape and analysed as a single run under ADR 0032 (whole-run request, fail loudly, no partial result, cancel and context budget from ADR 0037). Confirming many conversations at once is one save and one request.
- **Once only.** Each message line is fingerprinted per conversation after a successful run (analysed, or skipped as too old). Lines already marked are never sent again, including when the same window was archived twice. Switching a conversation back to archive-only or exclude stops analysis; the saved messages stay.
- **Recent only.** Only messages from the last 30 days are analysed. Older ones are marked skipped and the result states how many.
- **Consent is re-checked.** Just before the model call the actions are resolved again from the current rules; a conversation that is no longer `collect` is dropped from the batch.
- **Failure.** A failed run records the reason, registers no candidates, marks nothing and keeps the queue; the Inbox shows the reason and a retry button. Backfill is a separate background job: it neither touches the collection run record nor the watermark.
- **Output.** Candidates enter the Inbox through the usual path with source "新会话确认后补分析". The text built for the model is kept in memory; nothing is written under the normal archive directory, so briefs and assistant retrieval still never see protected messages.
- **State** lives in `_archive_only/backfill_state.json` (queue, fingerprints, last result), inside the protected subtree. Conversations whose protected archive is keyed by display name (legacy isolated sessions) cannot be matched reliably and are not backfilled.
- The Inbox shows "已保存的 N 条消息等待补分析", then progress and the result, via the `backfill` field of `GET /api/inbox` and `POST /api/wechat/backfill` (`start` begins or retries, `dismiss` hides the last result).

## Consequences

Unconfirmed conversations are still never analysed. This completes the "ask first" default; it does not turn analysis on by default, which would need a revision of ADR 0026. A confirmation can trigger a model call on its own, with its token cost, and the Inbox says so while it runs.
