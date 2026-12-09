# Dispatch v2 backend API

This document describes the Dispatch surface only. The authoritative, frozen inventory of every HTTP and WebSocket route is `workbench/tests/api_routes.snapshot`, checked by `workbench/tests/api_routes_test.py`; when the two disagree, the snapshot and `server.py` win.

Use the Workbench's loopback origin for HTTP, WebSocket, and SSE. The server checks the loopback peer, expected installation Host, and Origin when present. Cross-site requests are rejected. Every POST requires `Content-Type: application/json` and the `X-CSRF-Token` from the `workbench-csrf` meta element in the served page. Send `{}` for mutations without parameters. HTTP actions run in the local installation's data directory and are independent of the legacy dispatch history.

Agent names, IDs, and aliases resolve to the same catalog entry. `GET /api/overview` exposes `agent_catalog` with `pty_command: string[]`, `resume_args: string[]`, `models: string[]`, `default_model`, `efforts: string[]`, and `default_effort` for each agent. Empty arrays indicate unavailable templates. An empty `default_model` or `default_effort` means the local CLI configuration is used and no flag is forced. Actual executables resolve on the server from the catalog, with supported Windows npm shims resolved directly to their targets. The API accepts prompt text and terminal input. Launch arguments, environment, and executable paths are controlled by the backend.

`GET /api/dispatch/adapters` reports generic local CLI availability as `local_cli.agents[name].state`. Agents with `structured_chat` also include `structured_chat_state` and its matching command/path fields; card chat and coordination use this separate result without changing generic CLI dispatch selection.

## Dispatch Sessions

| Method and path | Request JSON | Success JSON |
| --- | --- | --- |
| `POST /api/sessions` | `SessionCreate` | `201 Session` |
| `GET /api/sessions` | optional `?include_closed=1&states=running,idle` | `200 { "sessions": Session[] }` |
| `GET /api/sessions/{id}` | | `200 Session` |
| `GET /api/sessions/{id}/conversation` | | `200 { "turns": [{ "turn": number, "prompt": string, "reply": string }] }` |
| `GET /api/sessions/{id}/coordination` | | `200` coordination and worker states for a coordinating session |
| `POST /api/sessions/{id}/coordination/retry` | `{task_number?: number}` | `200` updated coordination |
| `POST /api/sessions/{id}/coordination/approve` | `{instructions?: Record<string, string>}` | `200` updated coordination |
| `POST /api/sessions/{id}/coordination/replan` | `{}` | `200` updated coordination |
| `POST /api/sessions/{id}/handoff` | `{ "agent": string, "summary": string, "paths": string[] }` | `201 Session` |
| `POST /api/sessions/{id}/continue` | `{ "prompt": string, "plan_mode"?: boolean }` | `200 Session` |
| `POST /api/sessions/{id}/continuation` | `{ "prompt": string, "agent": string, "model": string, "effort": string, "confirmed"?: boolean, "turn_index"?: number, "history"?: string }` | `200 { "confirmation_required": true }`, `201 { "session": Session, "created": true }`, or `200 { "session": Session }` |
| `POST /api/sessions/{id}/input` | `{ "data": string, "submit"?: boolean }` | `200 { "ok": true, "bytes_written": number }` |
| `POST /api/sessions/{id}/resize` | `{ "cols": integer, "rows": integer }` | `200 { "ok": true }` |
| `POST /api/sessions/{id}/cancel` | `{}` | `200 { "ok": true, "interrupted": boolean }` |
| `POST /api/sessions/{id}/close` | `{}` | `200 Session` |
| `POST /api/sessions/{id}/artifacts/attach` | `{ "paths": string[], "project_id"?: string }` | `200 { "ok": true, "project_id": string, "attached": string[], "added": string[] }` |

