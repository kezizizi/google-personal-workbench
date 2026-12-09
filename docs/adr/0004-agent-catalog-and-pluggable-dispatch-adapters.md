# 4. Agent Catalog SSOT and Pluggable Dispatch Adapters

> v2 (2026-12): Partly superseded by ADR-0022 (only Orca and the Built-in Runner remain) and ADR-0021 (Drive mirror removed).

Status: accepted

The Agent Catalog and adapter design remain active. [ADR 0007](0007-conpty-sessions-and-wave-orchestration.md) replaces the original Orca adapter with local Dispatch Sessions and removes the Orca-specific catalog fields.

Unify execution assistant definitions in a single `AgentCatalog` registry, decouple dispatch prompts from internal HTTP/CSRF endpoints in favor of MCP/CLI/Receipt contracts, and introduce a pluggable `DispatchAdapter` layer so open-source users can dispatch without requiring Orca.

## Context

Previously, execution assistants were defined across seven separate places (`config.py`, `onboarding.py`, `server.py`, `orca_models.json`, `onboarding.js`, `app.js`, and `action_canvas.js`) with mismatched keys (`Codex CLI` vs `Codex`), causing UI compatibility warnings to drop entries, local-agent classification to miss `Cursor`/`Kimi`/`Gemini`, and prompts to leak internal enums (`in_progress`) and CSRF-blocked HTTP endpoints (`POST /api/projects/upsert`). Furthermore, `orca_service.py` was the only automated dispatch backend, leaving users without Orca on Windows, macOS, or Linux with manual copy-paste only.

## Considered Options

- **Keep Orca-only dispatch and patch individual alias maps**: rejected because cross-host open-source users rarely pre-install Orca, and duplicated assistant lists repeatedly drift.
- **Introduce `AgentCatalog` SSOT + `DispatchAdapter` + MCP/CLI/Receipt contracts (chosen)**:
  - `AgentCatalog` separates LLM API Providers (for built-in summarization/prompt optimization) from Execution Assistants, driving settings, onboarding, capability briefs, CLI detection, and Orca mappings from one source.
  - Dispatch prompts omit internal HTTP endpoints, CSRF tokens, and raw enum names; writebacks flow through MCP tools, a local CLI wrapper, or structured Dispatch Receipts parsed by `/api/handoff/save`. (2026-12: that route was removed in #21; see ADR-0019.)
  - `DispatchAdapter` abstracts Local CLI, MCP pull/writeback, Clipboard/DeepLink, and Orca as interchangeable backends.

## Consequences

All existing `ALLOWED_AGENTS`, `LOCAL_AGENTS`, `PUBLIC_ASSISTANTS`, and `ORCA_SUPPORTED_AGENTS` constants derive from `AgentCatalog` for backward compatibility. Non-Windows installations also gain a local credential fallback so built-in model settings work across Windows, macOS, and Linux.

Agent-specific invocation commands belong in the catalog, including commands reserved for structured chat; generic CLI dispatch keeps its established command preference. The Antigravity card-chat adapter uses `agy` with JSON streaming and native conversation IDs.

### MCP writeback

The MCP client launches with the Workbench instance's profile, data directory, and port.
When the server is listening, it applies MCP updates via the existing CSRF-protected
project endpoint under the server's state lock. An offline MCP client uses local atomic
writes after a refused connection. HTTP errors and timeouts propagate to the caller,
including when the outcome of a submitted write is uncertain. A dispatch-scoped context
exposes the selected steps, and a step update that supplies the dispatch ID must stay
within that dispatch's card and selection.

### Dispatch envelope Drive mirror

When `build_deeplink_envelope` or `send_local_cli_dispatch` writes a dispatch envelope (`<dispatch_id>.md`) to `DISPATCH_ENVELOPES_DIR`, it also attempts a best-effort upload into Google Drive's `05_dispatch_logs` folder (`drive_layout.upload(path, "dispatch_logs")`) only when `GOOGLE_ENABLED`, `DRIVE_ENABLED`, and `google_oauth.available("drive")` are all true, and neither `TEST_MODE` nor a local-only card (`local_card_only`) applies. Drive upload failures are logged as warnings and never block or fail the local dispatch.
