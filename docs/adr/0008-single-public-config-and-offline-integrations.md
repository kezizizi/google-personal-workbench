# 8. Single public runtime and explicit integration gates

> v2 (2026-12): Google parts superseded by ADR-0021.

Status: accepted

## Context

The application had separate `private` and `portable` runtime branches. That split changed data placement, onboarding, Google access, and local schedule behavior. Google and Drive were also coupled to old configuration files and implicit refresh paths. A user who wanted local-only operation could not reliably keep all workbench data on the machine.

## Decision

- Keep one `public` runtime for source and packaged installs. Installation format may choose the default Data Dir, but it does not select business behavior.
- Store runtime configuration in `<Data Dir>/config/` using `workbench.json`, `google.json`, `wechat.json`, `tools.json`, and `memory.md`. Missing files use neutral defaults; JSON files are schema checked and atomically written.
- Treat legacy profile environment variables and legacy data paths only as migration inputs. Migration is explicit, idempotent, and supports dry-run; an existing destination is preserved.
- `google.enabled` gates every Google request and OAuth refresh. `google.calendar.enabled`, `google.tasks.enabled`, and `google.drive.enabled` gate their own services and take effect only while the master switch is on. No switch deletes credentials or container mappings.
- Enabling an integration does not trigger a background sync. Moving existing local schedules to Google requires a preview, explicit confirmation, an idempotency key, and a recorded per-item receipt.
- The Google Sync Runtime translates Schedule Source writes, decodes acknowledgments, and projects confirmed writes into the cache. Direct creation and confirmed manual push retain their own request and receipt records. Each records the destination and an unknown outcome before invoking the adapter. A valid item ID confirms creation, and an update must acknowledge the existing item ID.
- A definite rejection permits a retry through the original workflow. Direct retries retain the pinned request. Manual retries follow a new preview and confirmation. An unknown outcome blocks resubmission and calls for checking the original Google destination. Manual push leaves direct-write ledger entries to the direct workflow so it cannot bypass a pinned request or submit a second create for the same local row.
- Keep local schedules, cards, and briefs useful while Google is disabled. All local state remains under the Data Dir.

## Consequences

- There is one setup and settings contract for source and packaged installations.
- Google request paths must check the master and per-service gates at both capability discovery and adapter boundaries.
- Sync tests must verify request counts and local state, not only rendered status labels.
- A future change to defaults or conflict handling must preserve existing user data and retain a reviewable migration path.
