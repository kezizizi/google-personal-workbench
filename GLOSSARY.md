# Personal Workbench

Single-context personal productivity workbench that turns scattered messages and schedules into structured action cards and AI agent dispatches.

## Language

**Action Card** (行动卡):
A tracked unit of work with a background, a goal, Completion Criteria, its progress, and an Action Graph of steps. It does not own dates or deadlines (time belongs only to Calendar Entries); any time shown on a card comes from its nearest linked Calendar Entry. Directly creating a card on the Board produces an undated "持续推进" (ongoing) card; dated work starts as a Calendar Entry and becomes an Action Card via Entry Promotion. Its statuses are `pending`, `in_progress`, `blocked`, `needs_verification`, `done`, and `archived` (`deprecated` is removed).
_Avoid_: Ticket, project card, issue

**Ongoing Card** (持续推进):
An Action Card created directly on the Board without a linked Calendar Entry or schedule time, used for long-running or multi-step work.

**Action Graph**:
A directed step-flow canvas attached to an Action Card. It is the only record of the card's steps; the card's next steps and blockers are read from it, never stored beside it.
_Avoid_: Workflow chart, DAG diagram

**Action Step** (步骤):
A unit of work on an Action Graph with a single body of text, an owner chosen by the user (the user or an assistant), and a status.
_Avoid_: Step title

**Card Activity** (卡片动态):
The append-only history of an Action Card, recording each change with who made it (the user, an assistant in a named Dispatch, or a confirmed Import Candidate) and where it came from.
_Avoid_: Log, changelog

**Store** (数据模块):
The one module through which every read and write of workbench records passes. Each record carries a revision; a write names the revision it expects and is refused on a mismatch, and every write appends Card Activity and publishes a change event. It is the only module that opens the workbench's single SQLite database in the Data Dir; a write is one transaction (data, revision, Card Activity), and it also owns the daily backup, restore from backup, and the explicit JSON and Markdown exports.
_Avoid_: Storage layer, repository, database helper

**Completion Criteria** (完成标准):
The user-confirmed conditions under which an Action Card or a Dispatch counts as done.
_Avoid_: Acceptance notes, definition of done

**Category** (分类):
A named, colored group that organises Action Cards on the board and is the calendar an entry belongs to; there is no separate calendar object. Deleting a Category never deletes its Action Cards: they become Uncategorized in the same transaction, as do its Calendar Entries unless the user also chooses to delete them.
_Avoid_: Calendar, folder, tag, label

**Uncategorized** (未分类):
The state of an Action Card or Calendar Entry that has no Category. It is not a Category record, so it always exists and cannot be renamed or deleted; it is where items land when their Category is deleted.
_Avoid_: Default category, other, inbox

**Calendar Entry** (日程):
An Event with a time span or a whole day, or a To-do with an optional due date, owned by the workbench and shown on its calendar in the color of its category; categories are the calendars. It may repeat daily, weekly on chosen weekdays, or monthly on a day of the month, and it may be linked to Action Cards without sharing their fields, and it may carry attachments mounted when it was landed from an Import Candidate.
_Avoid_: Schedule Source, pending schedule, reminder

**Calendar Occurrence**:
A dated instance of a repeating Calendar Entry, identified by the entry ID and the date in the series time zone. Each To-do occurrence has its own completion state.

**Region** (区域):
One of the five fixed top-level places of the workbench: Board, Calendar, Inbox, Dispatch, Settings. Each is a page with its own address; the Card Workspace is the detail page under Board, not a region. Dialogs are only for short confirmations and short forms.
_Avoid_: Tab, panel, dock item

**Inbox** (收件箱):
The single review queue for everything awaiting the user's confirmation, filterable by item type. Today it holds Verification Items and Import Candidates from every source (WeChat, pasted text, the Built-in Assistant, manual capture); Suggestions and the other item types join as their tickets land. Nothing in it appears on a card or the calendar until the user confirms it.
_Avoid_: Pending list, pending schedule, auto apply

**Identity Profile** (身份档案):
A short, user-confirmed description of their identity, such as a name or alias, current role and organization. The workbench sends the description with each WeChat analysis so the model can tell whether a message calls for the user's action.
_Avoid_: User profile, persona

**Identity Profile Draft** (身份档案草稿):
An editable description proposed by the Built-in Assistant from information the user supplies. It becomes the Identity Profile only after the user applies it.

**Matter** (事项):
A real-world thing to do or follow that may be mentioned in several conversations over time. Analysis yields at most one Import Candidate per Matter.
_Avoid_: Topic, thread, item