```ts
type SessionCreate = {
  agent: string
  workspace_dir?: string
  project_id?: string
  node_ids?: string[]
  prompt?: string
  mode?: "pty" | "headless"
  isolate_worktree?: boolean
  plan_mode?: boolean
  model?: string
  effort?: string
  conversation?: boolean
  assignments?: { agent: string; task: string }[]
  request_id?: string
}

type SessionState = "running" | "waiting_input" | "idle" | "done" | "failed" | "interrupted" | "closed"
type Artifact = { path: string; change: "created" | "modified"; size: number; mtime_ns: number }
type Receipt = { progress: string; next_action: string; blocker: string; output_body: string }
type ReceiptReconciliation = {
  status: "applied" | "skipped" | "failed"
  reason: string
  ignored: string[]
  updated_nodes: string[]
}
type Session = {
  session_id: string
  agent: string
  project_id?: string | null
  node_ids?: string[]
  workspace_dir: string
  source_workspace_dir: string
  mode: "pty" | "headless"
  isolate_worktree: boolean
  plan_mode: boolean
  state: SessionState
  turn_index: number
  native_session_id: string | null
  model: string
  effort: string
  closed: boolean
  created_at: string
  updated_at: string
  started_at: string
  finished_at: string | null
  exit_code: number | null
  error: string
  orphaned?: boolean
  last_summary: string
  receipts: Record<string, Receipt>
  receipt_reconciliations?: Record<string, ReceiptReconciliation>
  artifacts: Artifact[]
  turn_log_offset: number
  argv: string[]
  resume_argv: string[]
  plan_args: string[]
  use_adapter: boolean
}
```

- Use an existing absolute `workspace_dir` or pass an Action Card's `project_id` to use its saved workspace. An explicit workspace takes precedence. Nonempty `node_ids` require the card and every selected node must exist. Only the selected steps and their internal relations are added to the prompt.
- Session mode defaults to `pty`. Both flags default to false. `plan_mode` adds an instruction to wait for approval before acting. Worktree isolation requires a Git repository with a commit and starts the process in a detached worktree. The source workspace and worktree are recorded separately.
- Antigravity card chat and coordination use the local `agy` CLI with JSON streaming and native conversation IDs. The assistant must be selected in Settings. Workbench-launched headless sessions run with full tool access: AGY adds `--dangerously-skip-permissions`, Codex adds `--dangerously-bypass-approvals-and-sandbox`, and DeepSeek always receives an explicit `--patch` overlay with `danger-full-access` and `approval: never`. Only a plan-first Dispatch keeps an agent-side read-only sandbox (and, for DeepSeek, a read-only overlay) until the plan is approved.
- AGY inherits the Workbench process's proxy environment. Keep local addresses in `NO_PROXY`, for example `localhost,127.0.0.1,::1`. On Windows, if the normal AGY profile stalls during startup, the operator can set `WORKBENCH_AGY_USERPROFILE` to an existing dedicated directory before starting Workbench. Only AGY card-chat subprocesses use that directory as `USERPROFILE`. They use its AGY settings and conversation files, so keep the path stable for continuations. The separate directory starts without the normal profile's user-level skills and MCP configuration.
- `model` and `effort` are optional explicit choices from the agent's catalog lists. When omitted, the backend passes no flag and the local CLI configuration wins. Codex accepts `--model` and `-c model_reasoning_effort=<effort>`; Claude accepts `--model` and `--effort`; Antigravity accepts `--model` (the slug encodes the reasoning variant, so it has no separate effort flag); DeepSeek's headless runner accepts `--model`. A value outside the catalog list is rejected with `400 invalid_request`.
- `idle` is an advisory display snapshot for a live interactive PTY only. A headless session stays `running` until it exits, so callers must not treat `idle` as completion. If a PTY cannot be stopped, the session becomes `interrupted` with `orphaned: true`; its saved PID and process identity remain available for a later cancel retry. Repeating `POST /api/sessions/{id}/cancel` on that orphan verifies and retries the saved PID, then clears it on success. Restart recovery refuses an unverified PID and reports a manual-cleanup error instead of staying `running`.
- Continue requires a nonblank prompt. It starts a new turn on an idle or input-waiting live PTY, or resumes a stopped conversation if the agent has a supported resume template and reported a native session ID. An `orphaned` session rejects Continue with `409 conflict` until a cancel retry or manual cleanup clears its saved PID; after cleanup the same Continue can resume normally. Input writes UTF-8 bytes to a live PTY in the current turn. Plain multi-character input auto-submits with Enter; single keystrokes stay raw. Set `submit: true` to force Enter or `submit: false` to keep the bytes untouched. Initial `prompt` input waits for the PTY to paint and settle before writing. Resize takes integer dimensions from 1 through 32767.
- Continuation is the card-chat variant for structured-chat assistants. It asks to resume the native conversation when the same assistant, account, model and effort still apply. When a new session is required the response is `200 {"confirmation_required": true}`; repeating the request with `confirmed: true` and the current `turn_index` starts the new session and returns `201 {"session": …, "created": true}`. A stale `turn_index` is rejected with `409 conflict`. Sessions that are not structured-chat reject Continuation with `400 invalid_request`.
- Cancel returns whether it interrupted a live process. The session reports `interrupted` after that process settles. Close is terminal and idempotent: it stops the live PTY, sets `state: "closed"` and `closed: true`, and removes the session from the default `GET /api/sessions` listing. Pass `include_closed=1` to list closed sessions, and `states=running,idle,waiting_input,done,failed,interrupted,closed` to filter. Restart also recovers active sessions as `interrupted`.
- `last_summary` is cleaned before storage: ANSI escapes, box-drawing frame characters, repeated blank lines, duplicate repaint lines, and repeated bottom TUI hint rows are removed.
- Artifact paths are relative to `workspace_dir`, with forward slashes. Attach links the selected, currently discovered files to a card by absolute path. For a card-bound session the target defaults to that card and must match it. For a standalone session supply a card. All paths must still resolve to regular files inside the session workspace. `attached` is the requested set and `added` is the subset newly linked. Repetition leaves one card link per path.
- Session creation returns the created session even when the process fails to start after allocation. Read `state` and `error` to distinguish a started process from a recorded launch failure. Session metadata and terminal bytes are stored in `DATA_DIR/runtime/sessions/{id}/meta.json` and `pty.log`. Artifact snapshots are turn-specific and receipt keys are decimal turn numbers. Timestamps are ISO 8601 strings.

