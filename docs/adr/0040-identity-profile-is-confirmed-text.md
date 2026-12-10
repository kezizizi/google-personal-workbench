---
status: accepted
---

> Revised by [ADR 0044](0044-assistant-guided-scope-board.md): conversation names may inform a draft after the user consents to sending them; the saved text must still not be a conversation list.

# 40. The Identity Profile is one confirmed text

ADR 0033 required users to organize their identity into fields and offered an unconfirmed migration draft. New installations can start with an empty editor. A short description also keeps the recurring WeChat analysis context focused on the user's identity.

## Decision

- Settings starts with an empty text box. The confirmed text is stored as `{text, revision}`. Settings and the Built-in Assistant save through the same operation with the revision that was edited or drafted against. All new writes allow at most 500 Unicode code points.
- Reads render previously confirmed structured profiles as labeled text, including conversation roles, with the existing revision. The same text appears in Settings and in analysis. A successful save atomically replaces the old representation. Longer converted profiles remain intact until users choose how to shorten them.
- Each WeChat analysis uses the confirmed text verbatim, or `尚未填写` when empty. Unconfirmed text files are outside the Identity Profile boundary and remain on disk.
- The Built-in Assistant proposes a short editable replacement from information supplied by the user. Its drafting instructions exclude conversation lists. Pending structured proposals can still be reviewed as text. Learning Suggestions under ADR 0038 write their accepted changes into the same confirmed text.
- Settings exposes migration controls only when the migration preview reports work or a failure. Removal of a stored Google authorization is available when the corresponding credential is present.

## Consequences

A user can inspect and edit exactly what the model receives. Older installations keep all previously confirmed facts until they save a revised description. Every writer shares the length limit and version check.
