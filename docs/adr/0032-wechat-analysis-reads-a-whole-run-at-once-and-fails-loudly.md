---
status: accepted
---

# 32. WeChat analysis reads a whole run in one request with reasoning on, and stops loudly when the model fails

A real run of 114 messages produced no candidates. Two defects caused it: the model's evidence quotes were compared byte for byte with the archive lines and a missing "- " prefix cleared the evidence, and a result with nothing left was cached and served again in two seconds. Investigating it also exposed the shape of the method itself. The archive was cut into one request per conversation (15 requests for 7,373 characters), with reasoning switched off and a per-request timeout of 65 to 120 seconds. Each request saw one conversation, so a matter that crosses conversations was never seen whole, and a failed request produced a partial result that looked like a complete one.

Measured on the same archive, the whole run in one request with reasoning on took 80 and 136 seconds and returned 4 candidates both times, including the weekend branch meeting that the sliced run missed; the sliced run, reasoning off, took seconds per request and returned 5, including two group announcements the one-request run left out. Neither mode was clearly more accurate. The one-request mode sees the whole day, which is what ADR-0026's cross-conversation matters need, and it is more stable between runs.

## Decision

- **Unit of analysis is the run.** Conversations stay grouped under their headings, in the archive's order, but they are no longer cut into slices and sent separately. One request carries the run's header and every conversation, with the existing cards, calendar entries and pending candidates as context.
- **Reasoning is on** for this call: the model's own default, no `reasoning_effort: "none"` and no `thinking: disabled`. This reverses the reasoning-off decision of ADR-0009. Briefs and assistant turns are unchanged.
- **No wall-clock limit.** The per-request caps (65 and 120 seconds) and the per-slice analysis budget are removed. A request ends when the model answers, fails, or goes silent, or when the user cancels it.
- **Large archives are still analysed, in batches of whole conversations.** A request holds as many whole conversations as fit a size budget set by the configured model's context window, with room left for the answer. A conversation larger than the budget alone is split at message boundaries and each part keeps the conversation heading and the previous message; this is the only case where a conversation is cut. Batches run one after another, and each batch is given the candidates already found so that a matter spread across batches becomes one candidate.
- **Fail loudly, stop at once.** Each response is checked, and the analysis stops at the first problem with a named cause: connection or HTTP error, the provider's error message, an answer cut off by the output limit or filtered, an empty answer, an answer that is not the expected JSON, or no data received for the idle window. The idle window counts any streamed token, reasoning included, so a model that is thinking is never mistaken for a stalled one; the response is therefore read as a stream. The user sees the cause in the Import panel and in the log, and the run is marked failed.
- **No partial results.** A stopped analysis registers no candidates and writes no cache, and leaves candidates from earlier runs untouched. This replaces the partial-success, unprocessed-slices and early-stop rules of ADR-0009. "Try again" runs the whole analysis again.
- **Evidence still has to be a real line of the archive.** Quotes are matched after removing the list marker and collapsing whitespace, and the stored evidence is always the archive's own line. An analysis whose candidates all lose their evidence is reported as a failure with that cause, not as "no candidates".
- Only a successful run that produced at least one candidate, or an empty answer that lost nothing in review, is cached.

## Consequences

- A run takes one to a few minutes instead of seconds per slice and costs reasoning tokens; the Import panel shows elapsed time and the stage while it waits.
- A bad model, key or network now ends the run immediately with the reason, where before it ended as a quiet "no candidates" or a partial list.
- ADR-0026's pass 1 (clues per conversation) and pass 2 (matters per run) fit a single request that sees every conversation. Ticket #65 should be re-read against this decision before it is built, since its per-conversation first pass becomes unnecessary for runs that fit one request.
- Local assistant subscriptions (Codex, Claude Code) cannot stream tokens through the workbench; they keep their own limits and report the same failure causes, but the idle window does not apply to them.
- Supersedes the chunking, early-stop, partial-result and reasoning-off parts of ADR-0009.
