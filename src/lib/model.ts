export interface Category { id: string; name: string; icon?: string; color?: string }
export type WechatAction = "collect" | "archive_only" | "exclude";
export interface WechatRule {
  match: "keyword" | "name" | "id";
  value: string;
  scope: "group" | "private" | "any";
  action: WechatAction;
}
export interface WechatSessionRow {
  id: string; name: string; kind: "group" | "private";
  action: WechatAction; reason: string; source: "session" | "rule" | "builtin" | "default";
}
export interface Source {
  id: string; summary: string; kind?: "event" | "task"; local?: boolean;
  date?: string; time?: string; raw_start?: string; raw_end?: string; due_date?: string; sort_ts?: string;
  end_at?: string; location?: string; description?: string; notes?: string; status?: string;
  import_progress?: string[];
  remote_conflict?: { fields?: Record<string, { google: unknown; workbench: unknown }> };
  cal_id?: string; cal_name?: string; list_id?: string; list_title?: string;
  bound_project_id?: string | null; category?: string; category_override?: string | null; imported?: boolean;
}
export interface Step {
  id: string; text: string; owner: "human" | "agent"; status: "todo" | "in_progress" | "done";
  blocker: string; agents?: string[]; x: number; y: number; w: number; updated_at?: string;
}
export interface Edge { id: string; from: string; to: string; style: string; label: string }
export interface Graph { version: number; nodes: Step[]; edges: Edge[]; allow_empty_graph?: boolean }
export interface Project {
  id: string; name: string; category: string; status: string; owners?: string[];
  background?: string; goal?: string; completed?: string[]; blockers?: string[]; next_actions?: string[];
  attachments?: string[]; workspace_dir?: string; local_file_path?: string; deadline_at?: string;
  attachment_bindings?: { file_id: string; name: string }[];
  drive_conflicts?: Record<string, { google: unknown; workbench: unknown; google_missing: boolean; workbench_missing: boolean }>;
  linked_source?: {
    item_id: string; container_id: string; kind: string; local?: boolean; due_at?: string; end_at?: string; location?: string;
    source_deleted?: boolean; calendar_event_deleted?: boolean; pending_fields?: Record<string, unknown>; write_error?: string;
    write_conflicts?: Record<string, { google: string | string[]; workbench: string | string[]; reason?: string }>;
  } | null;
  action_graph?: Graph;
}
export interface Agent {
  id: string; name: string; settings_key?: string; pty_command?: string[]; resume_args?: string[]; structured_chat?: boolean;
  models?: string[]; default_model?: string; efforts?: string[]; default_effort?: string; pty_model_supported?: boolean;
  model_efforts?: Record<string, string[]>;
  structured_model_supported?: boolean;
}
export interface Availability { status?: string; state?: string; available?: boolean; error?: string; reason?: string; ok?: boolean }
export interface Adapters { local_cli?: { agents?: Record<string, Availability & { structured_chat_state?: string; structured_chat_command?: string; structured_chat_path?: string }> }; direct_chat?: Availability; deeplink_envelope?: Availability }
export interface Overview {
  deleted_project_ids?: string[];
  candidate_count?: number;
  projects: Project[]; categories: Category[]; calendar_events: Source[]; tasks: { items: Source[] };
  google_capabilities: { enabled: boolean; available: boolean; calendar: boolean; tasks: boolean; drive: boolean };
  google_health?: { actionable?: { code: string; label: string; hint?: string }[]; expiring_soon?: { label: string; hint?: string } | null };
  drive_sync: { state: string; enabled?: boolean; last_message?: string };
  human_brief?: { filename: string; content: string } | null;
  brief_generation?: { mode: string; error?: string } | null; messages_mode?: string;
  agent_catalog: Agent[]; dispatch_adapters?: Adapters; model_configured?: boolean; time_zone?: string; warnings?: string[];
  skills?: LocalSkill[];
}
export type LocalSkill = { name: string; description: string };
export interface Setup {
  google_containers?: { calendars: { id: string; name: string }[]; tasklists: { id: string; title: string }[] };
  google_source_category_map?: Record<string, string>;
  settings: {
    complete?: boolean; step?: number; wechat?: boolean; wechat_automation?: boolean; frequency?: string;
    google_enabled?: boolean; drive_enabled?: boolean; drive_card_sync?: boolean; schedule_mode?: string; time_zone?: string;
    brief_mode?: string; brief_time?: string; assistants?: string[];
    tools?: string[]; custom_mode?: string; custom_hours?: number; custom_times?: number[];
    interval_hours?: number; fixed_times?: string[]; wechat_schedule_mode?: string;
    builtin_model?: string; custom_api?: string;
  };
  catalog?: Record<string, boolean>;
  roles?: Record<string, string>;
  routing?: Record<string, unknown>;
  wechat_filters?: {
    dynamic_only?: boolean;
    drive_archive_enabled?: boolean;
    drive_archive_folder?: string;
    session_rules?: Record<string, "collect" | "archive_only" | "exclude">;
    legacy_archive_names?: string[];
    rules?: WechatRule[];
    sources?: { groups: boolean; private: boolean };
  };
  assistants_catalog?: Record<string, string>; agent_aliases?: Record<string, string>;
  wechat_schedule?: { schedule_mode?: string; interval_hours?: number; fixed_times?: string[] };
  model_label?: string; time_zone?: string; wechat_available?: boolean; google_linked?: boolean; google_has_client?: boolean;
}
export interface Session {
  session_id: string; agent: string; project_id?: string | null; state: string; mode: string;
  project_name?: string; coordinated_by?: string; attempt?: number; replaced_by?: string; coordination_state?: string;
  managed_by_coordination?: boolean;
  assistant_account?: string; model?: string; effort?: string;
  error?: string; last_summary?: string; native_session_id?: string | null;
  turn_index: number; artifacts?: { path: string }[]; orphaned?: boolean; structured_chat?: boolean; coordination_id?: string; node_ids?: string[];
}
export interface Wave {
  wave_id: string; project_id?: string | null; steward_agent: string; current_stage: number; state: string; error?: string;
  stages: { tasks: { title: string; agent: string }[]; worker_session_ids: (string | null)[]; steward_session_id?: string | null;
    steward_result?: { last_summary?: string; error?: string } | null }[];
}

