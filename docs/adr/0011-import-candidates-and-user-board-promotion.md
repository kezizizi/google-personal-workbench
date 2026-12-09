# Import candidates and user-controlled board promotion

> v2 (2026-12): Acceptance-then-promotion flow superseded by ADR-0024 and ADR-0021.

Status: accepted

Manual import and WeChat collection share durable candidate outcomes. Workbench collection analyzes eligible messages by default. The Automatic Organization setting authorizes application after complete collection and analysis. Incomplete runs and proposals that need confirmation enter review. Accepting a new event or task creates a Schedule Source and, when the corresponding integration is configured, sends the creation to Google.

A progress candidate can target an active Action Card or an unboarded Schedule Source. For a Google-backed source, applying or withdrawing progress updates the source's notes while preserving the other text. The OAuth adapter reads the current version before each conditional write. An uncertain result retains the original operation for readback before retry. A local source keeps its progress locally until it has a confirmed Google counterpart. Promotion carries the entry onto the new Action Card. Reviewers may change a candidate between a progress update, an activity, and a task, and choose a different progress target. A change to an existing schedule's dates, fields, or cancellation requires human review.

Board Promotion requires a user action from the existing pending list. A user can also choose Ongoing Work and explicitly create a local-only Action Card, with Google Drive export excluded as well as Calendar and Tasks creation. This supersedes the direct board creation behavior of the previous WeChat automatic landing in [ADR 0009](0009-public-wechat-archive-and-operation-status.md). Archive protection, collection receipts, analysis coverage, and watermark undo retain their existing purposes.

The workbench category and the Google destination of an imported Schedule Source are selected and persisted independently. The candidate UI shows the workbench category, which follows the source onto the board. The selected Google resource ID determines where the remote write goes.
