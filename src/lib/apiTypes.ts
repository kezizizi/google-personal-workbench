import type { Project, WechatRule } from "./model";
import type { aiSetupPayload } from "./setup";

export type AssistantStatus = {
  active: string;
  accounts: { id: string; label: string; email?: string }[];
  models: Record<string, string[]>;
  models_known: boolean;
  quota: { label: string; remaining: number; reset_at?: string }[];
  observed_at?: string;
  identity?: string;
  error?: string;
  supported?: boolean;
  slot_digest?: string;
  slot_source?: string;
};

export type SwitchPreview = {
  agent: string; active: string; account: string; affected: [string, number][];
  slot_digest: string; slot_source?: string;
};

export type SwitchResult = SwitchPreview & { switched: boolean };

export type ChatMessage = { role: "user" | "assistant"; content: string };

export type ChatHistory = { messages: ChatMessage[]; model_label?: string };

export type AttachmentCandidate = {
  filename: string; local_path: string; chat: string; sender: string; time: string;
  size_bytes: number | null; bound_cards: string[]; exists: boolean;
};

export type DispatchEvidence = { brief?: Record<string, unknown>; validation?: Record<string, string>; generated_prompt?: string };
export type GeneratedDispatch =
  | { missing: ("goal" | "completion_criteria")[]; completion_criteria_draft?: string; notice?: string }
  | { prompt: string; matched_skills: string[]; model_used?: string; notice?: string; assignments?: Record<string, string>;
      brief: Record<string, unknown>; validation: Record<string, string> };

export type OrcaOptions = { worktrees: { selector: string; name: string; path: string; branch: string }[]; agents: string[] };

export type OrcaLaunch = { outcome: { kind: string; handle: string }; receipt: { detail?: string } };

export interface DispatchRecord {
  id: string;
  timestamp?: string;
  channel: string;
  group_name?: string;
  agents?: string[];
  recommended_agents?: string[];
  generated_prompt?: string;
  final_prompt?: string;
  validation?: Record<string, string>;
  outcome?: { state?: string; last_summary?: string; error?: string };
  user_edited?: boolean;
}

export interface DispatchStatus {
  state: string;
  pending_question?: string;
  warning?: string;
  orca_launch?: { outcome?: { handle?: string }; receipt?: { detail?: string } };
}

export type BalanceLine = { label: string; amount: number; unit: string };

export type Balance = { available: boolean; lines: BalanceLine[]; error?: string; observed_at?: string };

export type Profile = {
  id: string; label: string; platform: string; platform_label: string; base_url: string; model: string;
  has_key: boolean; executable: boolean; active: boolean; balance: Balance;
};

export type Platform = { id: string; label: string; base_url: string; executable: boolean };

export type Snapshot = { active: string; profiles: Profile[]; platforms: Platform[] };

export type Preview = { agent: string; active: string; account: string; affected: [string, number][]; slot_digest: string };

export type ImportCandidate = {
  id: string; state: string; revision: number; summary: string; source: string; evidence: string;
  kind: string; mode: string; category: string; target_project_id: string; background: string;
  goal: string; start_at: string; end_at: string; due_at: string; location: string;
  source_day?: string; review_reason?: string; ignore_reason?: string; attachments: string[];
  source_text: string; source_text_unmatched: boolean;
  result?: { kind: LandingAction; id: string; card_id: string };
};

export type LandingAction = "entry" | "card" | "append";
export type Suggestion = { action: LandingAction | ""; card_id: string; reason: string;
  similar_entries: { id: string; title: string; when: string }[] };
export type CandidateItem = { type: "candidate"; id: string; state: string; title: string; source: string;
  candidate: ImportCandidate; suggestion: Suggestion | null };
/** 助手回写的进展：确认才应用到卡片，退回只记原因（ADR 0024）。 */
export type Verification = {
  id: string; card_id: string; state: "pending" | "confirmed" | "returned"; agent: string; dispatch_id: string; session_id: string;
  summary: string; created_at: string; handled_at: string; return_reason: string; revision: number;
  changes: { progress?: string; status?: string; steps?: { id: string; text?: string; status?: string; blocker?: string }[]; attachments?: string[] };
};
export type VerificationItem = { type: "verification"; id: string; state: string; title: string; source: string;
  verification: Verification; card: { id: string; name: string; status: string } | null };
/** 命令面板里助手的提议（ADR 0027）：应用才执行；关闭面板时没答复的转入收件箱。 */
export type IdentityProfileState = { text: string; revision: string };

