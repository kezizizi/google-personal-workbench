# 9. Public WeChat archive destinations and operation status

Status: accepted

The collection endpoint used by the UI returns an operation ID immediately. The collection journal uses the same ID and records stage progress and outcomes. Analysis of an existing archive has its own operation and never writes the collection journal. Completed manual analysis results are cached on disk for the archive, while operation receipts live in server memory with a bounded retention: a receipt is served for one hour after it finishes and at most twenty finished receipts are kept, so an old operation ID reads as unknown rather than pinning results in memory for the life of the process.

Public installations use the same WeChat settings. Uploading original chat messages is off by default. The user explicitly saves that preference and selects a writable Drive destination through the existing OAuth connection. That destination must be owned by the user: a folder someone else shared stays writable but is refused, because the promise is that archives live in the user's own Drive. Selecting a destination alone leaves the upload preference untouched. Normal Markdown message archives are uploaded with a pre-generated Drive file ID saved locally before sending, so uncertain outcomes can be retried against the same ID. Local collection and the watermark can succeed even if that upload fails.

Attachment history read failures stay local to the affected session. The messages for that session already landed, so the run records the redacted reason as an attachment warning, marks the attachments stage failed, and still advances the watermark. Treating it as a run error would freeze the cursor and replay the same window on every later run.

Conversation rules are keyed by WeChat session ID. Archive-only sessions use a protected local subtree, excluded from model context, proposals, card creation, brief generation, attachment binding, and the public Drive destination. Legacy archive-only names retain that treatment during migration. Existing saved archives keep their original contents.

Watermark undo requires a matching run ID and expected end time under the archive lock. Only the most recent collection can be undone, and its local archive and any already applied results are preserved.
