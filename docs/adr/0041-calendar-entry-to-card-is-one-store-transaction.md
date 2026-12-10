---
status: accepted
---

# 41. Turning a calendar entry into an action card is one Store transaction on the existing entries route

Linking a Calendar Entry to an Action Card required creating the card on the board first and then choosing it in the entry dialog. Doing this as two client calls (create card, then update entry) can leave an orphan card or an unlinked entry when the second call fails or the entry changed in between.

## Decision

- The Calendar Entry dialog offers "设为行动卡" on a saved entry that has no linked card (Entry Promotion). A new, unsaved entry shows the button disabled with "先保存日程"; saving and promoting are not combined.
- It is a new `op` of the existing `POST /api/store/calendar-entries`: `{"op": "create_card", "id", "expected_revision", "fields"}`. No route is added and `api_routes.snapshot` does not change. `fields` carries the form's unsaved edits (same keys as `update`, but never `card_id`).
- `Store.create_card_from_entry` runs in one SQLite transaction: apply `fields` to the entry, create the card, link the entry, append two Card Activity records (card created, entry updated), commit, then publish one change event per record. Validation happens before any write; a failure in any step rolls everything back, so no orphan card and no half-linked entry exist. The entry's revision increases once, however many fields changed.
- The card takes its name from the entry title and its category from the entry (empty if that category no longer exists); status is the new-card default; the goal stays empty because the workbench does not invent it. The background lists, one per line and only when present: the start and end (events) or the due time (to-dos) in the display time zone, the location, and the notes (cut at 1000 characters).
- An entry that already has a card is refused (400). A stale `expected_revision` is refused with the usual 409. An entry whose card was deleted may be promoted again.
- A repeating entry is linked at the entry level, so the whole series shares the one card.
- It is the user's own action and takes effect directly; assistants and the Inbox are not given this operation.

## Consequences

The client needs no multi-step compensation. The dialog stays open after the call, uses the returned entry revision for later saves, and shows the new card in the link selector.