/** 助手引导的采集范围（ADR-0044）：三列看板。 */
export type ScopeColumn = "collect" | "archive_only" | "exclude";
export type ScopeSession = { id: string; name: string; kind: "group" | "private"; last_active: string; message_count: number | null };
export type ScopeScan = { scan_id: string; count: number; disclosure: string; sessions: ScopeSession[] };
export type ScopeRow = ScopeSession & {
  column: ScopeColumn; reason: string; suggested: ScopeColumn;
  current: { action: ScopeColumn; reason: string; source: string };
};
export type ScopeKeyword = { pattern: string; reason: string; hits: string[] };
export type ScopeBoardResult = { board: ScopeRow[]; keywords: ScopeKeyword[]; dropped: number };

export type AssistantProposal = {
  id: string; state: "pending" | "applied" | "dismissed"; where: "palette" | "inbox"; revision: number; tool: string;
  arguments: Record<string, unknown>; summary: string; reason: string; card_id: string; card_name: string;
  error: string; created_at: string; handled_at: string;
};
export type ProposalItem = { type: "proposal"; id: string; state: string; title: string; source: string; proposal: AssistantProposal };
export type ProposalAction = { id: string; expected_revision: number; arguments?: Record<string, unknown> };
export type ProposalResult = { id: string; ok: boolean; error?: string; proposal?: AssistantProposal };
export type PaletteContext = { view?: string; card_id?: string; calendar_range?: { start: string; end: string }; inbox_selection?: string[] };
export type CollectionScopeItem = { type: "collection_scope"; id: string; state: "pending"; title: string;
  source: string; kind: "group" | "private" };
export type InboxItem = CandidateItem | VerificationItem | ProposalItem | CollectionScopeItem | PreferenceItem | ReviewItem
  | LearningReviewItem | SuggestionItem;
export type VerificationAction = { id: string; expected_revision: number; reason?: string };
export type VerificationResult = { id: string; ok: boolean; error?: string; verification?: Verification };
/** 卡片动态：一次变更是谁、因为什么、从哪来。额外字段（候选、待核验、会话）随条目带回。 */
export type ActivityEntry = {
  id: string; at: string; card_id: string | null; entity: string; entity_id: string; action: string; revision: number | null;
  actor: { kind: "user" | "assistant" | "candidate" | "system"; name: string; dispatch_id: string; candidate_id: string; source: string };
  changes: Record<string, { before: unknown; after: unknown }>;
  question?: string; answer?: string; instruction?: string; state?: string;
  summary?: string; reason?: string; agent?: string; session_id?: string; verification_id?: string; confirmed_by?: string;
  candidate_id?: string; candidate_source?: string; landing?: string; category_name?: string; entries_deleted?: number; moved?: boolean;
};
export type InboxTypeCount = { type: string; label: string; count: number };
export type Landing = { action: LandingAction; card_id?: string; progress?: string; attachments?: string[]; source_text?: string;
  fields?: Record<string, string> };
export type InboxAction = { id: string; expected_revision: number; landing?: Landing; reason?: string };
export type InboxResult = { id: string; ok: boolean; error?: string; candidate?: ImportCandidate;
  result?: { kind: LandingAction; id: string; card_id: string } };

export type Proposal = { summary?: string; name?: string; title?: string; goal?: string; kind?: string; project_id?: string };

export type Progress = { completed: number; total: number; failed: number; unit: string };

export type Stage = { stage: string; state: string; error_detail?: string; skip_reason?: string; progress?: Progress };

export type Run = { run_id: string; state: string; stage: string; stages: Stage[]; elapsed_seconds: number; error?: string;
  progress?: Progress; last_progress_at?: string; outcomes?: { messages: number; watermark_before: string | null; watermark_after: string | null; } };

export type Runs = { active_runs: Run[]; recent_runs: Run[]; watermark?: { end: string | null; source: "file" | "legacy_archive" | "unset"; undo_run_id?: string } };

export type DiagnosticKind = "dispatch" | "collection";
export type DiagnosticEvent = {
  kind: string; at: string; seq?: number; source_run_id?: string; stage?: string; state?: string;
  text?: string; summary?: string; error_detail?: string; skip_reason?: string; progress?: Progress;
  activity?: { action: string; summary?: string; question?: string; answer?: string };
  outcome?: { state?: string; error?: string; last_summary?: string };
};
export type DiagnosticResult = { id: string; events: DiagnosticEvent[] } & (
  | { kind: "dispatch"; runs: { id: string; agent?: string; state: string; error?: string; conclusion?: string }[] }
  | { kind: "collection"; run: Run }
);

