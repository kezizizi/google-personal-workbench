---
status: accepted
---

# 42. Requests, tasks and feedback from other people are kept verbatim on the card

A WeChat analysis used to land only a model-written summary. A card whose progress read "revise the PPE section as the teacher asked" gave a dispatched assistant no way to know what the teacher actually asked. The verified evidence rows were already on the Import Candidate, but the landing wrote only `summary`, `background` and `goal`.

## Decision

- **Prompt.** When someone else (a teacher, a leader, an organisation notice, a classmate) asks the user for something, `background`, `goal` and progress must quote their words verbatim, optionally under one very short summary line. A new required field `source_text` lists the original archive rows that support the matter (speaker, time, text), in time order, including later clarifications and replies on the same topic.
- **Validation.** Every `source_text` row is resolved against the archive with the same tolerant matching as `evidence` (`resolve_evidence_index`; ambiguous rows are dropped). What is stored is always the archive's own row, never the model's wording; rows that do not match are dropped. If none match, the Candidate falls back to today's behaviour (evidence only) and is flagged `source_text_unmatched`; this is not treated as missing evidence. Rows are de-duplicated and ordered by message time, also when several batches (ADR 0032) or duplicate proposals are merged.
- **Landing.** `Store.confirm_candidate` assembles the text on the server, so batch confirmation carries it too. A new card gets its background as the existing summary followed by an `原文：` section; a calendar entry gets the same in its notes; appended progress is the summary followed by a quote block (`> ` per row, each row already carrying speaker and time). One source text is capped at 3000 characters, cut at a row boundary, and ends with `…（其余见归档）`. Attachment rows (`[文件] name`) are ordinary rows and are kept.
- **Inbox.** A pending Candidate shows its source text expanded in an editable field; the user may change it before confirming (`landing.source_text`), and what lands is the edited text. A handled Candidate shows it read-only.
- **Brief.** The Dispatch Brief already renders the card's background and progress; no brief code changes. A test proves that the verbatim rows reach the rendered prompt.
- **Scope.** Existing Candidates and cards are not back-filled; new analyses take effect.

## Consequences

`source_text` is stored on the Candidate as newline-joined rows (not part of the candidate identity, so deduplication is unchanged). When two proposals merge in registration the first Candidate keeps its own source text. Multi-line archive messages are matched row by row; a continuation row that is not unique in the archive is dropped. The evidence resolvers moved to `evidence_lines.py` (re-exported by `llm_service`) to keep that module under the size limit.