**Clue** (线索):
One mention of a Matter in one conversation, with its evidence lines and the user's relation to it: must act, assigned it to others, or only informed.
_Avoid_: Proposal, snippet

**Collection Scope** (采集范围):
The rules deciding which WeChat conversations are collected and analysed, archived only, or ignored. A user sets them with the Scope Board, or edits the individual rules under "Advanced rules". A single conversation can also be removed (`pending` per-session override) to exclude it from a matching rule without affecting sibling conversations. The Built-in Assistant inspects configured rules read-only via `read_wechat_scope`, without exposing session IDs or per-ID session names.
_Avoid_: Blacklist, filters

**Scope Board** (采集范围看板):
The three-column board (采集并分析 / 仅归档 / 不采集) where the Built-in Assistant places every recently active conversation with a one-line reason and the user adjusts it by dragging (several ticked conversations move together). Nothing is written until the user presses Apply; Apply writes one exact-ID rule per changed conversation in a single save and can be undone once. Conversations are listed flat, never grouped by category.
_Avoid_: Category setup, scope wizard

**Scope Scan** (会话扫描):
The read-only listing of conversations active in the last 30 days (at most 300) that the Scope Board starts from. It yields only name, group or private, last-active time and message count, never message content, and is kept in memory only. Its names reach a model only after the user agrees to the disclosure that states how many conversations will be sent.

**Blocking Keyword Suggestion** (屏蔽关键词建议):
An optional suggestion below the Scope Board: a keyword pattern with the conversations it matches. A pattern that matches any conversation placed in "collect and analyse" is never offered. Accepting it moves its matches to "不采集" and stores one keyword rule so future similar conversations are blocked.

**New Conversation Review** (新会话待确认):
An Inbox item for an archived conversation that Collection Scope does not cover. Nothing in it is analysed until the user decides; once decided, it moves to the Inbox Handled tab with the chosen result. Confirming it as "collect and analyse" (by Inbox confirmation, a rule, or a conversation override) also triggers a Backfill of the messages already saved; other choices never analyse them.

**Backfill** (补分析):
The one-time analysis, as a single batch, of messages from the last 30 days that were saved in the protected archive before their conversation was confirmed as "collect and analyse". Each message is analysed at most once; failures keep everything and can be retried. Candidates carry the source "新会话确认后补分析".
_Avoid_: Re-collection, replay

**Import Candidate** (候选卡):
A reviewable proposal in the Inbox to create a Calendar Entry or append progress to an existing Action Card (new items always land as Calendar Entries; undated to-dos stay undated). Nothing is applied until the user confirms it, and it may carry attachments (local file paths) that travel with it.
_Avoid_: Schedule Source, pending schedule, accepted candidate

**Entry Promotion** (设为行动卡):
The user's own click, in the Calendar Entry dialog, that turns a saved Calendar Entry with no linked card into a new Action Card and links the entry to it. One Store transaction (`Store.create_card_from_entry`, `op=create_card` on `POST /api/store/calendar-entries`): it first saves any unsaved form edits to the entry, then creates the card (name = title, category = entry category, background = time, location and notes, goal left empty), links the entry, and appends Card Activity for both records; if any part fails nothing is kept. A repeating entry gets one card for the whole series. It takes effect directly and never goes through a proposal or the Inbox.
_Avoid_: Convert, upgrade, promote to board

**Source Text** (原文):
The archive rows, verbatim with speaker and time, that support an Import Candidate, so a request, task or feedback from someone else reaches the card in the other person's own words. Every row is an archive row (matched like evidence; unmatched or ambiguous rows are dropped, never the model's rewording), ordered by message time, capped at 3000 characters when landed. It is shown editable in the Inbox before confirming and lands in the new card's background (an `原文` section), a calendar entry's notes, or the appended progress as a quote block. A Candidate whose rows cannot be matched keeps only its evidence and is marked unmatched.
_Avoid_: Summary, quote, excerpt

**Verification Item** (待核验):
An Inbox item holding progress, completion or a blocker that a dispatched assistant reported through the write-back channel (MCP or `/api/projects/upsert`). It names the card, the assistant, the Dispatch and source session, and the proposed change. The card is not touched until the user confirms: confirming applies the change in one Store transaction and appends Card Activity attributed to the assistant (noting the user confirmed it); returning leaves the card unchanged and records a reason the assistant can read.
_Avoid_: Agent write-back, pending progress

