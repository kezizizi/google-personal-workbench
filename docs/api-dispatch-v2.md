# Dispatch v2 backend API

This document describes the Dispatch surface only. The authoritative, frozen inventory of every HTTP and WebSocket route is `workbench/tests/api_routes.snapshot`, checked by `workbench/tests/api_routes_test.py`; when the two disagree, the snapshot and `server.py` win.

Use the Workbench's loopback origin for HTTP, WebSocket, and SSE. The server checks the loopback peer, expected installation Host, and Origin when present. Cross-site requests are rejected. Every POST requires `Content-Type: application/json` and the `X-CSRF-Token` from the `workbench-csrf` meta element in the served page. Send `{}` for mutations without parameters. HTTP actions run in the local installation's data directory and are independent of the legacy dispatch history.

Agent names, IDs, and aliases resolve to the same catalog entry. `GET /api/overview` exposes `agent_catalog` with `models: string[]`, `default_model`, `efforts: string[]`, and `default_effort` for each agent. An empty `default_model` or `default_effort` means the local CLI configuration is used and no flag is forced. Actual executables resolve on the server from the catalog, with supported Windows npm shims resolved directly to their targets. The API accepts prompt text. Launch arguments, environment, and executable paths are controlled by the backend.

`GET /api/dispatch/adapters` reports generic local CLI availability as `local_cli.agents[name].state`. Agents with `structured_chat` also include `structured_chat_state` and its matching command/path fields; card chat and coordination use this separate result to select the correct headless executable.

## Dispatch Sessions

| Method and path | Request JSON | Success JSON |
| --- | --- | --- |
| `POST /api/sessions` | `SessionCreate` | `201 Session` |
| `GET /api/sessions` | optional `?include_closed=1&states=running,interrupted` | `200 { "sessions": Session[] }` |
| `GET /api/sessions/{id}` | | `200 Session` |
| `GET /api/sessions/{id}/conversation` | | `200 { "turns": [{ "turn": number, "prompt": string, "reply": string }] }` |
| `GET /api/sessions/{id}/coordination` | | `200` coordination and worker states for a coordinating session |
| `POST /api/sessions/{id}/coordination/retry` | `{task_number?: number}` | `200` updated coordination |
| `POST /api/sessions/{id}/coordination/approve` | `{instructions?: Record<string, string>}` | `200` updated coordination |
| `POST /api/sessions/{id}/coordination/replan` | `{}` | `200` updated coordination |
| `POST /api/sessions/{id}/handoff` | `{ "agent": string, "summary": string }` | `201 Session` |
| `POST /api/sessions/{id}/continue` | `{ "prompt": string, "plan_mode"?: boolean }` | `200 Session` |
| `POST /api/sessions/{id}/continuation` | `{ "prompt": string, "agent": string, "model": string, "effort": string, "confirmed"?: boolean, "turn_index"?: number, "history"?: string }` | `200 { "confirmation_required": true }`, `201 { "session": Session, "created": true }`, or `200 { "session": Session }` |
| `POST /api/sessions/{id}/cancel` | `{}` | `200 { "ok": true, "interrupted": boolean }` |
| `POST /api/sessions/{id}/close` | `{}` | `200 Session` |

```ts
type SessionCreate = {
  agent: string
  workspace_dir?: string
  project_id?: string
  node_ids?: string[]
  prompt?: string
  mode?: "headless"
  isolate_worktree?: boolean
  plan_mode?: boolean
  model?: string
  effort?: string
  conversation?: boolean
  assignments?: { agent: string; task: string }[]
  request_id?: string
}

type SessionState = "running" | "waiting_input" | "idle" | "done" | "failed" | "interrupted" | "closed"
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
  turn_log_offset: number
  argv: string[]
  resume_argv: string[]
  plan_args: string[]
  use_adapter: boolean
}
```