export type Log = { filename: string; md_path: string; mtime: string;
  window?: ArchiveWindow | null; messages?: number; chats_count?: number; analyzed?: boolean };

export type ArchiveWindow = { start: string; end: string; hours?: number | null; backfilled?: boolean; nominal_start?: string };

export type ArchiveAnalysis = {
  ok: boolean; status: string; model_used: string; generated_at: string;
  batches: { total?: number; succeeded?: number };
  input_chars: number; analyzed_chars: number; archive_chars: number; truncated: boolean;
  excluded_sessions: number; unresolved_off_model_rules: number;
  proposals: { summary: string; kind: string; mode: string; category: string;
    due_at: string; start_at: string; goal: string }[];
};

export type ArchiveDetail = {
  archive: { filename: string; md_path: string; window: ArchiveWindow | null; messages: number;
    chats: { chat: string; count: number }[]; chats_count: number; attachments: boolean;
    analyzed: boolean };
  analysis: ArchiveAnalysis | null;
  model_scope?: { sessions: string[]; model_label: string };
};

export type Analysis = { ok: boolean; proposals?: Proposal[]; error?: string; status?: string;
  failure_cause?: string; batches?: { total?: number; succeeded?: number } };

export type Collection = { md_path?: string; total_messages?: number; watermark_advanced?: boolean; error?: string; message?: string;
  analysis?: { analyzed: boolean; status: string; pending_count: number;
    error?: string; failure_cause?: string; batches?: { total?: number; succeeded?: number } } };

export type Job<T> = { job_id: string; state: "running" | "finished"; archive?: string; elapsed_seconds: number; stage?: string; progress?: Progress; result?: T };

export type Report = Record<string, unknown>;




export interface UpdateResult {
  current?: string;
  latest?: string;
  available: boolean;
  staged?: boolean;
}

export type ApiResult = { ok?: boolean; error?: string };
export type LocalFile = { local_path: string; filename?: string };

type EditableProject = Pick<Project, "name" | "category" | "status" | "background" | "goal" | "completion_criteria" |
  "completed" | "workspace_dir" | "deadline_at" | "action_graph"> & {
  due_at: string; start_at: string; end_at: string; location: string; add_progress: string;
};
export type ProjectUpdate =
  | { action: "create"; id: string; name: string; category: string; status: string; goal: string }
  | ({ action: "update"; id: string } & Partial<EditableProject>)
  | { action: "delete"; id: string };

export type ScheduleValues = { kind: "event" | "task"; name: string; category: string; location: string;
  start_at: string; end_at: string; deadline_at: string; background: string };

export type DispatchScope = { project_id: string; project_name: string; category: string; workspace_dir: string;
  agents: string[]; lead_agent: string; channel: "local_cli" | "orca"; objective: string;
  selected_node_ids: string[]; plan_mode: boolean };
export type DispatchRequest = DispatchScope & DispatchEvidence & { client_key: string; prompt: string; selected_node_texts: (string | undefined)[];
  selected_skills: string[]; generated_prompt: string };
export type SettingsResult = Report & ApiResult & { warning?: string; message?: string };
export type AiSettings = ReturnType<typeof aiSetupPayload>;
export type MessageSettings = { wechat?: boolean; schedule_mode?: string; interval_hours?: number;
  fixed_times?: string[]; rules?: WechatRule[]; sources?: { groups: boolean; private: boolean };
  session_rules?: Record<string, string>; scope_decision?: ScopeDecision | ScopeDecision[] };
export type ScopeDecision = { id: string; action: "collect" | "archive_only" | "exclude" };
/** 新会话确认后补分析（ADR 0043）：等待数量、正在跑的任务、最近一次结果。 */
export type BackfillStatus = { messages: number; sessions: number; skipped_old: number;
  last: { ok: boolean; at: string; error?: string; messages?: number; candidates?: number; skipped_old?: number } | null;
  job: { job_id: string; state: "running" | "finished"; stage: string; elapsed_seconds: number;
    progress?: { completed: number; total: number } | null } | null };

