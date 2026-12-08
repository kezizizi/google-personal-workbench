import type { Project, Source, WechatRule } from "./model";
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

export type GeneratedDispatch = { prompt: string; matched_skills: string[]; model_used?: string; notice?: string; assignments?: Record<string, string> };

export type OrcaOptions = { worktrees: { selector: string; name: string; path: string; branch: string }[]; agents: string[] };

export type OrcaLaunch = { outcome: { kind: string; handle: string }; receipt: { detail?: string } };

export interface DispatchRecord {
  id: string;
  timestamp?: string;
  channel: string;
  group_name?: string;
  agents?: string[];
  final_prompt?: string;
  user_edited?: boolean;
}

export interface DispatchStatus {
  state: string;
  warning?: string;
  output?: string;
  exit_code?: number | null;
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
  goal: string; start_at: string; end_at: string; due_at: string; location: string; container_id?: string;
  target_source_id?: string;
  source_day?: string;
  review_reason?: string;
  date_type?: "all" | "timed";
  date_from_message?: boolean;
  needs_due_confirmation?: boolean;
  applying?: boolean;
  applying_action?: string;
  legacy_review?: boolean;
  withdraw_pending?: boolean;
  matches?: Match[];
  result?: { id: string; kind: string; source_kind?: string; local?: boolean; sync_state?: string; existing?: string };
};

export type ProgressSource = { key: string; id: string; summary: string; kind: string; date: string };

export type Match = { id: string; summary: string; start_at: string; end_at: string; due_at: string; location: string };

export type RemoteTarget = { id: string; name?: string; title?: string; writable?: boolean };

export type RemoteTargets = { event?: RemoteTarget[]; task?: RemoteTarget[] };

export type Outcome = { id: string; candidate?: ImportCandidate; error?: string; matches?: Match[]; withdraw_pending?: boolean };

export type Proposal = { summary?: string; name?: string; title?: string; goal?: string; kind?: string; project_id?: string };

export type Progress = { completed: number; total: number; failed: number; unit: string };

export type Stage = { stage: string; state: string; error_detail?: string; skip_reason?: string; progress?: Progress };

export type Run = { run_id: string; state: string; stage: string; stages: Stage[]; elapsed_seconds: number; error?: string;
  progress?: Progress; last_progress_at?: string; outcomes?: { messages: number; watermark_before: string | null; watermark_after: string | null; upload_status?: string } };

export type Runs = { active_runs: Run[]; recent_runs: Run[]; watermark?: { end: string | null; source: "file" | "legacy_archive" | "unset"; undo_run_id?: string } };

export type Log = { filename: string; md_path: string; mtime: string; drive_uploaded?: boolean;
  window?: ArchiveWindow | null; messages?: number; chats_count?: number; analyzed?: boolean;
  landed?: { new_count: number; updated_count: number; pending_count?: number } | null };

export type ArchiveWindow = { start: string; end: string; hours?: number | null; backfilled?: boolean; nominal_start?: string };

export type ArchiveAnalysis = {
  ok: boolean; status: string; model_used: string; generated_at: string;
  chunks: { total?: number; succeeded?: number; failed?: number };
  unprocessed_chunks: number; incomplete_reason: string;
  input_chars: number; analyzed_chars: number; archive_chars: number; truncated: boolean;
  excluded_sessions: number; unresolved_off_model_rules: number;
  chunk_failures: { chunk: number; reason: string; kind: string }[];
  proposals: { summary: string; kind: string; mode: string; category: string;
    due_at: string; start_at: string; goal: string }[];
};

export type Landed = {
  status: string; model_ok: boolean; generated_at: string; new_count: number; updated_count: number; pending_count: number;
  created: { name: string; card_id: string; kind: string; category: string; due_at: string }[];
  updated: { name: string; card_id: string; progress_line: string }[];
  skipped: { summary: string; reason: string }[];
  failures: { summary: string; reason: string; kind: string }[];
};

export type ArchiveDetail = {
  archive: { filename: string; md_path: string; window: ArchiveWindow | null; messages: number;
    chats: { chat: string; count: number }[]; chats_count: number; attachments: boolean;
    analyzed: boolean; landed: { new_count: number; updated_count: number; pending_count?: number } | null };
  analysis: ArchiveAnalysis | null;
  landed: Landed | null;
};

export type Analysis = { ok: boolean; proposals?: Proposal[]; error?: string; status?: string; chunks?: { total: number; failed: number } };

