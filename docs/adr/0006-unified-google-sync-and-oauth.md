# 6. Unified Google sync, non-destructive merge, and opt-in Drive attachments

> v2 (2026-12): Superseded by ADR-0021.

Status: superseded by ADR-0008

Move Google Calendar, Tasks, and Drive access onto one open-source runtime,
`workbench/google_oauth.py`, for both the `portable` and `private` profiles. The
runtime keeps the existing process contract: `WORKBENCH_PORT` still selects the
listening port and OAuth redirect, `WORKBENCH_DATA_DIR` still owns all runtime
state, and a legacy `config/google_config.json` is still honored when present.
The `private` profile no longer depends on a separate closed-source Google sync
path; the legacy Calendar/Tasks CLIs remain only as a fallback adapter.

## Context

The private profile used to reach Google through product-specific `gcalendar`
and `gdrive` plugin binaries plus a fixed `google_config.json` with eight
calendars, eight task lists, and one category map. The open-source profile had
no Google path at all. That split produced two implementations of the same
merge rules, made OAuth errors impossible to diagnose consistently, and let
Drive merges resurrect cards the user had already removed locally.

At the same time, the single-calendar/single-list model did not survive contact
with real use: users keep multiple calendars and task lists and expect each
container to map onto a workbench category. Full re-reads of a 14-day window on
every refresh were slow and occasionally raced with local edits.

## Decision

### One runtime, compatible configuration

- `google_oauth.available()` is the single capability gate for Calendar, Tasks,
  and Drive; `config.get_gcalendar_bin()` / `get_gdrive_bin()` return the
  in-process adapter names and `run_cmd()` routes them to the adapter.
- Both profiles resolve the same preference keys (`google`, `schedule_mode`,
  `google_source_category_map`) and the same saved OAuth bundle. Existing
  `WORKBENCH_PORT`, `WORKBENCH_DATA_DIR`, and `google_config.json` files keep
  working; the file is parsed for compatibility and never rewritten.
- The profile still controls data placement and onboarding, not the Google
  protocol.

### Productized container mapping and incremental sync

- Calendars and task lists become a live inventory. A container is resolved by
  explicit ID, then by `kind:container_id`, container ID, or source name in
  `google_source_category_map`, then by the configured default, then by the
  legacy name map.
- Calendar events are fetched per calendar with a persisted `syncToken`. A
  `410` from Google is surfaced by the adapter as `sync_token_expired`; the
  sync layer drops that token and refetches the rolling 14-day window before
  storing the new `nextSyncToken`.
- Tasks are fetched with `updatedMin` set to the previous successful fetch
  start, plus `showCompleted=true` and `showHidden=true`. Incremental rows are
  merged into the cached task list instead of replacing it, so a task missing
  from an incremental page is not treated as deleted.
- When no token exists yet, Calendar uses the bounded `timeMin`/`timeMax` window
  and Tasks uses the normal upcoming query. Tokens are only trusted while the
  OAuth generation is unchanged.

### Non-destructive conflict preservation

- Every linked card records `last_synced_at`; each remote row contributes an
  `updated` timestamp. Remote changes newer than the last sync win for the card
  title, background, goal, time, and location. Older remote text never silently
  overwrites newer local text.
- Whichever side loses a changed text field is appended to the card's
  `completed` log with a timestamped note (for example "覆盖前的背景：…"), so no
  user-authored text is discarded. Progress items are unioned rather than
  replaced, and Drive merges follow the same union rule.
- A card status of `done` on the remote Tasks side marks the card done and
  records `remote_completed`, unless the user has already requested a reopen.

### Deletion tombstones and 90-day pruning

- Removing a card or unlinking its source writes the card ID to
  `deleted_projects` in `ACTIVE_PROJECTS.json` with an ISO timestamp.
- `merge_projects_docs()` unions local and remote tombstones, keeps the newest
  timestamp, and skips any remote project whose ID is tombstoned. A deleted or
  unlinked card therefore cannot be resurrected by a Drive pull, including from
  another device.
- Tombstones are pruned after 90 days (`DELETED_PROJECT_TTL_DAYS`). Once a
  tombstone expires, a remote copy of the same ID is allowed again; this bounds
  metadata growth without making deletion permanent at the storage layer.

### 取消上版 versus 删除

- **取消上版** (`unlink_source`) removes the Action Card from the board, leaves
  the Google Calendar event or Task untouched, and records a Tombstone so the
  next Drive merge cannot promote it back.
- **删除** (`delete`) is remote-first. The server deletes the linked Google
  source before removing the card. A `404` or `410` from Google means the source
  is already gone and counts as success; any other failure returns
  `502 remote_delete_failed` and keeps both the card and local state. The UI
  asks for confirmation the first time, and
  `skip_delete_remote_confirm` suppresses that prompt after the user opts out.
  `force_local_only=true` is the explicit escape hatch that deletes only the
  local card after a remote failure.
- A shared Google Task that is still linked from another card is never deleted
  from under that other card; the server refuses with a conflict.
- Reopening a card whose linked Task was completed (`done -> in_progress`)
  clears `remote_completed` and sets `reopen_remote_pending`. The next source
  sync issues a `needsAction` update; legacy Task CLIs that cannot reopen are
  skipped with a warning instead of silently dropping the request.

### Opt-in Drive attachment upload

- `drive_upload_attachments` defaults to `False`; no card attachment leaves the
  machine unless the user turns it on. `drive_attachment_max_mb` sets the size
  ceiling (default 10 MB, clamped to 1-100 MB).
- When enabled, card attachments upload to `06_attachments/<card_id>/` under the
  configured Drive root. Each file is hashed with SHA-256; the hash is stored in
  the card's `drive_attachments` metadata and reused to skip duplicate uploads
  across retries and restarts. Drive-side names stay unique and stable by
  prefixing a truncated hash.

### 7-day Testing OAuth expiry mitigation

Refresh tokens issued by a Google Cloud OAuth client whose publishing status is
**Testing** expire after 7 days, which surfaced as a sudden `invalid_grant` and
made a working workbench look broken.

- The adapter never converts `invalid_grant` into a generic failure: the token
  endpoint error body is passed through, classified as `auth_revoked`, and shown
  with a reauthorization hint and action.
- The saved bundle records `authorized_at`; the health snapshot warns from day
  five with guidance to publish the OAuth app **In Production** (or use an
  Internal/Workspace app) so refresh tokens stop expiring weekly.
- Reauthorization is one click and reuses the saved desktop client credentials.
  `begin()` falls back to the saved `client_id`/`client_secret` when no new
  client JSON is uploaded, so the user does not re-download or re-paste the
  client file.

## Consequences

- One place owns Google request shapes, pagination, token refresh, and error
  translation; the private and portable profiles now fail and recover the same
  way.
- Incremental reads reduce quota use, but correctness depends on persisting
  `sync_tokens` and treating `410` as an expected branch rather than an error.
- The `completed` log intentionally accumulates conflict notes; it is the
  audit trail that makes non-destructive merging visible to the user.
- Deletions are reversible only for 90 days of merge protection; after pruning,
  an old remote copy can return. Permanent deletion still requires deleting the
  Google source or the Drive copy.
- Attachment upload remains off by default, so enabling it is a deliberate
  privacy decision; size limits and hashes bound cost and duplicate work.