/** 内置执行器的一次运行与它的助手事件（ADR 0022）。 */
export type RunState = "queued" | "running" | "done" | "failed" | "interrupted";
export type AgentRun = {
  id: string; agent: string; card_id: string; step_ids: string[]; workspace_dir: string; plan_mode: boolean;
  state: RunState; native_session_id: string; turn_index: number; pending_count: number; awaiting_answer: boolean;
  error: string; model: string; effort: string; prompt: string; created_at: string; updated_at: string; finished_at: string | null;
  /** 多助手派单（ADR 0022）：lead 主导、assignment 是主导启动的分工，同一派单共用 dispatch_id（= 主导运行的编号）。 */
  role?: "solo" | "lead" | "assignment"; team?: string[]; dispatch_id?: string; parent_run_id?: string;
  instruction?: string; conclusion?: string; open_question?: string;
  /** 同目录排队（#56）：state 为 queued 时 queue_position 是位次（1 = 下一个开始）、queue_holder 是占用目录的派单；
   *  isolated 为真时运行在隔离工作区（origin_dir 是原目录）；restart_interrupted 表示工作台重启时被中断，可一键恢复。 */
  queue_position?: number; queue_holder?: string; isolated?: boolean; origin_dir?: string; restart_interrupted?: boolean;
};
export type AgentEventKind = "user_message" | "session" | "turn_started" | "thinking" | "message" | "tool_call"
  | "tool_result" | "file_change" | "test" | "question" | "turn_ended" | "error" | "assignment_started" | "assignment_ended" | "assignments_stopped" | "queued";
export type AgentEvent = {
  seq: number; at: string; kind: AgentEventKind; turn?: number; text?: string; tool?: string; summary?: string;
  paths?: string[]; action?: string; command?: string; ok?: boolean; interrupted?: boolean; prompt?: boolean;
  queued?: boolean; call_id?: string; run_id?: string; run_ids?: string[];
  /** 分工事件（出现在主导的时间线里）：哪个助手、分工指令、相关步骤、结束状态。 */
  agent?: string; instruction?: string; step_ids?: string[]; state?: RunState;
};
export type RunStart = { generated_prompt?: string; recommended_agents?: string[]; preference_ids?: string[]; agent: string; card_id: string; workspace_dir: string; prompt: string; step_ids: string[];
  plan_mode: boolean; model?: string; effort?: string; isolate?: boolean;
  /** 多助手派单：全部成员与主导（必须同时给出，主导是 agents 之一）。 */
  agents?: string[]; lead_agent?: string };

/** 派单偏好（ADR 0036）：范围、内容、依据、启用、使用次数；suggested 是回顾给出、等用户处理的建议。 */
export type PreferenceScope = { kind: "global" | "category" | "agent"; value: string };
export type DispatchPreference = {
  id: string; revision: number; state: "suggested" | "active" | "dismissed"; scope: PreferenceScope; content: string;
  evidence: string; enabled: boolean; use_count: number; source: string; created_at: string; handled_at: string;
};
export type PreferenceItem = { type: "preference"; id: string; state: string; title: string; source: string; preference: DispatchPreference };
export type ReviewItem = { type: "review"; id: string; state: string; title: string; source: string; review: { count: number } };
export type PreferenceAction = { id: string; expected_revision: number; scope?: PreferenceScope; content?: string };
export type PreferenceResult = { id: string; ok: boolean; error?: string; preference?: DispatchPreference };

/** 学习建议（ADR 0038）：对身份档案或采集范围的修改建议，带依据引用；接受才生效。 */
export type ScopeRuleChange = { match: "kind" | "keyword" | "name"; value: string; scope: "group" | "private" | "any";
  action: "collect" | "archive_only" | "exclude" };
export type IdentityChange = { field: "names" | "roles" | "organizations"; value: string }
  | { field: "conversations"; conversation: string; role: string };
export type LearningSuggestion = {
  id: string; revision: number; state: "suggested" | "accepted" | "dismissed"; reason: string; created_at: string; handled_at: string;
  evidence: { ref: string; kind: "candidate" | "message"; text: string }[];
} & ({ kind: "identity"; change: IdentityChange } | { kind: "scope"; change: ScopeRuleChange });
export type SuggestionItem = { type: "suggestion"; id: string; state: string; title: string; source: string; suggestion: LearningSuggestion };
export type LearningReviewItem = { type: "learning_review"; id: string; state: string; title: string; source: string; review: { count: number } };
export type SuggestionAction = { id: string; expected_revision: number; change?: IdentityChange | ScopeRuleChange };
export type SuggestionResult = { id: string; ok: boolean; error?: string; suggestion?: LearningSuggestion };
