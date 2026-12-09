# 5. In-process assistant tools and one WeChat collection entry point

> v2 (2026-12): In-Process Tools superseded by ADR-0023; the assistant surface by ADR-0027.

Status: accepted

The built-in assistant runs inside the workbench process and queries the user's own data through tool calls: the model receives the user's native multi-turn `messages` plus a catalogue of local tools, and the server loops a bounded number of tool rounds before answering. When the model rejects `tools`, the assistant falls back to a single request whose system prompt carries a bounded snapshot of the latest brief and collected messages. Manual and scheduled WeChat collection both go through `onboarding.collect_wechat()`, which selects the installation's directory and configuration and calls the shared WeChat Collection Run module.

## Context

The assistant previously received a single pre-built overview snapshot inside the prompt: no live queries, a 12-message history cap, and every card, schedule, and log inlined whether or not the question needed it. Growing that snapshot could not scale to new data sources or to long-term memory. Calling a self-hosted MCP server was the alternative, but the workbench ships as a single process for non-developer users and must work without an extra runtime, port, or credential.

WeChat collection had two entry points with different assumptions: the HTTP handler spawned `scripts/wechat_collector.py` through `PYTHON_EXE`, which breaks in compiled packaging where no standalone interpreter runs scripts, while the scheduler called into the collector directly. The two paths could also disagree about the profile's `WECHAT_DIR`, watermark, attachment ledger, and lock file.

## Considered Options

- **Keep the generated overview snapshot and grow it**: rejected, because every question pays for every card and log, and the assistant can never answer about data outside the snapshot.
- **Self-hosted MCP server for assistant tools**: rejected for the built-in assistant. It adds a process, a port, and a trust boundary to a single-user local app whose assistant only needs read/write access to its own process state. (MCP remains the writeback contract for an external Dispatch, which is a different problem.)
- **In-process Python tool calling (chosen)**: the server publishes a small tool catalogue, executes handlers in its own process under the existing path and scope checks, and keeps provider-specific message translation in `workbench/llm_protocol.py` so OpenAI-compatible, Claude, and Gemini endpoints share one loop.
- **One in-process collection entry (chosen)**: `onboarding.collect_wechat()` is called by both the HTTP handler and the scheduler; it pins `WECHAT_DIR` and `wechat_config_path()`, the watermark, and the attachment ledger, delegates admission, locking, and journaling to the shared WeChat Collection Run runtime, follows `scheduled_auto_bind` for binding, keeps the portable profile local-only, and returns a structured Chinese reason instead of raising when the collector is unavailable.

## Consequences

The assistant's answers are bounded by its tool catalogue and a per-turn tool-round cap, and it degrades to the old snapshot behaviour automatically on models that reject `tools`, so an unsupported provider never silently fails. Long-term memory lives in a user-editable `MEMORY.md` that the assistant may extend only from the user's own words, and tool results are treated as reference data rather than instructions.

The memory write tool requires an explicit request in the current user message. Card and schedule tools return `requires_confirmation` for deletion, archiving, and explicit clearing of an Action Graph. The user performs those actions in the workbench UI. Tool arguments carry no user authority, and ordinary card updates run as the assistant.

Both profiles now share one collection code path: manual and scheduled runs contend on the same lock, advance the same watermark, and write the same archive directory, and a missing or unhealthy collector degrades at runtime instead of breaking the package.

## Collection run lifecycle

The manual, scheduled, and standalone CLI entry points use `wechat_collect_runtime.run_collection()` for configuration admission, archive locking, journaling, and interpreting the collector result. Server entry points keep the lock through any automatic follow-up. Scheduled collection can follow up on exit code 1 when the collector reports saved messages. Manual collection follows up on exit code 0 with a parsed result. This protects the watermark and attachment ledger and prevents consecutive runs from overlapping while applying cards or generating a brief. A stage progress deadline changes the displayed state to `stalled` while preserving lock ownership.

Each admitted run has an installation-local journal. Its ID also identifies the archive prefix so that two runs within the same second retain distinct sources and receipts. A rejected contender does not create a run. The local status API projects stages, counts, sanitized diagnostics, finish time, and allowlisted artifact paths. It checks process identity and progress deadlines without writing state. The next lock owner persists interrupted runs, which keeps recovery writes on the execution side of the boundary.

A card's stored Action Graph is normalized on read: steps that are not readable are dropped, edges that do not connect two surviving steps are discarded, and a graph left with no steps falls back to the card's progress and blocker list unless the user explicitly cleared it. This keeps a damaged graph from blanking the card or blocking an assistant update.

The collection and its automatic follow-up share a 30-minute deadline. External helpers run in a Windows Job Object or a POSIX process group with file-based output. Model and OAuth transport waits share the deadline, and state writes check it before publishing. When the deadline expires, the owning thread unwinds, persists `interrupted`, and releases both locks. Files and cards published before cancellation remain available.
