# Dispatch v2 backend API

Use the Workbench's loopback origin for HTTP, WebSocket, and SSE. The server checks the loopback peer, expected installation Host, and Origin when present. Cross-site requests are rejected. Every POST requires `Content-Type: application/json` and the `X-CSRF-Token` from the `workbench-csrf` meta element in the served page. Send `{}` for mutations without parameters. HTTP actions run in the local installation's data directory and are independent of the legacy dispatch history.

Agent names, IDs, and aliases resolve to the same catalog entry. `GET /api/overview` exposes `agent_catalog` with `pty_command: string[]` and `resume_args: string[]` for each agent. Empty arrays indicate unavailable templates. Actual executables resolve on the server from the catalog, with supported Windows npm shims resolved directly to their targets. The API accepts prompt text and terminal input. Launch arguments, environment, and executable paths are controlled by the backend.

## Dispatch Sessions

| Method and path | Request JSON | Success JSON |
| --- | --- | --- |
| `POST /api/sessions` | `SessionCreate` | `201 Session` |
| `GET /api/sessions` | | `200 { "sessions": Session[] }` |
| `GET /api/sessions/{id}` | | `200 Session` |
| `POST /api/sessions/{id}/continue` | `{ "prompt": string, "plan_mode"?: boolean }` | `200 Session` |
| `POST /api/sessions/{id}/input` | `{ "data": string }` | `200 { "ok": true, "bytes_written": number }` |
| `POST /api/sessions/{id}/resize` | `{ "cols": integer, "rows": integer }` | `200 { "ok": true }` |
| `POST /api/sessions/{id}/cancel` | `{}` | `200 { "ok": true, "interrupted": boolean }` |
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
}

type SessionState = "running" | "waiting_input" | "idle" | "done" | "failed" | "interrupted"
type Artifact = { path: string; change: "created" | "modified"; size: number; mtime_ns: number }
type Receipt = { progress: string; next_action: string; blocker: string; output_body: string }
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
  created_at: string
  updated_at: string
  started_at: string
  finished_at: string | null
  exit_code: number | null
  error: string
  last_summary: string
  receipts: Record<string, Receipt>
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
- Continue requires a nonblank prompt. It starts a new turn on an idle or input-waiting live PTY, or resumes a stopped conversation if the agent has a supported resume template and reported a native session ID. Input writes UTF-8 bytes to a live PTY in the current turn, including any Enter or control character the client supplies. Resize takes integer dimensions from 1 through 32767.
- Cancel returns whether it interrupted a live process. The session reports `interrupted` after that process settles. Restart also recovers active sessions as `interrupted`.
- Artifact paths are relative to `workspace_dir`, with forward slashes. Attach links the selected, currently discovered files to a card by absolute path. For a card-bound session the target defaults to that card and must match it. For a standalone session supply a card. All paths must still resolve to regular files inside the session workspace. `attached` is the requested set and `added` is the subset newly linked. Repetition leaves one card link per path.
- Session creation returns the created session even when the process fails to start after allocation. Read `state` and `error` to distinguish a started process from a recorded launch failure. Session metadata and terminal bytes are stored in `DATA_DIR/runtime/sessions/{id}/meta.json` and `pty.log`. Artifact snapshots are turn-specific and receipt keys are decimal turn numbers. Timestamps are ISO 8601 strings.

## Waves

| Method and path | Request JSON | Success JSON |
| --- | --- | --- |
| `POST /api/waves` | `WaveCreate` | `201 Wave` |
| `GET /api/waves` | | `200 { "waves": Wave[] }` |
| `GET /api/waves/{id}` | | `200 Wave` |
| `POST /api/waves/{id}/advance` | `{}` | `200 Wave` |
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
  artifacts: Artifact[]
  receipts: Record<string, Receipt>
  error: string
  workspace_dir?: string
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
  state: "running" | "reviewing" | "awaiting_user" | "done" | "cancelled" | "interrupted"
  stages: WaveStage[]
  created_at: string
  updated_at: string
  error: string
}
```

- Provide at least one stage with at least one task. Titles and agent names must be nonblank. Workspace and scope rules match Session creation. `current_stage` starts at 0. `auto_continue` and task isolation default to false.
- Each stage starts concurrent headless workers. Worker IDs and results follow task order. When all workers are `done`, `failed`, `interrupted`, `cancelled`, or `idle`, the backend captures that stage's results and launches a headless Steward in the source workspace. A launch failure without an allocated session has a null ID and a failed outcome. An idle result is a snapshot of a still-live process.
- After the Steward settles, automatic continuation starts the next stage when configured and available. The next workers receive the preceding Steward report for reference. Otherwise the Wave enters `awaiting_user`. Advance starts the next stage or acknowledges the final stage and marks the Wave `done`.
- Cancel stops progression and interrupts live workers or Stewards from any stage. A cancelled Wave can be cancelled again to retry partially failed interrupts. A completed Wave is no longer cancellable. Wave snapshots persist in `DATA_DIR/runtime/waves/{id}.json`. Restart preserves `awaiting_user` and marks an in-flight Wave `interrupted`; it does not relaunch jobs.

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
| 409 | `conflict` | Current state prevents the operation, worktree creation failed, or some Wave sessions could not be interrupted. |
| 413 | | Request body exceeds the server's JSON size limit. |
| 415 | | POST content type is missing or differs from `application/json`. |
| 426 | | WebSocket protocol version is unsupported. The response advertises version 13. |
| 500 | `internal_error` | Unhandled backend, process, or storage error. |

WebSocket framing issues close the connection with protocol error 1002, invalid UTF-8 1007, or message too large 1009. The message size limit is 16 MiB.
