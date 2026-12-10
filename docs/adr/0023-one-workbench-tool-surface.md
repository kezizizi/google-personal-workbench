---
status: accepted
---

# 23. One Workbench Tool surface for the Built-in Assistant and MCP

> Amended by ADR-0039: the user may opt in to an Assistant Connection, which writes one MCP entry with a Standing Token into an assistant's own config on explicit click. By default (no entry installed) everything below still holds.

The Built-in Assistant and external assistants used two different tool sets (the Built-in Assistant's in-process tools versus four MCP tools) with separate rules, and the MCP server wrote by scraping the page's CSRF token or, when the server was down, by writing files directly. v2 defines each Workbench Tool once, with one schema and one permission check, and exposes the same set in-process to the Built-in Assistant and over a stdio MCP server to dispatched assistants.

## Decision

- The MCP server is a thin client of the running workbench. It authenticates with a Dispatch Grant: a token minted per Dispatch, limited to that card and its selected steps, revoked when the Dispatch ends. There is no offline write path; if the workbench is not running the tool call fails.
- The MCP server is supplied when the Built-in Runner launches an assistant, through that assistant's command-line MCP configuration. The workbench no longer edits assistants' own config files.
- Every tool call is idempotent by call id and is recorded as Card Activity.
- Orca sends the grant only to the Lead Assistant. The workbench archives the Dispatch Brief and launch prompt with the grant redacted. Once the grant expires, the workbench rejects tool calls, including retries.

## Consequences

Supersedes ADR-0010 (MCP Bindings) and the In-Process Tool definitions of ADR-0005. Orca's launch command takes no per-launch MCP configuration, so an Orca-launched assistant reaches the same Workbench Tools through a small internal tool command that it runs inside its own session, with the Dispatch Grant given in its prompt. The command opens no window and edits no config. Every process the workbench itself starts (assistants, the MCP server, the collector) is started without a visible console window.
