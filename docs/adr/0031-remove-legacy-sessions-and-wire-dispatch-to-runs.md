---
status: accepted
---

# 31. The dispatch UI sends everything through Runs; legacy sessions and coordination are deleted

ADR-0022 made the Built-in Runner and Orca the only dispatch modes, but the multi-assistant path of the dispatch panel still created a legacy headless session and a Coordinating Assistant (ADR-0012), and the desk still showed session chats.

## Decision

- The panel sends every non-Orca dispatch to `POST /api/runs`. Selecting several assistants requires choosing a Lead Assistant (default: the first selected, changeable); the request carries `agents` and `lead_agent`, and the prompt is the multi-assistant Lead brief (ADR-0025).
- When a Lead's process ends or the user interrupts it, the Assignments of the same Dispatch that are still running are stopped automatically; the Lead's timeline records `assignments_stopped` and each stopped Assignment's timeline records the reason.
- `/api/sessions` and its sub-routes, `SessionManager`, `DispatchCoordination`, the session chat and the live board are deleted. `AssistantRuntime` keeps only what outlives sessions: assistant accounts, DeepSeek endpoint profiles and switching them, which now stops the affected Runs. Old `runtime/sessions/` data is left on disk and no longer shown.
- A user answers an Orca assistant's question in the command palette: `POST /api/dispatch/orca/answer` records an `answered` dispatch event on the card, and the assistant reads it as `user_answers` in `read_card` through its Dispatch Grant. No model is involved.

Supersedes ADR-0007 and ADR-0012 in code as well as in intent.
