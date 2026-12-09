# Personal Workbench

Single-context personal productivity workbench that turns scattered messages and schedules into structured action cards and AI agent dispatches.

## Language

**Action Card**:
A tracked unit of work with a four-part summary (background, goal, progress, blocker) and an optional step graph.
_Avoid_: Ticket, project card, issue

**Action Graph**:
A directed step-flow canvas attached to an Action Card that projects progress and blockers back onto the card. Stored steps that cannot be read are ignored, and a graph left with no usable steps falls back to the card's progress and blocker list unless the user explicitly cleared it.
_Avoid_: Workflow chart, DAG diagram

**Action Step** (步骤):
A unit of work on an Action Graph with a single body of text, an owner, and a status.
_Avoid_: Step title

**Schedule Source**:
A local or remote calendar event or task that can be linked to an Action Card through Board Promotion.
_Avoid_: Event item, reminder

**Import Candidate** (候选卡):
A reviewable proposal extracted from imported text or WeChat messages to create a Schedule Source or append progress to an existing Action Card. The user may also designate a proposal as Ongoing Work.

**Candidate Acceptance** (接纳):
Applying an Import Candidate by creating its Schedule Source for the pending list. The source is available for subsequent Board Promotion.

**Ongoing Work** (持续推进):
A user-designated Import Candidate whose confirmation creates a local Action Card without an associated Schedule Source.

**Board Promotion**:
The explicit user-confirmed action of linking a Schedule Source to an Action Card without deleting or mutating the source on removal.
_Avoid_: Auto-sync, auto-import

**Unlink Source** (取消上版):
Removing an Action Card from the board while leaving its Schedule Source intact, recorded so a later merge cannot promote it back.
_Avoid_: Delete, detach, unsync

**Tombstone**:
A time-limited deletion marker that prevents a removed or unlinked Action Card from returning through a remote merge.
_Avoid_: Trash, soft delete, archive flag

**Google Sync Runtime**:
The optional integration for Google Calendar, Tasks, and Drive, gated by an installation-wide Google switch plus one switch per service. Every switch defaults off, and disabling one preserves saved credentials and container mappings.
_Avoid_: Google plugin, gcal wrapper, gtasks wrapper

**Google Schedule Source Write**:
A request to create or update a Schedule Source in Google Calendar or Tasks. Acknowledgment identifies the written item. A rejected write can be retried through its original workflow, while an unknown outcome requires checking the original Google destination before another attempt.

**Google Source Conflict**:
A field on a linked Action Card whose Workbench and Google values both changed from the last known value. The user can keep either value before synchronization of that field resumes.

**Profile**:
The single `public` runtime shared by source checkouts and packaged installations. There are no capability tiers; user capabilities are selected by configuration in the Data Dir.
_Avoid_: Flavor, build type

**Assistant User Profile**:
The local user identity and configuration used by an execution assistant, including that assistant's settings and native conversations. It is separate from the Workbench Profile and its Data Dir.

**Active Assistant Account**:
The single saved account currently in use for an execution assistant across the Workbench. Changing it applies to every session for that assistant.
_Avoid_: Default account

**Assistant Account Status**:
What an assistant's own CLI reports for the Active Assistant Account: the models it may launch, the quota windows that remain, their reset times, and when the reading was taken. A local cache file or the Agent Catalog is never a substitute; when a provider reports nothing, the surface says the value is unknown rather than guessing.
_Avoid_: Model list, capability cache

**Native Credential Slot**:
The one place an execution assistant's own CLI keeps its login, when that CLI offers no way to hold several. Antigravity's is a Windows Credential Manager entry named `gemini:antigravity`, or the token file the CLI reads instead. The Workbench keeps saved copies of that slot and swaps which copy is installed; it is not a profile directory and not a Workbench-managed home.
_Avoid_: Antigravity profile, account file

**Endpoint Profile**:
A platform an execution assistant's requests are billed to, described by a label, a platform, a base URL, an optional default model and an API key sealed on this machine. It is not an Assistant Account: it carries no identity and is not a login. It exists for assistants whose adapter exposes no account interface, so that the user can move between the official API, Bohrium and similar platforms and read each one's real balance.
_Avoid_: DeepSeek account, provider setting