- Use an existing absolute `workspace_dir` or pass an Action Card's `project_id` to use its saved workspace. An explicit workspace takes precedence. Nonempty `node_ids` require the card and every selected node must exist. Only the selected steps and their internal relations are added to the prompt.
- New sessions run in `headless` mode. The optional mode field defaults to `headless`. The plan and worktree flags default to false. `plan_mode` adds an instruction to wait for approval before acting. Worktree isolation requires a Git repository with a commit and starts the process in a detached worktree. The source workspace and worktree are recorded separately.
- Antigravity card chat and coordination use the local `agy` CLI with JSON streaming and native conversation IDs. The assistant must be selected in Settings. Workbench-launched headless sessions run with full tool access: AGY adds `--dangerously-skip-permissions`, Codex adds `--dangerously-bypass-approvals-and-sandbox`, and DeepSeek always receives an explicit `--patch` overlay with `danger-full-access` and `approval: never`. Only a plan-first Dispatch keeps an agent-side read-only sandbox (and, for DeepSeek, a read-only overlay) until the plan is approved.
- AGY inherits the Workbench process's proxy environment. Keep local addresses in `NO_PROXY`, for example `localhost,127.0.0.1,::1`. On Windows, if the normal AGY profile stalls during startup, the operator can set `WORKBENCH_AGY_USERPROFILE` to an existing dedicated directory before starting Workbench. Only AGY card-chat subprocesses use that directory as `USERPROFILE`. They use its AGY settings and conversation files, so keep the path stable for continuations. The separate directory starts without the normal profile's user-level skills and MCP configuration.
- `model` and `effort` are optional explicit choices from the agent's catalog lists. When omitted, the backend passes no flag and the local CLI configuration wins. Codex accepts `--model` and `-c model_reasoning_effort=<effort>`; Claude accepts `--model` and `--effort`; Antigravity accepts `--model` (the slug encodes the reasoning variant, so it has no separate effort flag); DeepSeek's headless runner accepts `--model`. A value outside the catalog list is rejected with `400 invalid_request`.
- A headless session stays `running` until its process exits. If the process cannot be stopped, the session keeps an orphan marker and its saved PID for a verified cancel retry. Restart recovery marks previously active sessions as `interrupted`.
- Continue requires a nonblank prompt and a settled headless session with a supported resume command and native session ID. A session with an orphaned process rejects continuation until cleanup. Historical interactive sessions remain readable.
- Handoff starts a card conversation with another configured assistant, using the provided summary and the original scope. Include relevant file references in the summary.
- Continuation is the card-chat variant for structured-chat assistants. It asks to resume the native conversation when the same assistant, account, model and effort still apply. When a new session is required the response is `200 {"confirmation_required": true}`; repeating the request with `confirmed: true` and the current `turn_index` starts the new session and returns `201 {"session": …, "created": true}`. A stale `turn_index` is rejected with `409 conflict`. Sessions that are not structured-chat reject Continuation with `400 invalid_request`.
- Cancel returns whether it interrupted a live process. The session reports `interrupted` after that process settles. Close is terminal and idempotent: it stops the live process, sets `state: "closed"` and `closed: true`, and removes the session from the default `GET /api/sessions` listing. Pass `include_closed=1` to list closed sessions, and `states=running,idle,waiting_input,done,failed,interrupted,closed` to filter. Restart also recovers active sessions as `interrupted`.
- `last_summary` is cleaned before storage: ANSI escapes, box-drawing frame characters, repeated blank lines, duplicate repaint lines, and repeated bottom TUI hint rows are removed.
- Session creation returns the created session even when the process fails to start after allocation. Read `state` and `error` to distinguish a started process from a recorded launch failure. Session metadata and process output are stored in `DATA_DIR/runtime/sessions/{id}/meta.json` and `process.log`. Existing logs can still be read from their legacy filename. Timestamps are ISO 8601 strings.

## Card coordination

A multi-assistant `POST /api/sessions` with `assignments` starts a Coordinating Assistant first. Its conversation replies are an internal JSON protocol:

- `{"start":[{"number":N,"instruction":"…"}]}` starts the numbered assignments. Every started assignment must carry a nonblank `instruction` of at most 8000 characters; a reply that starts an assignment without one blocks the whole coordination instead of falling back to the assignment text.
- `{"follow_up":{"number":N,"message":"…"}}` asks a finished assignment to continue.
- `{"summary":"…"}` completes the coordination once every assignment is done.

The worker prompt is the Coordinator Instruction followed by the original Dispatch prompt, the assignment's delivery baseline, and the frozen scope. Each `assignments[].task` is that delivery baseline, not the final worker prompt.

A `plan_mode` Dispatch starts only the Coordinating Assistant. It replies `{"plan":[{"number":N,"instruction":"…"}],"summary":"…"}` covering every assignment, and the coordination enters `awaiting_plan` without launching workers. `POST /api/sessions/{id}/coordination/approve` starts it, accepting optional user-edited `instructions` keyed by assignment number (string keys); `POST /api/sessions/{id}/coordination/replan` asks for a new plan. Coordination states are `starting`, `coordinating`, `executing`, `awaiting_plan`, `awaiting_review`, `blocked`, and `interrupted`. The protocol stays internal: the UI renders translated plain-language text and never shows the raw JSON.

## Orca dispatch

- `GET /api/dispatch/orca/options` reads available Orca workspaces and assistants.
- `POST /api/dispatch/send` accepts `channel: "orca"`, the prompt, assigned assistants, the lead assistant, and an execution directory or Orca workspace selector. A repeated `client_key` for the same card reuses the recent launch result.
- `GET /api/dispatch/history` lists past dispatches, including historical entries. `GET /api/dispatch/status` reports whether Orca acknowledged the launch and includes its session handle when available.
- Assistants can report results through the available Workbench MCP tools. The workbench keeps the launch acknowledgment in dispatch history.

## WebSocket and SSE

`WS /ws/events` and `GET /api/events/stream` stream installation-wide session state events. Both use bounded live subscriptions. The SSE feed has named events and no resumable event IDs. On reconnect or `resync`, refresh the session list and any open card conversation over REST. WebSocket ping, pong, and close control frames are supported. The server sends a ping after ten seconds of silence.

## Errors

Dispatch REST errors use `{ "code": string, "error": string }`. Shared HTTP validation errors contain `error` and may omit `code`. WebSocket upgrade checks run before any application frames. A bad upgrade can return a plain HTTP error response.

| HTTP status | Dispatch code | Meaning |
| --- | --- | --- |
| 400 | `invalid_request` | Invalid JSON, fields, workspace, scope, or unsupported resume. Also an invalid WebSocket handshake. |
| 403 | `forbidden` | Rejected loopback, Host, Origin, or CSRF check, or dispatch mutations disabled in test mode. |
| 404 | `not_found` | Unknown endpoint, session, card, or executable. |
| 409 | `conflict` | Current session state prevents the operation, or worktree creation failed. |
| 413 | | Request body exceeds the server's JSON size limit. |
| 415 | | POST content type is missing or differs from `application/json`. |
| 426 | | WebSocket protocol version is unsupported. The response advertises version 13. |
| 500 | `internal_error` | Unhandled backend, process, or storage error. |

WebSocket framing issues close the connection with protocol error 1002, invalid UTF-8 1007, or message too large 1009. The message size limit is 16 MiB.