## Card coordination

A multi-assistant `POST /api/sessions` with `assignments` starts a Coordinating Assistant first. Its conversation replies are an internal JSON protocol:

- `{"start":[{"number":N,"instruction":"…"}]}` starts the numbered assignments. Every started assignment must carry a nonblank `instruction` of at most 8000 characters; a reply that starts an assignment without one blocks the whole coordination instead of falling back to the assignment text.
- `{"follow_up":{"number":N,"message":"…"}}` asks a finished assignment to continue.
- `{"summary":"…"}` completes the coordination once every assignment is done.

The worker prompt is the Coordinator Instruction followed by the original Dispatch prompt, the assignment's delivery baseline, and the frozen scope. Each `assignments[].task` is that delivery baseline, not the final worker prompt.

A `plan_mode` Dispatch starts only the Coordinating Assistant. It replies `{"plan":[{"number":N,"instruction":"…"}],"summary":"…"}` covering every assignment, and the coordination enters `awaiting_plan` without launching workers. `POST /api/sessions/{id}/coordination/approve` starts it, accepting optional user-edited `instructions` keyed by assignment number (string keys); `POST /api/sessions/{id}/coordination/replan` asks for a new plan. Coordination states are `starting`, `coordinating`, `executing`, `awaiting_plan`, `awaiting_review`, `blocked`, and `interrupted`. The protocol stays internal: the UI renders translated plain-language text and never shows the raw JSON.

## Waves

| Method and path | Request JSON | Success JSON |
| --- | --- | --- |
| `POST /api/waves` | `WaveCreate` | `201 Wave` |
| `GET /api/waves` | | `200 { "waves": Wave[] }` |
| `GET /api/waves/{id}` | | `200 Wave` |
| `POST /api/waves/{id}/advance` | `{}` | `200 Wave` |
| `POST /api/waves/{id}/retry` | `{}` | `200 Wave` |
| `POST /api/waves/{id}/cancel` | `{}` | `200 Wave` |

