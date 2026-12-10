---
status: accepted
---

# 38. Learning Suggestions propose Identity Profile and Collection Scope changes from cited records

ADR 0027 says the workbench learns only through visible, editable changes; ADR 0036 built that loop for Dispatch Preferences. This applies the same loop to the Identity Profile (ADR 0033) and the Collection Scope (ADR 0034).

## Decision

- **Sources.** Only records the user already produced: Candidates that were confirmed or ignored (pending ones are not evidence), the optional Ignore Reason of an ignored Candidate, and the user's own messages to the Built-in Assistant (never the assistant's replies, never protected archives). Ignore reasons did not exist (ADR 0026 only named them), so the minimal version is an optional text on ignore, stored on the Candidate and cleared on restore.
- **Review.** Once five records have not been analysed, the Inbox shows one "学习回顾" reminder. Only when the user opens it does the workbench call the model once (same budget and failure behaviour as ADR 0036: on failure the reminder stays and the reason is shown). Analysed record ids are remembered.
- **Suggestion.** A document in the Store (table `learning_suggestions`): kind `identity` (add a name, role or organization, or set the role in one conversation) or `scope` (one keyword or name rule), the reason, the evidence, and a state `suggested`, `accepted` or `dismissed`. Evidence is a list of record references that must exist among the analysed records; a suggestion without valid evidence, with an invalid change, or already in effect is dropped.
- **Effect.** Nothing changes until the user accepts, optionally after editing. Accepting writes through the same operations as manual editing: `identity_profile.save` with the current revision, and `save_wechat_filters` with `add_scope_rules`. A failed write leaves the suggestion pending.
- **Never again.** Dismissed and accepted suggestions are kept by fingerprint and passed to the model as already suggested; a repeat is dropped even if reworded.
- **Surface.** Inbox types "学习回顾" and "学习建议"; `POST /api/inbox/suggestions`, `POST /api/learning-suggestions`; the ignore action of `POST /api/inbox/candidates` takes an optional `reason`.

## Consequences

The model can propose, for example, excluding a group category, which narrows collection but also could widen it (`collect`); the user sees the exact rule and evidence before accepting. Authorship of archived messages is still not trusted (ADR 0033), so those are not used as evidence.
