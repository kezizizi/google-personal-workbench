# Import candidates and user-controlled board promotion

Status: accepted

Manual import and opt-in WeChat automation share durable candidate outcomes. Accepting a new event or task creates a Schedule Source and, when the corresponding integration is configured, sends the creation to Google. Applying a progress candidate writes a specific update to an existing Action Card. These operations let automation capture clear commitments while the user controls which work appears on the board.

Board Promotion requires a user action from the existing pending list. A user can also choose Ongoing Work and explicitly create a local-only Action Card, with Google Drive export excluded as well as Calendar and Tasks creation. This supersedes the direct board creation behavior of the previous WeChat automatic landing in [ADR 0009](0009-public-wechat-archive-and-operation-status.md). Archive protection, collection receipts, analysis coverage, and watermark undo retain their existing purposes.

The workbench category and the Google destination of an imported Schedule Source are selected and persisted independently. The candidate UI shows the workbench category, which follows the source onto the board. The selected Google resource ID determines where the remote write goes.

See the [interaction and state transition design](../wechat-candidate-flow.md).
