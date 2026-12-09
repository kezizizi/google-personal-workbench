---
status: proposed (v2; accepted once the v2 spec is approved)
---

# 24. One Inbox; every candidate needs the user's confirmation

WeChat collection, pasted text, the Built-in Assistant and manual capture each had their own path to cards and schedules, and WeChat "auto apply" changed cards without review, matching targets by fuzzy name similarity. v2 routes every source into one Inbox of Import Candidates. Nothing reaches a card or the calendar until the user confirms it, and confirmation lands it in one step as a Calendar Entry, a new Action Card, or progress appended to a chosen card. Auto apply is deleted.

## Consequences

Supersedes the auto-apply part of ADR-0009 and the acceptance-then-promotion flow of ADR-0011. Suggested targets are still computed, but only as a pre-selection the user sees.
