---
status: accepted
---

# 35. Read-only diagnostic timelines correlate events by dispatch or collection ID

Dispatch state is split between the built-in runner's events, card activity, and Orca launch receipts. The collection status page reports recent runs and the last state of each stage. Neither view can show the recorded sequence for an older run by ID.

## Decision

- Add a loopback-only `GET /api/diagnostics` lookup. Its dispatch view combines stored assistant events from the lead and its assignments with related card activity and the Workbench's Orca launch receipt. The Orca timeline covers events recorded by the Workbench. Orca retains its own execution history.
- Keep the collection's ordered stage transitions, progress updates, and failures in the existing per-run journal. Write each transition with the current state in one atomic update. Heartbeats continue to update the timestamp. Older journals provide the saved stage summaries.
- Redact diagnostic payloads at the read boundary, including legacy records. Redact new assistant events, dispatch-related activity, launch history, and collection errors before persistence. Keep a bounded assistant stderr tail in memory and use the redacted text when recording a failure. Operational values needed to launch or resume a dispatch remain in its execution state.
- Keep original Orca questions and replies in the dispatch message table for the active conversation. The activity entry carries the redacted preview. Both writes share one transaction. Activity from older versions remains readable. The built-in runner retains its open question in the run state while the assistant event stores the redacted text.
- Querying a timeline leaves the source records intact. Collection interruption inferred at query time stays in the response until the existing recovery mechanism persists it.

The settings area hosts the lookup and the operational screens show the appropriate identifier. The existing SQLite database and collection journal hold the records.
