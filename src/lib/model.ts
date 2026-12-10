export interface Category { id: string; name: string; icon?: string; color?: string }
export type WechatAction = "collect" | "archive_only" | "exclude";
export interface WechatRule {
  match: "kind" | "keyword" | "name" | "id";
  value: string;
  scope: "group" | "private" | "any";
  action: WechatAction;
}
export interface WechatSessionRow {
  id: string; name: string; kind: "group" | "private";
  action: WechatAction; reason: string; source: "session" | "rule" | "builtin" | "fixed" | "pending";
}
export interface Step {
  id: string; text: string; owner: "human" | "agent"; status: "todo" | "in_progress" | "done";
  blocker: string; agents?: string[]; x: number; y: number; w: number; updated_at?: string;
}
export interface Edge { id: string; from: string; to: string; style: string; label: string }
export interface Graph { version: number; nodes: Step[]; edges: Edge[]; allow_empty_graph?: boolean }
export interface NextSchedule {
  id: string; kind: "event" | "task"; title: string;
  start_at: string; end_at: string; due_at: string; location: string; status: string;
}
export interface OverviewEvent {
  id: string; kind: "event"; date: string; time_label: string; summary: string;
  sort_ts?: string; raw_start?: string; raw_end?: string; end_at?: string;
  location?: string; description?: string; category: string; status?: string;
  bound_project_id?: string | null;
}
export interface OverviewTask {
  id: string; kind: "task"; summary: string; due_date: string; raw_start?: string;
  bucket?: string; notes?: string; category: string; status?: string;
  bound_project_id?: string | null;
}
export interface Project {
  id: string; name: string; category: string; status: string; owners?: string[];
  background?: string; goal?: string; completion_criteria?: string; completed?: string[]; blockers?: string[]; next_actions?: string[];
  attachments?: string[]; workspace_dir?: string; local_file_path?: string;
  next_schedule?: NextSchedule | null;
  linked_source?: {
    item_id: string; container_id: string; kind: string; local?: boolean; due_at?: string; end_at?: string; location?: string;
  } | null;
  action_graph?: Graph;
}
export interface Agent {
  id: string; name: string; settings_key?: string; structured_chat?: boolean;
  models?: string[]; default_model?: string; efforts?: string[]; default_effort?: string;
  model_efforts?: Record<string, string[]>;
  structured_model_supported?: boolean;
}
export interface Availability { status?: string; state?: string; available?: boolean; error?: string; reason?: string; ok?: boolean }
export interface Adapters { local_cli?: { agents?: Record<string, Availability & { structured_chat_state?: string; structured_chat_command?: string; structured_chat_path?: string }> } }
export interface Overview {
  candidate_count?: number;
  projects: Project[]; categories: Category[];
  calendar_events?: OverviewEvent[]; tasks?: { items: OverviewTask[] };
  human_brief?: { filename: string; content: string } | null;
  brief_generation?: { mode: string; error?: string } | null; messages_mode?: string;
  agent_catalog: Agent[]; dispatch_adapters?: Adapters; model_configured?: boolean; time_zone?: string; warnings?: string[];
  skills?: LocalSkill[];
}
export type LocalSkill = { name: string; description: string };
export type ModelSource = "api" | "claude" | "codex";

export interface Setup {
  settings: {
    complete?: boolean; step?: number; wechat?: boolean; frequency?: string;
    time_zone?: string;
    brief_mode?: string; brief_time?: string; assistants?: string[];
    tools?: string[]; custom_mode?: string; custom_hours?: number; custom_times?: number[];
    interval_hours?: number; fixed_times?: string[]; wechat_schedule_mode?: string;
    builtin_model?: string; builtin_provider?: string; provider?: string; custom_api?: string;
    conversation_model_source?: ModelSource;
    background_model_source?: ModelSource | "follow";
  };
  keys?: string[];
  catalog?: Record<string, boolean>;
  roles?: Record<string, string>;
  routing?: Record<string, unknown>;
  wechat_filters?: {
    dynamic_only?: boolean;
    session_rules?: Record<string, "collect" | "archive_only" | "exclude" | "pending">;
    legacy_archive_names?: string[];
    rules?: WechatRule[];
    sources?: { groups: boolean; private: boolean };
  };
  assistants_catalog?: Record<string, string>; agent_aliases?: Record<string, string>;
  wechat_schedule?: { schedule_mode?: string; interval_hours?: number; fixed_times?: string[] };
  model_label?: string; background_model_label?: string; time_zone?: string; wechat_available?: boolean;
}
export const cardStates: Record<string, string> = {
  pending: "待启动", in_progress: "进行中", needs_decision: "待拍板", needs_verification: "待核验",
  blocked: "阻塞", done: "已完成", archived: "已归档",
};
export const closedCardStates = ["done", "archived"];
export const stepStates = { todo: "待办", in_progress: "进行中", done: "已完成" };
/** 一次派单或运行的结果状态（历史记录里的旧记录也用这些词）。 */
export const outcomeStates: Record<string, string> = {
  running: "运行中", waiting_input: "待反馈", idle: "空闲", done: "已完成", failed: "失败", interrupted: "已中断", closed: "已关闭",
};
export const dateOf = (card: Project) =>
  card.next_schedule?.due_at || card.next_schedule?.start_at || card.linked_source?.due_at || "";
export const endOf = (card: Project) => card.next_schedule?.end_at || card.linked_source?.end_at || "";
export const locationOf = (card: Project) => card.next_schedule?.location || card.linked_source?.location || "";
export function cardScheduleLabel(card: Project, timeZone?: string): string {
  const start = dateOf(card);
  if (!start) return "";
  const range = dateRangeLabel(start, endOf(card), timeZone);
  const loc = locationOf(card);
  return loc ? `${range} · ${loc}` : range;
}
export function unlinkedScheduleEntries(overview: Overview, category: string, query: string) {
  const needle = query.trim().toLocaleLowerCase();
  return [
    ...(overview.calendar_events || []).map(item => ({
      id: item.id, kind: "event" as const, summary: item.summary, category: item.category,
      when: item.raw_start || item.date || "", end: item.end_at || item.raw_end || "",
      location: item.location || "", notes: item.description || "", bound_project_id: item.bound_project_id,
    })),
    ...(overview.tasks?.items || []).map(item => ({
      id: item.id, kind: "task" as const, summary: item.summary, category: item.category,
      when: item.raw_start || item.due_date || "", end: "",
      location: "", notes: item.notes || "", bound_project_id: item.bound_project_id,
    })),
  ].filter(item => {
    if (item.bound_project_id) return false;
    const catMatch = category === "@all" || (category === "@none"
      ? !overview.categories.some(c => c.id === item.category)
      : item.category === category);
    if (!catMatch) return false;
    return !needle || [item.summary, item.location, item.notes].filter(Boolean).join(" ").toLocaleLowerCase().includes(needle);
  }).sort((a, b) => (!a.when && !b.when ? 0 : !a.when ? 1 : !b.when ? -1 : a.when.localeCompare(b.when)));
}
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