**Landing** (落地):
Confirming an Import Candidate in one step as a Calendar Entry, a new Action Card, or progress appended to a chosen card. It is one Store transaction: it creates or changes the record, mounts the candidate's attachments on the resulting card or entry (the only place a candidate's files are attached), marks the candidate applied, appends Card Activity attributed to that candidate, and publishes the change events; if any part fails nothing is kept. The suggested landing and target card shown with its reason are only a pre-selection the user may change.
_Avoid_: Accept, adopt, board promotion, auto apply

**Profile**:
The single `public` runtime shared by source checkouts and packaged installations. There are no capability tiers; user capabilities are selected by configuration in the Data Dir.
_Avoid_: Flavor, build type

**Assistant User Profile**:
The local user identity and configuration used by an execution assistant, including that assistant's settings and native conversations. It is separate from the Workbench Profile and its Data Dir.

**Active Assistant Account**:
The single saved account currently in use for an execution assistant across the Workbench. Changing it stops that assistant's running Runs after the user confirms.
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

**Update Channel**:
A feed of updates for one installation format, either source or compiled.
_Avoid_: Profile

**Data Dir**:
The installation-isolated directory holding runtime state, logs, credentials, and preferences outside the source checkout.
_Avoid_: Workspace root, repo dir

**Runtime**:
The object created when the server starts that owns the clock, the background Scheduler and the event bus. Every background thread is started and stopped through its Scheduler, and code asks its clock for the time, so tests substitute a fake clock and a manual scheduler. Stopping the Runtime on shutdown joins every background thread.
_Avoid_: Module-level thread, `time.sleep` in business logic

**Trusted Local**:
A request verified as originating from the local loopback interface with an expected Host header and same-origin checks. REST mutations also require a per-process CSRF token.
_Avoid_: Unauthenticated local, open localhost

**Workbench Mode**:
Whether the running installation serves real data (`production`) or an isolated verification instance (`test`). A test instance uses its own Data Dir and port, refuses external writes and model calls, and never touches production data.
_Avoid_: Profile, dev mode

**Dispatch**:
Sending a Dispatch Prompt for an Action Card's scoped steps to a Lead Assistant through Orca Dispatch or the Built-in Runner, and recording its outcome.
_Avoid_: Handoff job, prompt run

**Dispatch Brief** (派单简报):
The structured content of a Dispatch, from which its prompt is rendered: fixed sections the workbench owns plus the fields a model may propose.
_Avoid_: Prompt draft, envelope

**Dispatch Prompt** (派单提示词):
The full text rendered from a Dispatch Brief and sent to the Lead Assistant, kept with the Dispatch's outcome.
_Avoid_: Original Dispatch Prompt, task package

**Built-in Runner** (内置执行器):
The Dispatch mode that needs nothing installed besides the assistants themselves. The workbench starts Claude Code, Codex, Antigravity and DeepSeek Harness headless. The Store records each **Run** and its Agent Events. The timeline supports interrupting, sending a follow-up sentence and resuming through the assistant's native session.
_Avoid_: Local CLI channel, terminal session

**Agent Event**:
A structured record an assistant emits while working, such as a tool call, a file change, a message or the end of a turn. Assistant state is read only from these, never from terminal text.
_Avoid_: Terminal output, log line

**Agent Catalog**:
The single authoritative registry of execution assistants, their canonical identifiers, aliases, and runtime capabilities.
_Avoid_: Assistant map, agent list

**Selected Execution Assistants** (已选执行助手):
The assistants, among Antigravity, DeepSeek Harness, Codex and Claude Code, that the user enables for step assignments and Dispatches. Past assignments and conversations retain their original assistant.

**Dispatch Preference** (派单偏好):
A user-accepted rule about how Dispatches should be written or staffed, scoped globally, to a category, to a task type, or to one execution assistant, with an optional default assistant (`default_agent`) for Dispatch pre-selection and the Dispatches that motivated it. The workbench renders active preferences with text content into every Dispatch Brief in their scope.
A preference is either active (editable, can be disabled, counts its uses) or a suggestion from a **Dispatch Review** waiting in the Inbox; a dismissed suggestion is never raised again. The old Task Routing rows migrate idempotently (with pre-write backup) into `task_type` Dispatch Preferences with `default_agent`.
_Avoid_: Task Routing Preference, learned style, prompt memory

**Dispatch Review** (派单回顾):
A one-off analysis the user starts from an Inbox reminder that appears after every ten ended Dispatches. It compares generated and sent prompts, suggested and chosen assistants, and outcomes, and proposes Dispatch Preferences as suggestions.

