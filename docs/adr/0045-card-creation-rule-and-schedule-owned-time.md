---
status: accepted
---

# 45. Time belongs to Calendar Entries; Action Card creation is narrowed to Entry Promotion or undated ongoing cards

When a Calendar Entry was promoted to an Action Card (ADR 0041) or a card carried its own `deadline_at`, the same matter appeared twice in the Calendar (once as the entry, once as a card deadline button) and in the Board overview ("近期日程事务" vs "持续推进"). At the same time, direct card creation from Inbox candidates and the Built-in Assistant bypassed Calendar Entries, and the card status `deprecated` ("已停用") duplicated `archived` ("已归档").

## Decision

- **Time belongs only to Calendar Entries**: Action Cards no longer store `deadline_at`, `due_at`, `start_at`, `end_at`, or `local_schedule`. Card creation and update endpoints (`POST /api/store/cards`, `POST /api/projects/upsert`) reject any time fields with `400`.
- **Single appearance in Calendar and Board**:
  - Calendar views render only Calendar Entries (no separate card-deadline buttons).
  - The Board's "近期日程事务" section renders unlinked Calendar Entries (`!bound_project_id`), while "持续推进" and "此刻聚焦" render Action Cards. A card displays the time of its nearest linked Calendar Entry (`next_schedule` computed by `Store`), never as a duplicate entry.
- **Narrowed card creation**:
  - Direct creation on the Board creates only undated "持续推进" cards (no date/time input in the UI).
  - Dated work must first be created as a Calendar Entry (event or to-do) and then promoted via Entry Promotion (`op=create_card` on `POST /api/store/calendar-entries`).
  - Inbox Import Candidates only land as `entry` (Calendar Entry, including undated to-dos) or `append` (progress on an existing card); `action="card"` is removed from `candidate_landing.py`, `Store.confirm_candidate`, and the UI.
  - The Built-in Assistant's `create_card` tool is removed; one-sentence capture routes through `create_entry`. Verbatim source text (ADR 0042) continues to land in the entry's `notes` and flows into the card's `background` upon Entry Promotion.
- **Remove `deprecated` ("已停用")**: `CARD_STATUSES` is `("pending", "in_progress", "blocked", "needs_verification", "done", "archived")`.
- **Idempotent pre-backed migration**: On startup (`store_migration.prepare`), if any card has `status == "deprecated"` or legacy time fields (`deadline_at`, `due_at`, `local_schedule`), `Store` first takes a `pre-migrate` SQLite backup, then in one transaction converts `deprecated` to `archived`, converts any non-empty `deadline_at` into a linked `todo` Calendar Entry (if the card has no linked entry yet), and removes the legacy time fields from the card.

## Consequences

Every dated item has a single source of truth in `schedules` and appears once in both Calendar and Board views. Existing users' card deadlines and `deprecated` cards are preserved without data loss on upgrade.