**Conversation Continuation**:
A follow-up to a Dispatch Session. It can resume the assistant's native conversation or, with user confirmation, open a new session using the selected visible conversation text and the pending message.

**Update Channel**:
A feed of updates for one installation format, either source or compiled.
_Avoid_: Profile

**Data Dir**:
The installation-isolated directory holding runtime state, logs, credentials, and preferences outside the source checkout.
_Avoid_: Workspace root, repo dir

**Trusted Local**:
A request verified as originating from the local loopback interface with an expected Host header and same-origin checks. REST mutations also require a per-process CSRF token.
_Avoid_: Unauthenticated local, open localhost

**Workbench Mode**:
Whether the running installation serves real data (`production`) or an isolated verification instance (`test`). A test instance uses its own Data Dir and port, refuses external writes and model calls, and never touches production data.
_Avoid_: Profile, dev mode

**Dispatch**:
Sending an Action Card's scoped context and prompt to a configured AI assistant or external runtime and recording its outcome. Externalized dispatch envelopes are written locally and mirrored best-effort to Google Drive (`05_dispatch_logs`) when both Google and Drive switches are enabled, excluding `TEST_MODE` and local-only cards.
_Avoid_: Handoff job, prompt run

**Agent Catalog**:
The single authoritative registry of execution assistants, their canonical identifiers, aliases, and runtime capabilities.
_Avoid_: Assistant map, agent list

**Selected Execution Assistants** (已选执行助手):
The assistants selected by the user in Settings for new step assignments, Dispatch Sessions, and Wave execution or review. Past assignments and conversations retain their original assistant.

**Task Routing Preference** (任务分工偏好):
A user-authored rule in Settings for a category of work, with one or more preferred execution assistants. The Built-in Assistant uses these preferences to propose assignments among the assistants selected for a multi-assistant Dispatch.

**Dispatch Adapter**:
A pluggable execution backend that delivers a Dispatch to an assistant or external runtime and reports its status.

**Orca Dispatch**:
A Dispatch sent to a selected first assistant in an existing Orca Workspace. The first assistant coordinates any delegated work within the Dispatch scope.

**Orca Workspace**:
A workspace registered in Orca. A Dispatch can use a selected workspace or register its execution directory with Orca.

**Orca Launch Receipt**:
Orca's acknowledgement that it opened an assistant chat or terminal for a Dispatch. It identifies the launched session and can explain Orca's surface choice.
_Avoid_: Channel hack, launcher script

**Card Workspace** (卡内工作区):
The collaboration space belonging to one Action Card, containing its assistant conversations, Wave records, and artifacts.

**Archived Workspace** (已归档工作区):
A Card Workspace whose Action Card is closed or deleted, with its existing assistant conversations retained for reference.

**Execution Directory** (执行目录):
The local directory where an execution assistant works. Action Cards can share an Execution Directory while each retains its own Card Workspace.

**Dispatch Session** (派单会话):
A durable conversation with one execution assistant, spanning an initial Dispatch and any follow-up turns. A session dispatched from an Action Card belongs to that card's Card Workspace.

**Execution Attempt** (执行尝试):
A Dispatch Session that runs one assignment. Retrying a failed assignment may create a new attempt while retaining the earlier conversation.

**Handoff** (交接):
A transfer of selected results or artifacts to another execution assistant within the same Card Workspace. A scoped Handoff carries forward the Dispatch scope.

**Coordinating Assistant** (编排助手):
The selected execution assistant that receives a multi-assistant Dispatch first and coordinates assignments and results within its authorized scope. It writes an execution instruction for each assignment it starts, and can also perform an assignment.

**Coordinator Instruction** (编排指令):
The instruction a Coordinating Assistant writes for one assignment, describing how that execution assistant should do the work and what it should deliver. An assignment does not start without one.
_Avoid_: Forwarded assignment, task copy

**Coordinator Plan** (编排计划):
The covering set of Coordinator Instructions for every assignment, written before any execution assistant starts when the user chooses the plan-first option. Assignments start only after the user approves or edits the plan.

**Plan-first Dispatch** (先出方案):
A Dispatch that asks the assistant for a plan before any execution assistant works on files. It keeps the assistant's own read-only gate until approval and starts no execution assistant before approval.

**Original Dispatch Prompt** (原派单提示词全文):
The full prompt the workbench generates for a Dispatch before coordination begins. Each worker turn carries it as background, after that assignment's Coordinator Instruction.

