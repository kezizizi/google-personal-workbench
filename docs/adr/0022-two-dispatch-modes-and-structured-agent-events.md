---
status: accepted
---

# 22. Exactly two dispatch modes, structured agent events, no terminal view

Dispatch had seven paths (fire-and-forget CLI, deeplink/clipboard, Orca, PTY and headless sessions, Waves, coordination, card chat) and three ways of writing results back (MCP, parsed receipt text, artifact scanning). v2 keeps two modes and one write-back path:

- **Orca Dispatch**, when Orca is installed: the workbench sends one task package to the Lead Assistant in an Orca workspace; Orca owns worktrees, processes and monitoring.
- **Built-in Runner**, with nothing extra installed: the workbench starts the four supported assistants (Antigravity, DeepSeek Harness, Codex, Claude Code) in their headless structured-output modes, records their Agent Events, and renders them as a readable timeline.

Both modes write back through Workbench Tools. The Built-in Runner uses MCP. Orca uses the internal tool command described in ADR 0023.

## Decision

- Assistant state comes only from structured Agent Events (turn started, tool call, file change, message, turn ended). Terminal text is never parsed for status. The terminal view is removed.
- A multi-assistant Dispatch names one Lead Assistant. In the Built-in Runner the Lead starts the other assistants itself through a workbench tool (`start_assignment`) and collects their results; in Orca it uses Orca's own orchestration. Waves are deleted; the former workbench-owned coordination protocol is replaced by this Lead-driven flow.
- Only the Lead Assistant can start assignments; an assignment cannot start further assignments, and at most three assignments of one Dispatch run at once.
- If the workbench restarts while a Built-in Runner Dispatch is running, its sessions are marked interrupted and offered for resumption through the assistant's native session; the queue survives the restart.
- Dispatches run in the Execution Directory by default; a git worktree is optional. A Directory Lease is held by a whole Dispatch (Lead and the assignments it starts); a second Dispatch for the same directory waits in a queue.
- Orca Dispatches do not take a Directory Lease. The Lead Assistant receives the Dispatch Brief with a scoped grant and submits its conclusion with `end_dispatch`. The user can also end the Dispatch from the card's dispatch log. Either action records Card Activity and revokes the grant. Its 24-hour expiry is the fallback. Workbench settlement leaves the Orca session under Orca's control.
- Assistants get full permissions by default. Plan-first uses each assistant's native read-only or plan mode rather than a text instruction.
- The Agent Catalog shrinks to the four assistants above. Claude Code and Codex already offer the needed structured output, per-launch MCP configuration and plan/read-only modes; Antigravity and DeepSeek Harness are verified in a spike before the runner is built on them.

## Consequences

Supersedes ADR-0007 (Waves and ConPTY sessions as a user surface), ADR-0012 and the non-Orca adapters of ADR-0004. Dispatch Receipts, receipt ledgers and artifact discovery are deleted; artifacts are registered by the assistant through a tool.

## v2.0 implementation sequence

Issue #31 removes Waves, clipboard and deeplink dispatch, untracked local CLI dispatch, text receipt reconciliation, automatic artifact discovery, and the Workbench terminal view. Orca launches and current headless conversations remain available until the Built-in Runner work in v2.1. Historical session metadata and dispatch history stay readable.

## v2.1 implementation notes (Lead Assistant assignments)

A multi-assistant Built-in Runner Dispatch is started with the member list and a mandatory Lead; the workbench launches only the Lead. The Dispatch id is the Lead Run's id. An assignment is a further Run with `role: assignment`, `dispatch_id` (the Lead's), `parent_run_id` and its `instruction`; the Lead is `role: lead` with the member list in `team`. Grants carry the Run that holds them, so finishing one Run revokes only its own token, while `end_dispatch` revokes the whole Dispatch and interrupts assignments still running.

`start_assignment` and `read_assignments` need the `dispatch:lead` scope, which only the Lead's grant has. An assignment's grant is read/write only (no `ask_user`, no `end_dispatch`, no lead tools), so nesting is refused by the permission check and again by the runner. The limit of three is counted per Dispatch under the runner lock. A Plan-first Lead cannot start assignments. The Lead's timeline records `assignment_started` (agent, instruction, steps) and `assignment_ended` (state, conclusion); Card Activity records the same. The runner exposes `_on_dispatch_started` and `_on_dispatch_idle` as the seam where the Directory Lease (held by the whole Dispatch) is taken and released.

## v2.1 implementation notes (Claude Code and Codex)

A **Run** is one launch. Agent Events and the Run record live in the Store (`agent_events`, `runs`) and are pushed on the existing event stream. Claude Code is launched with `-p --input-format stream-json --output-format stream-json`, so a follow-up sentence goes straight into the running process; Codex has no live input, so a follow-up is queued and delivered with `exec resume` once the turn ends. The MCP configuration is passed per launch (Claude: a file in the run directory, removed when the process exits; Codex: `-c mcp_servers.*`) and the Dispatch Grant token is minted per turn and revoked when that process exits; it is never stored in the Run record. On restart, Runs still marked running become interrupted and can be resumed.

## v2.1 implementation notes (Antigravity and DeepSeek Harness)

Antigravity uses [ACP v1 over stdio](https://agentclientprotocol.com/protocol/v1/prompt-turn). Each turn starts a process and shares the Workbench MCP server through `session/new` or `session/load`. A follow-up queues until the current prompt ends, then loads the same native session with a fresh Dispatch Grant. Plan-first enables ACP's `--sandbox`, declines permission requests, and selects the native `plan` mode when the session advertises it. The ACP subcommand accepts `--sandbox`; the probe's `--mode plan` flag applies to print mode.

DeepSeek Harness reads a one-shot task from stdin and emits structured events via its headless profile. The runner injects MCP through a temporary `--patch` file and removes it when the process exits. Plan-first selects the `read-only` permission preset with approval policy `never`. A queued follow-up starts a new process with `--session-id` and a fresh Dispatch Grant.
## v2.1 implementation notes (same-directory queue and restart recovery)

The Directory Lease is not stored separately: a Dispatch holds a directory while any of its Runs (Lead or assignments) is `running` there, and the key is the normalized directory path. `_admit` runs before every first launch or resume: a free directory starts the Run at once; a directory held by another Dispatch, or with Runs already waiting, puts the Run in state `queued` with `queued_at` (nanosecond clock, so order survives restart), the text to send and whether it is a resume. `_on_dispatch_idle` (no running Run left in the Dispatch) starts the head of the queue and renumbers `queue_position` (1 = next), pushed as ordinary `run_state`. Interrupting a queued Run cancels its place; a cancelled Run that never started is re-queued with its original prompt by `resume`. Queue and Run state live in the `runs` table, so on restart Runs still `running` become `interrupted` (`restart_interrupted`, resumable through the native session id), queued Runs stay queued, and once everything is marked the head of each queue starts. An isolated workspace is a detached `git worktree` under the Data Dir (`isolate` at start, default off); it is kept after the Run so its changes can be reviewed.