**Orca Dispatch**:
The Dispatch mode used when Orca is installed. Orca manages the workspace and assistant sessions. The Lead Assistant uses its Dispatch Grant with the internal tool command to report results. The Lead Assistant or the user can end the Dispatch. Its grant expires after 24 hours if it remains open.

**Orca Workspace**:
A workspace registered in Orca. A Dispatch can use a selected workspace or register its execution directory with Orca.

**Orca Launch Receipt**:
Orca's acknowledgement that it opened an assistant chat or terminal for a Dispatch. It identifies the launched session and can explain Orca's surface choice.
_Avoid_: Channel hack, launcher script

**Card Workspace** (卡内工作区):
The collaboration space belonging to one Action Card, containing its Dispatches, assistant conversations and Workspace Artifacts.

**Archived Workspace** (已归档工作区):
A Card Workspace whose Action Card is closed or deleted, with its existing assistant conversations retained for reference.

**Execution Directory** (执行目录):
The local directory where an execution assistant works. Action Cards can share an Execution Directory while each retains its own Card Workspace.

**Lead Assistant** (主导助手):
The assistant that receives a multi-assistant Dispatch, starts the other assistants' assignments when the work calls for it, writes each one's Assignment Instruction, and verifies and summarizes their results. It can also do an assignment itself.
In the Built-in Runner it is the one Run the workbench launches for a multi-assistant Dispatch; it starts assignments with the `start_assignment` Workbench Tool and reads their outcomes with `read_assignments`. Naming a Lead is mandatory when more than one assistant is selected.
_Avoid_: Coordinating Assistant, first assistant, Steward

**Assignment Instruction** (分工指令):
What the Lead Assistant tells one assistant to do and deliver for one assignment. An assignment does not start without one.
_Avoid_: Coordinator Instruction, forwarded task

**Assignment** (分工):
In the Built-in Runner, a Run the Lead Assistant starts inside its own Dispatch (same Dispatch id, Card and Execution Directory) with an Assignment Instruction and the related steps. An assignment has no tool to start assignments or to end the Dispatch, and at most three assignments of one Dispatch run at once. The Lead's timeline shows who it started and what it asked; the assignment's timeline points back to the Lead.
_Avoid_: Sub-agent, child dispatch

**Directory Lease** (目录占用):
The claim a running Dispatch, including every assignment it starts, holds on its Execution Directory. Another Dispatch for the same directory is queued (Run state `queued`, with a position) and starts automatically, in order, when the lease is released. An isolated workspace (a git worktree chosen by the user at dispatch time) has its own directory and never queues.
_Avoid_: Lock file, queue slot

**Plan-first Dispatch** (先出方案):
A Dispatch in which the Lead Assistant runs in its own read-only or plan mode and starts nothing until the user approves its plan.

**Settled Outcome**:
The result derived once a Run reaches a terminal state, carrying its summary and any registered Workspace Artifacts. A running Run has no settled outcome.
_Avoid_: Run snapshot, raw result

**Workspace Artifact**:
A file an assistant registers through a Workbench Tool as a deliverable of a Dispatch.

**Dispatch scope**

The selected Action Graph steps and the relationships among them for a Dispatch.

**Built-in Assistant**:
The workbench's own command-palette assistant, which answers and makes Proposals through Workbench Tools, knowing what the user is currently looking at. It never does execution work itself.
_Avoid_: Chatbot, copilot, agent

**Proposal** (提议):
A change the Built-in Assistant wants to make, shown to the user with what changes and why, applied only when the user accepts it (Apply, Edit then apply, or Dismiss). A Proposal still unanswered when the command palette closes becomes an Inbox item.
_Avoid_: Auto action, suggestion card

**Dispatch Co-pilot** (派单副驾驶):
The Built-in Assistant's dispatch flow for the card open in the command palette: it checks that the card has a goal and Completion Criteria (a missing field is filled through a Proposal), shows the Dispatch Prompt rendered from the Dispatch Brief on a Proposal, and sends the Dispatch only when the user applies that Proposal. While the Dispatch runs, the assistant's questions are answered in the palette and go straight to the assistant; afterwards it summarises the outcome and walks the user through the Dispatch's pending verifications. It never writes the prompt itself and does not cover Orca Dispatches yet.