export type Collection = { md_path?: string; total_messages?: number; watermark_advanced?: boolean; upload_status?: string; error?: string; message?: string;
  wechat_auto_apply?: { analyzed: boolean; status: string; new_count: number; updated_count: number;
    created: string[]; updated: string[]; skipped_count: number;
    failures: { reason: string; kind: string }[]; chunks?: { total?: number; succeeded?: number; failed?: number } } };

export type Job<T> = { job_id: string; state: "running" | "finished"; archive?: string; elapsed_seconds: number; progress?: Progress; result?: T };

export type Turn = { turn: number; prompt: string; reply: string; prompt_author?: string; updates?: string[] };

export type CoordinationTask = { number: number; agent: string; task: string; state: string; session_id?: string; instruction?: string };

export type Coordination = { state: string; summary?: string; error?: string; plan_summary?: string;
  plan?: CoordinationTask[]; tasks: CoordinationTask[] };

export type Report = Record<string, unknown>;

export type McpBindingRow = { agent: string; format: string; path: string; available: boolean; installed: boolean; note?: string; changed?: boolean };

export type SyncPreview = { direction: string; idempotency_key: string; remote_count: number; local: object[]; create_count?: number; update_count?: number;
  conflict_detail?: { id: string; name?: string; resolution: string }[]; conflict_policy?: string; cards?: Record<string, number>; targets?: { name?: string; count?: number }[] };

export type Receipt = { direction: string; completed_at?: string; status?: string; state?: string; counts?: Record<string, number>;
  items?: { name?: string; state?: string; error?: string }[]; warnings?: string[] };

export interface UpdateResult {
  current?: string;
  latest?: string;
  available: boolean;
  staged?: boolean;
}

export type ApiResult = { ok?: boolean; error?: string };
export type Health = { google: { enabled: boolean }; drive: { enabled: boolean } };
export type LocalFile = { local_path: string; filename?: string };

type EditableProject = Pick<Project, "name" | "category" | "status" | "background" | "goal" | "completed" |
  "blockers" | "workspace_dir" | "deadline_at" | "action_graph"> & {
  due_at: string; start_at: string; end_at: string; location: string; add_progress: string;
};
export type ProjectUpdate =
  | { action: "create"; id: string; name: string; category: string; status: string; goal: string }
  | ({ action: "update"; id: string } & Partial<EditableProject>)
  | { action: "unlink_source"; id: string }
  | { action: "delete"; id: string; force_local_only?: boolean; delete_google_source?: boolean; google_source?: string[] }
  | { action: "create_from_source"; kind?: Source["kind"]; item_id: string; local: boolean; container_id?: string;
      source_name?: string; summary: string; due_at?: string; end_at?: string; location?: string; notes?: string; category?: string };

export type ScheduleValues = { kind: "event" | "task"; name: string; category: string; location: string;
  start_at: string; end_at: string; deadline_at: string; background: string };
export type SourceIds = { kind: "event" | "task"; item_id?: string; container_id?: string; local: boolean };
export type SourceEdits = Partial<Record<"title" | "notes" | "due_at" | "start_at" | "end_at" | "location" | "category", string>>;
export type SourceConflict = { id: string; field: string; choice: "google" | "workbench";
  conflict?: { google: unknown; workbench: unknown } | NonNullable<Source["remote_conflict"]>;
  channel?: "drive" | "local_schedule"; confirm_notes?: boolean };

export type DispatchScope = { project_id: string; project_name: string; category: string; workspace_dir: string;
  agents: string[]; lead_agent: string; channel: "local_cli" | "direct_chat" | "orca"; objective: string;
  selected_node_ids: string[]; plan_mode: boolean };
export type DispatchRequest = DispatchScope & { client_key: string; prompt: string; selected_node_texts: (string | undefined)[];
  selected_skills: string[]; generated_prompt: string };
export type SessionRequest = { project_id: string; workspace_dir?: string; agent: string; node_ids: string[]; prompt: string;
  mode: "headless" | "pty"; conversation: boolean; plan_mode: boolean; model?: string; effort?: string;
  request_id?: string; isolate_worktree?: boolean; assignments?: { task: string; agent: string; model?: string; effort?: string }[] };

export type SettingsResult = Report & ApiResult & { warning?: string; message?: string };
export type AiSettings = ReturnType<typeof aiSetupPayload>;
export type MessageSettings = { wechat?: boolean; automation?: boolean; schedule_mode?: string; interval_hours?: number;
  fixed_times?: string[]; drive_archive_enabled?: boolean; rules?: WechatRule[]; sources?: { groups: boolean; private: boolean };
  session_rules?: Record<string, string> };
export type GooglePreferences = { google_enabled?: boolean; drive_enabled?: boolean; drive_card_sync?: boolean;
  google_source_category_map?: Record<string, string> };
