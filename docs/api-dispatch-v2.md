# Dispatch v2 backend API

This document describes the Dispatch surface only. The authoritative, frozen inventory of every HTTP and WebSocket route is `workbench/tests/api_routes.snapshot`, checked by `workbench/tests/api_routes_test.py`; when the two disagree, the snapshot and `server.py` win.

Use the Workbench's loopback origin for HTTP, WebSocket, and SSE. The server checks the loopback peer, expected installation Host, and Origin when present. Cross-site requests are rejected. Every POST requires `Content-Type: application/json` and the `X-CSRF-Token` from the `workbench-csrf` meta element in the served page. Send `{}` for mutations without parameters. HTTP actions run in the local installation's data directory and are independent of the legacy dispatch history.

Agent names, IDs, and aliases resolve to the same catalog entry. `GET /api/overview` exposes `agent_catalog` with `models: string[]`, `default_model`, `efforts: string[]`, and `default_effort` for each agent. An empty `default_model` or `default_effort` means the local CLI configuration is used and no flag is forced. Actual executables resolve on the server from the catalog, with supported Windows npm shims resolved directly to their targets. The API accepts prompt text. Launch arguments, environment, and executable paths are controlled by the backend.

`GET /api/dispatch/adapters` reports generic local CLI availability as `local_cli.agents[name].state`. Agents with `structured_chat` also include `structured_chat_state` and its matching command/path fields.

## Built-in Runner

The Built-in Runner (ADR 0022) is the only non-Orca dispatch path. `/api/sessions` and the card-coordination protocol were removed in #73.

| Method and path | Request JSON | Success JSON |
| --- | --- | --- |
| `GET /api/runs` | optional `?card_id=` or `?id=` | `200 { "runs": Run[] }` or `200 { "run": Run }` |
| `GET /api/runs/events` | `?run_id=&after=` | `200 { "events": AgentEvent[] }` |
| `POST /api/runs` | `{ "action": "start", "agent", "card_id", "workspace_dir", "prompt", "step_ids", "plan_mode", "model", "effort", "agents"?, "lead_agent"? }` | `200 { "run": Run }` |
| `POST /api/runs` | `{ "action": "interrupt" \| "message" \| "resume", "run_id", "text"? }` | `200 { "run": Run }` |

- A single-assistant dispatch sends `agent`. A multi-assistant dispatch must send `agents` (at least two) and `lead_agent` (one of them); the run that starts is the Lead's (`role: "lead"`). The other members run as assignments the Lead starts with the `start_assignment` Workbench Tool (`role: "assignment"`, same `dispatch_id` as the Lead, `parent_run_id`, `instruction`).
- When the Lead's process exits (done, failed) or the user interrupts it, assignments of the same dispatch that are still running are stopped automatically. The Lead's timeline records an `assignments_stopped` event and each stopped assignment's timeline ends with the reason.
- Switching an assistant's account or DeepSeek's endpoint (`POST /api/assistant-accounts`, `POST /api/endpoint-profiles`, action `switch`) stops that assistant's running runs after the user confirms the preview, whose `affected` lists `[run id, turn index]` pairs.
- The prompt is the rendered dispatch brief (`POST /api/llm/generate-prompt`); the multi-assistant brief uses the Lead template.

## Orca dispatch

- `GET /api/dispatch/orca/options` reads available Orca workspaces and assistants.
- `POST /api/dispatch/send` accepts `channel: "orca"`, the prompt, assigned assistants, the lead assistant, and an execution directory or Orca workspace selector. A repeated `client_key` for the same card reuses the recent launch result.
- `GET /api/dispatch/history` lists past dispatches, including historical entries. `GET /api/dispatch/status` reports whether Orca acknowledged the launch and includes its session handle when available.
- Assistants can report results through the available Workbench MCP tools. The workbench keeps the launch acknowledgment in dispatch history.
- `POST /api/dispatch/orca/answer` (`{ project_id, dispatch_id, text }`) answers a question the Orca assistant asked with `ask_user`. The answer is recorded in the card's activity as an `answered` dispatch event (no model involved) and the assistant reads it from `user_answers` in the `read_card` tool result. A dispatch that already ended answers `409`.

## WebSocket and SSE

`WS /ws/events` and `GET /api/events/stream` stream installation-wide store changes (`store_change`), and over WebSocket the Built-in Runner's `agent_event`, `run_state` and `run_notice`. Both use bounded live subscriptions. The SSE feed has named events and no resumable event IDs. On reconnect or `resync`, refresh the run list and any open timeline over REST. WebSocket ping, pong, and close control frames are supported. The server sends a ping after ten seconds of silence.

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
