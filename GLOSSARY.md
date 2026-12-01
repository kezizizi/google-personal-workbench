# Personal Workbench

Single-context personal productivity workbench that turns scattered messages and schedules into structured action cards and AI agent dispatches.

## Language

**Action Card**:
A tracked unit of work with a four-part summary (background, goal, progress, blocker) and an optional step graph.
_Avoid_: Ticket, project card, issue

**Action Graph**:
A directed step-flow canvas attached to an Action Card that projects progress and blockers back onto the card.
_Avoid_: Workflow chart, DAG diagram

**Schedule Source**:
A local or remote calendar or task item shown in the 14-day timeline that can be promoted onto the board.
_Avoid_: Event item, reminder

**Board Promotion**:
The explicit user-confirmed action of linking a Schedule Source to an Action Card without deleting or mutating the source on removal.
_Avoid_: Auto-sync, auto-import

**Profile**:
The runtime mode that selects public open-source behavior (`commercial` / portable) versus the author's local opt-in mode (`private`).
_Avoid_: Flavor, build type

**Data Dir**:
The installation-isolated directory holding runtime state, logs, credentials, and preferences outside the source checkout.
_Avoid_: Workspace root, repo dir

**Trusted Local**:
A request verified as originating from the local loopback interface with an expected Host header, same-origin checks, and a per-process CSRF token.
_Avoid_: Unauthenticated local, open localhost

**Dispatch**:
Sending an Action Card's scoped context and prompt to a configured AI assistant or external runtime and recording its outcome.
_Avoid_: Handoff job, prompt run