```ts
type WaveTask = {
  title: string
  agent: string
  node_ids?: string[]
  isolate_worktree?: boolean
  prompt?: string
}
type WaveCreate = {
  workspace_dir?: string
  project_id?: string
  steward_agent: string
  auto_continue?: boolean
  stages: WaveTask[][]
}
type Outcome = {
  session_id: string | null
  agent: string
  state: SessionState | "cancelled"
  last_summary: string
  artifacts: (Artifact & { absolute_path: string })[]
  receipts: Record<string, Receipt>
  error: string
  workspace_dir?: string
  source_workspace_dir?: string
  worktree_dir?: string | null
  merge_status?: "not_isolated" | "no_changes" | "pending_merge" | "not_started"
}
type WaveStage = {
  tasks: Required<WaveTask>[]
  worker_session_ids: (string | null)[]
  worker_results: (Outcome | null)[]
  steward_session_id: string | null
  steward_result: Outcome | null
}
type Wave = {
  wave_id: string
  workspace_dir: string
  project_id: string | null
  steward_agent: string
  auto_continue: boolean
  current_stage: number
  state: "running" | "reviewing" | "awaiting_user" | "awaiting_retry" | "done" | "cancelled" | "interrupted"
  stages: WaveStage[]
  artifacts: (Outcome["artifacts"][number] & { stage: number; task_title: string; session_id: string | null })[]
  merge_status: "not_isolated" | "no_changes" | "pending_merge"
  created_at: string
  updated_at: string
  error: string
}
```

- Provide at least one stage with at least one task. Titles and agent names must be nonblank. Workspace and scope rules match Session creation. `current_stage` starts at 0. `auto_continue` and task isolation default to false.
- Each stage starts concurrent headless workers. Worker IDs and results follow task order. A worker settles only in `done`, `failed`, `interrupted`, or `cancelled`; a headless `idle` is not an outcome. After all workers settle, a failed or interrupted worker blocks the stage before Steward launch. Otherwise the backend captures that stage's results and launches a headless Steward in the source workspace. A launch failure without an allocated session has a null ID and a failed outcome.
- A worker outcome for an isolated task includes its absolute `workspace_dir`, `worktree_dir`, `source_workspace_dir`, artifact `absolute_path` values, and `merge_status`. It is `pending_merge` when the worktree contains artifacts, `no_changes` when the isolated worker produced none, and `not_started` for a launch failure. A shared-workspace outcome is marked `not_isolated`. The Steward prompt receives the same read-only fields. The Wave-level `artifacts` and `merge_status` aggregate those stage outcomes.
- After the Steward settles, a Steward state other than `done` blocks progression. A blocked Wave enters `awaiting_retry` with a readable `error` and launches no next stage. `POST /api/waves/{id}/retry` is allowed only in `awaiting_retry` or `interrupted`; it clears the current stage's worker and Steward results and reruns only that stage. Before an interrupted stage is rerun, live shared-workspace workers are stopped and confirmed; if they cannot be stopped the request returns `409 conflict`. Running, reviewing, awaiting-user, done, and cancelled Waves also return `409 conflict`.
- After a successful Steward review, automatic continuation starts the next stage when configured and available. The next workers receive the preceding Steward report for reference. Otherwise the Wave enters `awaiting_user`. Advance revalidates the current stage and then starts the next stage or acknowledges the final stage and marks the Wave `done`.
- Cancel stops progression and interrupts live workers or Stewards from any stage. A cancelled Wave can be cancelled again to retry partially failed interrupts. A completed Wave is no longer cancellable. Wave snapshots persist in `DATA_DIR/runtime/waves/{id}.json`. Restart preserves `awaiting_user` and marks an in-flight Wave `interrupted`; it does not relaunch jobs.

## Dispatch receipts and idempotency

- A parsed `Dispatch Receipt` updates only its associated Action Card and the selected Action Graph steps. `progress` appends a completed entry and moves an active card to `needs_verification`. When `selected_node_ids` is nonempty, `blocker` may update only a selected step; `next_action` is recorded as ignored and the receipt never creates a node or edge outside the selected scope. Unselected steps are never overwritten. Reconciliation returns `{ status: "applied" | "skipped" | "failed", reason, ignored, updated_nodes }`; callers persist that result with the session turn or CLI run.
- Receipt application is idempotent on the durable key `(session_id, turn_index, receipt_hash)`. The ledger check and card/ledger writes share `STATE_LOCK`. The ledger persists in `DATA_DIR/runtime/receipt_reconciliation.json`, so replaying the same session turn after a restart does not duplicate card progress. A successful card update triggers the existing `sync_projects_to_drive_async()` debounce, which is a no-op when the Drive CLI is unavailable.
- `/api/dispatch/send` idempotency uses `(project_id, channel, client_key)` rather than a channel-only key. Successful responses are cached in memory for 300 seconds with a 256-entry cap; expired or evicted entries are dispatched again.
- A local CLI dispatch that exceeds its timeout terminates the entire child process tree (`terminate_windows_tree` on Windows, process-group kill on POSIX) and records `state: "failed"` with `exit_code: 124`.

