---
status: accepted
---

# 21. Remove the Google integration entirely and build a local calendar

The Google Calendar, Tasks and Drive integration is deleted: OAuth, background refresh, field-level reconciliation, tombstones, remote caches, manual sync, the Drive card mirror, the Drive dispatch-log mirror and the collector's Drive upload. It accounts for roughly 15,000 lines across the backend and a steady stream of sync fixes, and the user needs none of what only Google provides (native mobile app, reminders, invitations, ICS subscriptions). In its place the workbench owns Calendar Entries and shows them in a Google-Calendar-like day/week/month view with lunar dates, colored calendars per category, an all-day row for to-dos, and drag to create, move and resize.

## Decision

- A Calendar Entry is either an Event (start/end or all-day) or a To-do (optional due date, done/not done). It is stored as structured fields, never as text encoded into a notes field.
- Recurrence supports exactly three rules: daily, weekly on chosen weekdays, monthly on a day of the month, with an optional end date and per-occurrence completion for to-dos. Anything richer is out of scope.
- The entry's start or due date is the earliest possible occurrence. The selected weekdays or monthly day determine which dates occur, and months without the selected day are skipped. The recurrence end date is inclusive.
- A repeating entry uses the workbench time zone at the time recurrence is enabled. Timed occurrences follow its local clock across offset changes. A nonexistent local time moves forward by the offset change. An occurrence keeps the same ID and To-do completion when viewed in another time zone.
- Calendar range queries use an inclusive start and exclusive end in the display time zone and include events that overlap the range. Editing and deleting a repeating entry applies to the series. A completion update applies only to its named occurrence date. Turning recurrence off clears the series' occurrence completion history.
- Categories are the calendars: each category has a color and a visibility toggle in the calendar, and the same categories organise the board. There is no separate calendar object.
- An Action Card may link to Calendar Entries. Linking never copies the card's fields into the entry, and an Action Card with a deadline appears on the calendar without becoming an entry.
- Board Promotion, Unlink Source and Tombstone are retired as concepts; they only existed to protect cards from a remote merge.
- Lunar dates come from a bundled 1900–2100 table, not a dependency.

## Consequences

Supersedes ADR-0006 and ADR-0016 and the Google parts of ADR-0008 and ADR-0004. The first start of v2 runs a one-time read-only import, as part of the data migration, that copies the user's Google calendars and task lists into Calendar Entries using the saved authorization (one category per Google calendar or task list, recurring items mapped when they fit the three rules and otherwise expanded); nothing is written to Google. The importer is the only Google code left in v2 and is removed in the following release. Settings offers a retry and the latest report. The importer refreshes the saved authorization and reads calendar and task data. Retired sync fields in existing records remain available to the data migration.

**v2.1 completion (#63):** the one-time importer, its Settings section and `POST /api/settings/google-import` were deleted in v2.1; the workbench no longer contains any Google code. Legacy markers (`meta.google_cutover`, `google_import.json`) are ignored, and the saved Google credential entry is left for the user to remove.
