---
status: accepted
---

# 30. Deleting a category moves its items to Uncategorized, or removes its calendar entries on request

Categories are the board's folders and the calendar's calendars (ADR-0021). Until now a category could be deleted only when nothing used it, so a category that holds cards or calendar entries had to be emptied item by item first. The one-time Google import creates one category per Google calendar and task list, and a single imported calendar can bring hundreds of entries, so the user has no practical way to remove one. The workbench also insists on at least one category, which has no reason to exist now that Uncategorized is a real, always-present state.

## Decision

- Deleting a category is always allowed. Every Action Card and Calendar Entry in it moves to Uncategorized in the same transaction as the deletion, unless the user explicitly chooses to delete the category's calendar entries too (below). Either way nothing is ever left pointing at a category that no longer exists.
- Uncategorized is not a category record. It is the state of an item whose category is empty, it is always shown on the board filter and on the calendar, and it can be neither renamed, deleted nor hidden by deletion. The "keep at least one category" rule is removed.
- The confirmation names the category, states how many cards and calendar entries it holds, and offers two choices. The default is to delete only the category: its cards and entries become Uncategorized. The second choice also deletes the calendar entries in that category, and its wording states the number of entries that will be permanently removed. Cards are never deleted by this action: a card in the category always becomes Uncategorized, because it holds work and history. Removing the entries is irreversible and is chosen explicitly each time; it is never the default.
- Deleting the entries removes a repeating entry's whole series and any links from Action Cards to those entries, and is atomic with the category deletion: either everything happens or nothing does.
- Each moved item has its revision increased, a moved card gets one Card Activity record ("category deleted, moved to Uncategorized"; a card that loses linked entries also records that), and clients receive the usual change events so open views refresh.
- The deleted category's name is remembered so the one-time Google importer does not create it again. A later manual re-import skips a Google calendar or task list whose category name the user deleted, and does not re-import its entries, whether they were moved to Uncategorized or deleted.
- The same deletion is available from the board's category management and from the category list beside the calendar.

## Consequences

Deleting only the category keeps every entry, so a large imported calendar moves into Uncategorized and the calendar stays as busy as before; the second choice is how a user clears such a calendar in one step. Because deleting entries cannot be undone, the confirmation always shows the count and the choice is never remembered between deletions.