**Suggestion** (建议):
An Inbox item proposing a change to Dispatch Preferences, the Identity Profile, or the Collection Scope, derived from the user's history and carrying its evidence. A dismissed Suggestion is not raised again.
The Identity Profile and Collection Scope kinds are **Learning Suggestions**: each cites at least one existing record as evidence, takes effect only when accepted (through the same save path as a manual edit), and, once dismissed or accepted, is never raised again.
_Avoid_: Learned setting, recommendation

**Learning Review** (学习回顾):
A one-off analysis the user starts from an Inbox reminder that appears once five handled records have not been analysed. Its records are confirmed or ignored Candidates (with the optional **Ignore Reason**) and the user's own messages to the Built-in Assistant; it proposes Learning Suggestions.

**Ignore Reason** (忽略原因):
An optional short text the user can give when ignoring a Candidate. It is kept on the ignored Candidate, cleared on restore, and cited as evidence by Learning Suggestions.

**Model Source** (模型来源):
Where the workbench's own model work runs: an API endpoint, or a locally installed Antigravity, Codex or Claude Code login. Conversation and background work can use different sources. Background work follows conversation until the user chooses a separate source.
_Avoid_: Provider, LLM setting

**Workbench Tool**:
A named capability for reading or writing workbench data, defined once and offered both to the Built-in Assistant and, over MCP, to dispatched assistants under the same rules.
_Avoid_: In-Process Tool, MCP tool, plugin

**Dispatch Grant**:
The permission a dispatched assistant carries when calling Workbench Tools, limited to one Dispatch's card and selected steps and ending with that Dispatch.
_Avoid_: Token, MCP binding

**Assistant Connection** (助手连接):
The opt-in MCP entry the user installs into Claude Code, Codex, Antigravity or DeepSeek Harness from Settings so that an assistant opened by hand can write back without a Dispatch. The workbench edits only its own `workbench_manual` entry, only on the user's click, after a backup. Not installing it leaves the assistant on Dispatch Grants only.
_Avoid_: MCP Binding (the removed ADR-0010 switch), skill install

**Standing Token** (长期令牌):
The per-assistant token an Assistant Connection stores in that assistant's config (the workbench keeps only a hash). It allows reads and inbox-only writes with an explicit `card_id`, never direct card or calendar changes, Lead Assistant tools or `end_dispatch`. The user can revoke or regenerate it; removing the connection revokes it. Its writes are labelled "（手动会话）" (Manual Session).
_Avoid_: API key, long-lived Dispatch Grant

**User Confirmation**:
An explicit action by the user in the workbench UI that authorizes a destructive change or applies an Import Candidate.

**Context Fallback**:
The reduced answer mode used when the configured model rejects tool calling: the Built-in Assistant answers from a bounded snapshot of the latest brief and collected messages instead of making live queries.
_Avoid_: Silent retry, degraded prompt

**User Memory** (retired):
Replaced by **Dispatch Preference** (global scope) and **Identity Profile**. The `memory.md` file is no longer injected into Built-in Assistant chats or read by `read_memory`, and `save_memory` now proposes a global Dispatch Preference or Identity Profile update. Existing non-empty `memory.md` content is preserved untouched on disk and shown read-only once in Dispatch Preferences until dismissed.
_Avoid_: Chat history, training data, fine-tuning

**WeChat Collector**:
The collector CLI the Workbench runs to pull selected WeChat conversations and their attachments into the local archive that feeds briefs, proposals, and the Built-in Assistant.
_Avoid_: Scraper, crawler, bot

**WeChat Collection Run**:
One admitted execution of WeChat collection, including the analysis that turns its messages into Import Candidates. A run can end as success, partial success, failure, or interruption.
_Avoid_: Collection job, scrape

**WeChat Archive Analysis**

A request to generate proposals from a saved normal archive. It uses the existing archive and leaves the collection watermark unchanged.

**Progress Target** (进展目标)

An active Action Card to which a confirmed Import Candidate appends a progress entry.

**Archive-only WeChat Session**

A selected conversation whose messages and eligible attachments stay in a separate local archive. Its content is excluded from analysis, proposals, briefs, and attachment binding.

**WeChat Collection Watermark**

The saved end time used as the starting point for the next incremental collection. A collection can archive messages while keeping the previous watermark.

_In the new Inbox UI (`docs/ux/pages/inbox.md`) users see it as “采集进度” (collection progress): “本次采集保留当前水位线” became “这次采集后不前移进度” and “撤销最近一次推进” became “撤销上次采集进度”. The code and API keep the term watermark._

**Analysis Batch**

One request of a WeChat Archive Analysis. A small archive is one batch holding every conversation; a large one is split into batches of whole conversations. Only a conversation larger than a batch is cut, at message boundaries. Later batches are told which candidates earlier ones found.