## WebSocket and SSE

- `WS /ws/sessions/{id}` streams one session's output, state, artifacts, and receipts. Add `?replay=1` to receive up to the latest 65,536 raw bytes from `pty.log` first. Replay subscribes before taking the log snapshot and suppresses overlapping queued output. Use byte offsets to append data and detect gaps. Replay frames carry `replay: true` and omit `turn_index` because the bytes can span turns.
- `WS /ws/events` streams live session and Wave events for the installation. Session commands belong on the session socket. All application frames are UTF-8 JSON text. Standard WebSocket ping, pong, and close control frames are supported. Server ping frames are sent every 10 seconds.
- `GET /api/events/stream` returns `200 text/event-stream`. Each event has an `event: <type>` line and a `data: <JSON>` line containing the same object as the global WebSocket feed. Lines beginning with `:` signal connection establishment or heartbeat. Both global feeds are live subscriptions with bounded queues. On reconnect or `resync`, refresh Session and Wave data over REST and reconnect the session socket with replay if needed. The SSE feed uses named events and has no event IDs to resume.

```ts
type SessionCommand =
  | { type: "stdin"; data: string }
  | { type: "resize"; cols: number; rows: number }

type SessionEvent = { session_id: string; turn_index: number }
type DispatchEvent =
  | (SessionEvent & { type: "pty_output"; encoding: "base64"; offset: number; data: string })
  | { type: "pty_output"; session_id: string; encoding: "base64"; offset: number; data: string; replay: true }
  | (SessionEvent & { type: "state_change"; state: SessionState; exit_code?: number | null })
  | (SessionEvent & { type: "artifacts_found"; artifacts: Artifact[] })
  | (SessionEvent & { type: "receipt"; receipt: Receipt })
  | { type: "wave_state_change"; wave_id: string; state: Wave["state"]; current_stage: number; updated_at: string }
  | { type: "resync"; session_id?: string | null }
  | { type: "error"; code: string; error: string }
```

Decode `data` as bytes before passing it to the terminal renderer, since a UTF-8 character can span frames. As independent streams, session and Wave events can interleave on the global feed. Successful session commands have no acknowledgment frame. An invalid command produces a JSON `error` frame and leaves the connection open. Browser HTTPS origins, remote addresses, and cross-origin upgrades are rejected.

## Errors

Dispatch REST errors use `{ "code": string, "error": string }`. Shared HTTP validation errors contain `error` and may omit `code`. WebSocket upgrade checks run before any application frames. A bad upgrade can return a plain HTTP error response.

| HTTP status | Dispatch code | Meaning |
| --- | --- | --- |
| 400 | `invalid_request` | Invalid JSON, fields, workspace, scope, artifact selection, or unsupported resume. Also an invalid WebSocket handshake. |
| 403 | `forbidden` | Rejected loopback, Host, Origin, or CSRF check, or dispatch mutations disabled in test mode. |
| 404 | `not_found` | Unknown endpoint, session, Wave, card, missing artifact file, or CLI unavailable on PATH. |
| 409 | `conflict` | Current state prevents the operation, retry is not allowed in the current Wave state, worktree creation failed, or some Wave sessions could not be interrupted. |
| 413 | | Request body exceeds the server's JSON size limit. |
| 415 | | POST content type is missing or differs from `application/json`. |
| 426 | | WebSocket protocol version is unsupported. The response advertises version 13. |
| 500 | `internal_error` | Unhandled backend, process, or storage error. |

WebSocket framing issues close the connection with protocol error 1002, invalid UTF-8 1007, or message too large 1009. The message size limit is 16 MiB.
