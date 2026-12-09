---
status: accepted
---

# 30. Deleting a category moves its items to Uncategorized

Categories are the board's folders and the calendar's calendars (ADR-0021). Until now a category could be deleted only when nothing used it, so a category that holds cards or calendar entries had to be emptied item by item first. The one-time Google import creates one category per Google calendar and task list, and a single imported calendar can bring hundreds of entries, so the user has no practical way to remove one. The workbench also insists on at least one category, which has no reason to exist now that Uncategorized is a real, always-present state.

## Decision

- Deleting a category is always allowed. Every Action Card and Calendar Entry in it moves to Uncategorized in the same transaction as the deletion, so nothing is lost and nothing is ever left pointing at a category that no longer exists.
- Uncategorized is not a category record. It is the state of an item whose category is empty, it is always shown on the board filter and on the calendar, and it can be neither renamed, deleted nor hidden by deletion. The "keep at least one category" rule is removed.
- The confirmation names the category and states how many cards and entries will move to Uncategorized. There is no other choice in the dialog: deleting a category never deletes its items. Removing the items themselves stays a separate act.
- Each moved item has its revision increased, a moved card gets one Card Activity record ("category deleted, moved to Uncategorized"), and clients receive the usual change events so open views refresh.
- The deleted category's name is remembered so the one-time Google importer does not create it again. A later manual re-import skips a Google calendar or task list whose category name the user deleted, and does not re-import its entries.
- The same deletion is available from the board's category management and from the category list beside the calendar.

## Consequences

Deleting a large category moves its items into Uncategorized and does not shrink the calendar. A user who wants those entries gone still has to remove them separately, so the importer's output stays noisy until a bulk delete exists. That is deliberate here: removing the folder and removing the contents are different intents, and the second cannot be undone.