**Idle Window**

How long a streamed model request waits without receiving any streamed data (reasoning tokens included) before it stops. It is the only time limit on all Built-in Assistant, Daily Brief, Dispatch Brief, review, and WeChat analysis model calls.

**Analysis Failure Cause**

The named reason an analysis stopped: connection, HTTP error, provider message, truncated, filtered, empty answer, not JSON, idle, evidence lost, cancelled. A stopped analysis keeps no partial result.

**Diagnostic Timeline** (诊断时间线)

The recorded events, progress, and failures for one Dispatch or WeChat Collection Run, viewed by its identifier. A Dispatch timeline covers the lead and its Assignments.

**Daily Brief** (每日简报)

A five-section summary of today's and 48-hour Calendar Entries, active Action Cards, and next steps, streamed from the configured model with an Idle Window and no wall-clock limit. It reads only structured cards, Calendar Entries, and tasks (never raw WeChat messages); on model failure it falls back to a local template built from those same structured records, showing "暂无建议" when no suggestions exist, and displays the exact failure cause in the UI.

**Page Switch** (按页新旧开关)

The browser-local (`localStorage`) toggle per UI unit (`shell`, `board`, `card`, `dispatch`, `calendar`, `inbox`, `settings`) in Settings → Interface Version ("界面版本"). Each unit defaults to `legacy` and falls back to `legacy` when storage is unavailable or when no `next` component is registered for that unit.
_Avoid_: Feature flag service, backend UI toggle

**Fixture Instance** (合成数据实例)

An isolated local Workbench server (default port `19066`, `WORKBENCH_MODE=test` and `WORKBENCH_FIXTURE_MODE=1`) seeded with deterministic, privacy-clean synthetic data across every region and settings tab. It refuses to target `~/.personal-workbench` or any non-empty directory without a fixture marker, disables WeChat collection, and routes all model calls and endpoint probes through deterministic local mocks with zero external network requests.

**Contract Marker** (契约标记)

A `data-feature="<ID>"` HTML attribute placed on every primary entry control of an atomic feature listed in `docs/ux/FEATURES.md` (space-separated when one control serves multiple features). Contract browser tests locate elements via these markers or ARIA roles rather than DOM hierarchy or CSS class names.
_Avoid_: `data-testid` for feature conservation, CSS class selectors

**Feature Check** (功能核对脚本)

The verification command (`scripts/check_features.py`) that parses `docs/ux/FEATURES.md` and approved deletions in `docs/ux/pages/*.md`, then verifies that every non-deleted feature ID in enabled pages has at least one `data-feature` marker in the built frontend bundle (`workbench/static/dist`).

**UI Patrol** (界面巡检)

The automated Playwright + `axe-core` pass (`workbench/patrol.py`) that visits states in `docs/ux/patrol-states.json` on the Fixture Instance (`19066`) at desktop (`1440x900`) and mobile (`390x844`) viewports, safely expands non-mutating controls, collects screenshots, accessibility snapshots, `data-feature` markers, and DOM metrics, and runs deterministic detectors (`workbench/patrol_detectors.py`) into an untracked report directory (`report.json` and `report.md`). It refuses to target `19065` or the real `Data Dir`.

**Design Direction** (设计方向)

The frozen visual direction for the UI/UX rebuild (`DESIGN.md` and `docs/ux/design-direction/`), adopting a light-only Softroster-inspired palette (warm oat canvas, deep pine reserved for at most one primary action per screen, lilac strictly for user-action-needed items and assistant elements, 8 statuses with pairwise ΔE >= 8 and unique icon shapes, and neutral warm selected states with an indicator bar) while conserving all `FEATURES.md` capabilities.

**Design Tokens** (设计令牌)

The single authoritative set of CSS custom properties (`docs/ux/design-direction/tokens.css`, verified by `docs/ux/design-direction/check_tokens.py`, later wired into `src/index.css`) defining surface/ink/border colors, 8-status palettes, 8 real category colors, 3-step body typography scale (`13px`/`15px`/`17px`) plus `22px`/`32px` display headings, spacing, radii, shadows, motion curves, and shell dimensions.
_Avoid_: Raw hex values or ad-hoc pixel sizes in components

**Pending Summary Bar** (待处理摘要条)

The lightweight greeting and count banner at the top of the Board linking directly to the Inbox (lilac accent on the count only, empty-state copy when zero items await review), without duplicating Inbox approve/reject controls on the Board.