export const cardStates: Record<string, string> = {
  pending: "待启动", in_progress: "进行中", needs_decision: "待拍板", needs_verification: "待核验",
  blocked: "阻塞", done: "已完成", archived: "已归档", deprecated: "已停用",
};
export const closedCardStates = ["done", "archived", "deprecated"];
export const stepStates = { todo: "待办", in_progress: "进行中", done: "已完成" };
export const sessionStates: Record<string, string> = {
  running: "运行中", waiting_input: "待反馈", idle: "空闲", done: "已完成", failed: "失败", interrupted: "已中断", closed: "已关闭",
};
export const dateOf = (card: Project) => card.linked_source?.due_at || card.deadline_at || "";
const scheduleFormatters = new Map<string | undefined, Intl.DateTimeFormat>();
export function scheduleDateTime(value?: string, timeZone?: string | null): string {
  const raw = value?.trim() || "";
  if (!/^[\d-]{10}[T ].*(?:Z|[+-]\d{2}:?\d{2})$/i.test(raw)) return raw.slice(0, 16).replace(" ", "T");
  const date = new Date(raw.replace(" ", "T"));
  if (!Number.isFinite(date.getTime())) return raw.slice(0, 16).replace(" ", "T");
  const zone = timeZone || undefined;
  let formatter = scheduleFormatters.get(zone);
  if (!formatter) {
    formatter = new Intl.DateTimeFormat("en-GB", {
      timeZone: zone, year: "numeric", month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit", hourCycle: "h23",
    });
    scheduleFormatters.set(zone, formatter);
  }
  const parts = Object.fromEntries(formatter.formatToParts(date).map(part => [part.type, part.value]));
  return `${parts.year}-${parts.month}-${parts.day}T${parts.hour}:${parts.minute}`;
}

export const dateLabel = (value?: string, timeZone?: string) => scheduleDateTime(value, timeZone).slice(5).replace("T", " ");
export function dateRangeLabel(start?: string, end?: string, timeZone?: string): string {
  const startLocal = scheduleDateTime(start, timeZone);
  const endLocal = scheduleDateTime(end, timeZone);
  const s = dateLabel(startLocal);
  if (!s) return "";
  if (!endLocal) return s;
  if (endLocal.slice(0, 10) === startLocal.slice(0, 10)) {
    const endTime = endLocal.slice(11);
    return endTime && endTime !== startLocal.slice(11) ? `${s}–${endTime}` : s;
  }
  const e = dateLabel(endLocal);
  return e ? `${s} – ${e}` : s;
}
export const lines = (text: string) => text.split("\n").map(line => line.trim()).filter(Boolean);
export const segment = encodeURIComponent;
