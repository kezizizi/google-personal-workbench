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
The runtime mode used by a workbench, either the public guided profile (`portable`) or the opt-in in-place profile (`private`).
_Avoid_: Flavor, build type

**Update Channel**:
A feed of updates for one installation format, either source or compiled.
_Avoid_: Profile

**Data Dir**:
The installation-isolated directory holding runtime state, logs, credentials, and preferences outside the source checkout.
_Avoid_: Workspace root, repo dir

**Trusted Local**:
A request verified as originating from the local loopback interface with an expected Host header, same-origin checks, and a per-process CSRF token.
_Avoid_: Unauthenticated local, open localhost

**Dispatch**:
Sending an Action Card's scoped context and prompt to a configured AI assistant or external runtime and recording its outcome.
_Avoid_: Handoff job, prompt run

**Built-in Assistant**:
The workbench's own AI chat surface, which answers from the user's local cards, schedules, briefs, and collected messages through In-Process Tools instead of leaving for a Dispatch.
_Avoid_: Chatbot, copilot, agent

**In-Process Tool**:
A named capability the Built-in Assistant may invoke inside the workbench process to read or write local workbench data under the same path and scope rules as the UI.
_Avoid_: Plugin, MCP tool, function

**Context Fallback**:
The reduced answer mode used when the configured model rejects tool calling: the Built-in Assistant answers from a bounded snapshot of the latest brief and collected messages instead of making live queries.
_Avoid_: Silent retry, degraded prompt

**User Memory**:
Durable, user-owned notes that the Built-in Assistant carries into every conversation and extends only on the user's explicit request; the user can also edit them directly.
_Avoid_: Chat history, training data, fine-tuning

**WeChat Collector**:
The in-process routine that pulls selected WeChat conversations and their attachments into the local archive that feeds briefs, proposals, and the Built-in Assistant.
_Avoid_: Scraper, crawler, bot
