# 16. Reconcile Google-linked Action Cards by field

> v2 (2026-12): Superseded by ADR-0021.

Status: accepted

## Context

A card update used to send its complete title and serialized notes, including when the edit only changed its Workbench category. Remote reconciliation used timestamps, silently retained some cleared fields, and treated a missing record in a bounded result as a proxy for deletion.

## Decision

- The Workbench records each changed Google field with its prior value and desired value when it saves a linked Action Card. OAuth reconciliation checks the current remote item and uses its version for the write. An already applied value confirms a pending operation without resubmitting it.
- Independent changes can proceed when another field on the same item is in conflict. Both values are shown until the user chooses. Applying Workbench's value uses the observed Google value as the next comparison point. Workbench notes on an event with attendees require confirmation.
- Workbench refreshes enabled OAuth Calendar and Tasks sources in the background. A bound source missing from a list is looked up by identity. These reads do not promote Google items onto the board.
- Local schedules require an explicit first upload. Once a schedule has a confirmed OAuth binding, the Google source is the visible primary source while the integration is available.
- Drive card synchronization has its own opt-in. It compares each card with the last Drive copy, keeps both values for conflicting fields, and requires a version for writes to an existing file. Its serialized state excludes machine-specific execution paths and per-device pending Google writes. The initial file is still created by the confirmed manual push.

## Consequences

- This narrows the background-sync restriction in ADR-0008 for already linked OAuth Calendar and Tasks sources. Initial upload of local items remains explicitly confirmed.
- A request with an unknown outcome leaves the edited fields pending so the worker can check the existing Google object before any retry.
- Calendar and Tasks retain their native field sets. Workbench classification and task workflow states need an explicit mapping or a separate state store.