**Wave**:
An ordered set of stages that advances after the Steward reviews each stage's outcomes. A failed worker or Steward stops the Wave at `awaiting_retry`; retrying reruns only the current stage.
_Avoid_: Batch job, auto-run

**Wave Stage**:
A batch of tasks whose Dispatch Sessions can run concurrently after the preceding stage's review. A stage is complete only when every worker and its Steward end in `done`; `idle` is never a terminal outcome.

**Settled Outcome**:
The worker or Steward result the session layer derives once a Dispatch Session reaches a terminal state, carrying its summary, receipts, and Workspace Artifact provenance. An active session has no settled outcome, so `idle` can never stand in for completion.
_Avoid_: Session snapshot, raw result

**Steward**:
The role that reviews a Wave Stage's worker outcomes and artifacts and provides a handoff for the next stage. Its review must end successfully before a Wave can advance or finish.

**Workspace Artifact**:
A file created or modified in the authorized workspace during a Dispatch Session turn, outside the protected WeChat subtree. An isolated worktree artifact also carries its absolute path and a `pending_merge` status until a human merges it; an isolated worker with no files ends as `no_changes`.

**Dispatch Receipt**:
A structured completion or progress report returned by an external assistant or adapter and reconciled onto an Action Card or Action Graph. The same `(session_id, turn_index, receipt_hash)` is applied at most once, including after restart.
_Avoid_: Handoff text, raw log

**Dispatch scope**

The selected Action Graph steps and the relationships among them for a Dispatch.

**Built-in Assistant**:
The workbench's own AI chat surface, which answers from the user's local cards, schedules, briefs, and collected messages through In-Process Tools instead of leaving for a Dispatch.
_Avoid_: Chatbot, copilot, agent

**In-Process Tool**:
A named capability the Built-in Assistant may invoke inside the workbench process to read or write local workbench data under the same path and scope rules as the UI.
_Avoid_: Plugin, MCP tool, function

**MCP Binding**:
The per-assistant record of whether the workbench MCP server is written into that assistant's own MCP config file, so a Dispatch to it can call workbench tools instead of relying on a pasted snippet. Only one server entry is added or removed, with a backup, and an assistant whose config directory is absent reports unavailable rather than a guessed path.
_Avoid_: MCP plugin, MCP install

**User Confirmation**:
An explicit action by the user in the workbench UI that authorizes a destructive change to an Action Card or Schedule Source.

**Context Fallback**:
The reduced answer mode used when the configured model rejects tool calling: the Built-in Assistant answers from a bounded snapshot of the latest brief and collected messages instead of making live queries.
_Avoid_: Silent retry, degraded prompt

**User Memory**:
Durable, user-owned notes that the Built-in Assistant carries into every conversation and extends only on the user's explicit request; the user can also edit them directly.
_Avoid_: Chat history, training data, fine-tuning

**WeChat Collector**:
The collector CLI the Workbench runs to pull selected WeChat conversations and their attachments into the local archive that feeds briefs, proposals, and the Built-in Assistant.
_Avoid_: Scraper, crawler, bot

**WeChat Collection Run**:
One admitted execution of WeChat collection, including any automatic analysis, application, and brief generation it triggers. Its identity ties the archive and application receipt to the execution that produced them. A run can end as success, partial success, failure, or interruption.
_Avoid_: Collection job, sync run, scrape

**WeChat Archive Analysis**

A request to generate proposals from a saved normal archive. It uses the existing archive and leaves the collection watermark unchanged.

**Automatic Organization** (自动整理)

The setting that allows proposals from a complete WeChat Collection Run to be applied without individual review. A workbench collection with eligible messages triggers analysis in either setting.

**Progress Target** (进展目标)

An active Action Card or an unboarded Schedule Source to which the user or Automatic Organization can append a new progress entry. Progress recorded on an unboarded source is visible in the workbench and follows the source when the user promotes it.

**Archive-only WeChat Session**

A selected conversation whose messages and eligible attachments stay in a separate local archive. Its content is excluded from analysis, proposals, briefs, and attachment binding.

**WeChat Collection Watermark**

The saved end time used as the starting point for the next incremental collection. A collection can archive messages while keeping the previous watermark.
