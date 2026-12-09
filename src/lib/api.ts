import type { CalendarEntry, CalendarWrite } from "./calendarWeek";
import type { Adapters, GoogleImportReport, Overview, Session, Setup, WechatSessionRow } from "./model";
import type { DetectedAgent, InstallResult } from "./setup";
import type {
  AiSettings, Analysis, ApiResult, ArchiveDetail, AssistantStatus, AttachmentCandidate, ChatHistory, Collection,
  Coordination, DispatchRecord, DispatchRequest, DispatchScope, DispatchStatus, GeneratedDispatch, GooglePreferences, Health,
  ImportCandidate, Job, LocalFile, Log, McpBindingRow, MessageSettings, OrcaLaunch, OrcaOptions, Outcome, Preview,
  ProgressSource, ProjectUpdate, Receipt, RemoteTargets, Report, Runs, ScheduleValues, SessionRequest,
  SettingsResult, Snapshot, SourceConflict, SourceEdits, SourceIds, SwitchPreview, SwitchResult, SyncPreview, Turn,
  UpdateResult,
} from "./apiTypes";

export class ApiError extends Error {
  readonly status: number;
  readonly code?: string;

  constructor(message: string, status: number, code?: string) {
    super(message);
    this.status = status;
    this.code = code;
  }
}

const csrfSelector = 'meta[name="workbench-csrf"]';
let csrfRefresh: Promise<string> | undefined;

function refreshCsrfToken(): Promise<string> {
  csrfRefresh ??= (async () => {
    const page = await fetch("/", { cache: "no-store", redirect: "error" });
    const html = page.ok ? await page.text() : "";
    const token = new DOMParser().parseFromString(html, "text/html")
      .querySelector<HTMLMetaElement>(csrfSelector)?.content;
    if (!token) throw new Error("无法更新本机写入凭据，请刷新工作台。");
    const meta = document.querySelector<HTMLMetaElement>(csrfSelector) ?? document.createElement("meta");
    meta.name = "workbench-csrf";
    meta.content = token;
    if (!meta.isConnected) document.head.append(meta);
    return token;
  })().finally(() => { csrfRefresh = undefined; });
  return csrfRefresh;
}

async function request<T>(path: string, body?: object, retried = false, signal?: AbortSignal): Promise<T> {
  const token = body && (document.querySelector<HTMLMetaElement>(csrfSelector)?.content || await refreshCsrfToken());
  const response = await fetch(path, {
    cache: "no-store",
    signal,
    ...(body && {
      method: "POST",
      headers: { "Content-Type": "application/json", "X-CSRF-Token": token! },
      body: JSON.stringify(body),
    }),
  });
  const payload = await response.json().catch(() => null);
  if (body && response.status === 403 && payload?.error === "Invalid CSRF token.") {
    // The backend returns this before parsing or executing the request.
    if (!retried) {
      if (document.querySelector<HTMLMetaElement>(csrfSelector)?.content === token) await refreshCsrfToken();
      return request<T>(path, body, true, signal);
    }
    throw new ApiError("本机写入凭据已失效，请刷新工作台后重试。", 403);
  }
  if (!response.ok || !payload) {
    throw new ApiError(payload?.error || `请求失败 · ${response.status}`, response.status, payload?.error_code || payload?.code);
  }
  return payload as T;
}

const apiGet = <T>(path: string, signal?: AbortSignal) => request<T>(path, undefined, false, signal);
const apiPost = <T = { ok?: boolean; error?: string }>(path: string, body: object = {}, signal?: AbortSignal) => request<T>(path, body, false, signal);
const openSocket = (path: string) => new WebSocket(`${location.protocol === "https:" ? "wss:" : "ws:"}//${location.host}${path}`);

const assistantAccounts = "/api/assistant-accounts";
const endpointProfiles = "/api/endpoint-profiles";
const dispatchSend = "/api/dispatch/send";
const sessionPath = (id: string, action: string) => `/api/sessions/${encodeURIComponent(id)}/${action}`;

export const api = {
  calendarEntries: (signal?: AbortSignal) => apiGet<{ items: CalendarEntry[] }>("/api/store/calendar-entries", signal),
  cardCalendarEntries: (cardId: string, signal?: AbortSignal) =>
    apiGet<{ items: CalendarEntry[] }>(`/api/store/calendar-entries?${new URLSearchParams({ card_id: cardId })}`, signal),
  calendarOccurrences: (start: string, end: string, signal?: AbortSignal) =>
    apiGet<{ items: CalendarEntry[] }>(`/api/store/calendar-entries?${new URLSearchParams({ start, end })}`, signal),
  calendarLunar: (start: string, end: string, signal?: AbortSignal) =>
    apiGet<{ days: Record<string, string> }>(`/api/calendar/lunar?${new URLSearchParams({ start, end })}`, signal),
  calendarEntry: (id: string, signal?: AbortSignal) =>
    apiGet<{ item: CalendarEntry }>(`/api/store/calendar-entries?${new URLSearchParams({ id })}`, signal),
  writeCalendarEntry: (body: CalendarWrite) =>
    apiPost<{ item: CalendarEntry | null }>("/api/store/calendar-entries", { ...body, actor: { kind: "user", source: "ui" } }),
  overview: (signal?: AbortSignal) => apiGet<Overview>("/api/overview", signal),
  setup: (signal?: AbortSignal) => apiGet<Setup>("/api/setup", signal),
  retryGoogleImport: () => apiPost<GoogleImportReport>("/api/settings/google-import"),
  health: (signal?: AbortSignal) => apiGet<Health>("/api/health", signal),
  sessions: (signal?: AbortSignal) => apiGet<{ sessions: Session[] }>("/api/sessions?include_closed=1", signal),
  saveProject: (body: ProjectUpdate, signal?: AbortSignal) => apiPost<{ id: string }>("/api/projects/upsert", body, signal),
  completeTask: (body: { list_id?: string; task_id: string; local?: boolean; reopen?: boolean }, signal?: AbortSignal) => apiPost<ApiResult>("/api/tasks/complete", body, signal),
  refreshBrief: (signal?: AbortSignal) => apiPost<Pick<Overview, "human_brief" | "brief_generation"> & ApiResult & { skipped?: string }>("/api/brief/refresh", undefined, signal),
  chatHistory: (signal?: AbortSignal) => apiGet<ChatHistory>("/api/llm/chat/history", signal),
  memory: (signal?: AbortSignal) => apiGet<{ content: string }>("/api/memory", signal),
  chat: (body: { message: string }, signal?: AbortSignal) => apiPost<{ ok: boolean; mode: string; reply: string; error?: string; fallback_reason?: string }>("/api/llm/chat", body, signal),
  saveMemory: (body: { content?: string }, signal?: AbortSignal) => apiPost<ApiResult>("/api/memory", body, signal),
  clearChat: (signal?: AbortSignal) => apiPost<ApiResult>("/api/llm/chat/clear", undefined, signal),
  wechatRuns: (signal?: AbortSignal) => apiGet<Runs>("/api/wechat/collect/status?limit=10", signal),
  startAnalysis: (body: { md_path: string }, signal?: AbortSignal) => apiPost<Job<Analysis>>("/api/wechat/analyze/start", body, signal),
  parseText: (body: { text: string }, signal?: AbortSignal) => apiPost<Analysis>("/api/llm/parse-text-proposals", body, signal),
  undoWatermark: (body: { end: string; run_id: string }, signal?: AbortSignal) => apiPost<{ end: string | null }>("/api/wechat/collect/undo-watermark", body, signal),
  startCollection: (body: { mode: "since_last"; no_advance: boolean }, signal?: AbortSignal) => apiPost<Job<Collection>>("/api/wechat/collect/start", body, signal),
  wechatLogs: (signal?: AbortSignal) => apiGet<{ logs: Log[] }>("/api/wechat/recent-logs", signal),
  retryWechatUpload: (body: { filename: string }, signal?: AbortSignal) => apiPost<ApiResult>("/api/wechat/drive/retry", body, signal),
  saveCategory: (body: { action: "create" | "rename"; id?: string; name: string; icon: string; color: string } | { action: "delete"; id: string }, signal?: AbortSignal) => apiPost<ApiResult>("/api/categories/upsert", body, signal),
  saveLocalSchedule: (body: ScheduleValues & { action: "create" | "update"; id: string; bound_project_id?: string; notes?: string }, signal?: AbortSignal) => apiPost<ApiResult>("/api/local-schedules/upsert", body, signal),
  updateSource: (body: SourceIds & SourceEdits & { confirm_notes: boolean; base: Required<Omit<SourceEdits, "category">> }, signal?: AbortSignal) => apiPost<ApiResult>("/api/source/update", body, signal),
  createSchedule: (body: ScheduleValues & { client_key: string }, signal?: AbortSignal) => apiPost<ApiResult & { google?: boolean; warning?: string }>("/api/schedules/create", body, signal),
  resolveSourceConflict: (body: SourceConflict, signal?: AbortSignal) => apiPost<ApiResult>("/api/source/conflict", body, signal),
  deleteSource: (body: SourceIds & { bound_project_id: string; keep_card: boolean }, signal?: AbortSignal) => apiPost<ApiResult>("/api/source/delete", body, signal),
  candidates: (signal?: AbortSignal) => apiGet<{ candidates: ImportCandidate[]; remote_targets?: RemoteTargets; progress_sources?: ProgressSource[] }>("/api/wechat/candidates", signal),
  editCandidates: (body: { ids: string[]; action: string; edits?: object; revision?: number | Record<string, number> }, signal?: AbortSignal) => apiPost<{ results: Outcome[] }>("/api/wechat/candidates", body, signal),
  saveMessages: (body: MessageSettings, signal?: AbortSignal) => apiPost<SettingsResult>("/api/setup/messages", body, signal),
  wechatSessions: (signal?: AbortSignal) => apiGet<{ sessions: WechatSessionRow[]; counts: Record<string, number> }>("/api/wechat/sessions", signal),
  endpointProfiles: (signal?: AbortSignal) => apiGet<Snapshot>(endpointProfiles, signal),
  detectAgents: (signal?: AbortSignal) => apiPost<SettingsResult & { installed?: DetectedAgent[] }>("/api/setup/detect-agents", undefined, signal),
  installSkill: (body?: { overwrite?: boolean }, signal?: AbortSignal) => apiPost<InstallResult>("/api/setup/install-skill", body, signal),
  installWechatCollector: (signal?: AbortSignal) => apiPost<InstallResult>("/api/setup/install-wechat-collector", undefined, signal),
  saveCredential: (body: { provider: string; key: string; builtin_model: string; custom_api: string }, signal?: AbortSignal) => apiPost<ApiResult>("/api/setup/credential", body, signal),
  checkUpdate: (body?: { stage?: boolean }, signal?: AbortSignal) => apiPost<UpdateResult>("/api/update", body, signal),
  mcpBindings: (signal?: AbortSignal) => apiGet<{ server?: { name: string; command?: string }; bindings?: McpBindingRow[]; unsupported?: string[]; prompt?: string }>("/api/mcp/bindings", signal),
  saveMcpBinding: (body: { agent: string; enabled: boolean }, signal?: AbortSignal) => apiPost<{ binding: McpBindingRow }>("/api/mcp/bindings", body, signal),
  previewSync: (body: { direction: string }, signal?: AbortSignal) => apiPost<SyncPreview>("/api/sync/manual/preview", body, signal),
  syncReceipts: (signal?: AbortSignal) => apiGet<{ receipts: Receipt[] }>("/api/sync/manual/receipts?limit=10", signal),
  confirmSync: (body: { direction: string; confirmed: boolean; idempotency_key: string }, signal?: AbortSignal) => apiPost<{ receipt: Receipt }>("/api/sync/manual/confirm", body, signal),
  legacyReport: (signal?: AbortSignal) => apiGet<Report>("/api/migration/legacy", signal),
  createWechatFolder: (signal?: AbortSignal) => apiPost<{ folder: { id: string; name: string } }>("/api/wechat/drive/folder", undefined, signal),
  setupGoogle: (body: { enabled: boolean; client?: unknown; services?: { calendar: boolean; tasks: boolean }; reuse_saved?: boolean }, signal?: AbortSignal) => apiPost<{ url?: string }>("/api/setup/google", body, signal),
  migrateLegacy: (body: { dry_run: boolean }, signal?: AbortSignal) => apiPost<Report>("/api/migration/legacy", body, signal),
  dispatchAdapters: (signal?: AbortSignal) => apiGet<Adapters>("/api/dispatch/adapters", signal),
  orcaOptions: (signal?: AbortSignal) => apiGet<OrcaOptions>("/api/dispatch/orca/options", signal),
  generateDispatch: (body: DispatchScope & { online: boolean; selected_skills: string[] }, signal?: AbortSignal) => apiPost<GeneratedDispatch>("/api/llm/generate-prompt", body, signal),
  createSession: (body: SessionRequest, signal?: AbortSignal) => apiPost<Session>("/api/sessions", body, signal),
  linkAttachments: (body: { project_id: string; files: LocalFile[] }, signal?: AbortSignal) => apiPost<ApiResult>("/api/attachments/link-local", body, signal),
  pickFolder: (signal?: AbortSignal) => apiPost<ApiResult & { path?: string }>("/api/system/pick-folder", undefined, signal),
  openPath: (body: { path: string }, signal?: AbortSignal) => apiPost<ApiResult>("/api/system/open-path", body, signal),
  pickFiles: (signal?: AbortSignal) => apiPost<{ files?: LocalFile[] }>("/api/system/pick-files", undefined, signal),
  attachmentCandidates: (signal?: AbortSignal) => apiGet<{ candidates: AttachmentCandidate[] }>("/api/attachments/candidates", signal),
  uploadAttachment: (body: { project_id: string; filename: string; content_base64: string }, signal?: AbortSignal) => apiPost<ApiResult>("/api/attachments/upload", body, signal),
  completeSetup: (signal?: AbortSignal) => apiPost<ApiResult>("/api/setup/complete", undefined, signal),
  saveAi: (body: AiSettings, signal?: AbortSignal) => apiPost<SettingsResult>("/api/setup/ai", body, signal),
  saveScheduleMode: (body: { mode: string }, signal?: AbortSignal) => apiPost<SettingsResult>("/api/setup/schedule", body, signal),

  wechatArchive: (path: string, signal?: AbortSignal) =>
    apiGet<ArchiveDetail>(`/api/wechat/archive?md_path=${encodeURIComponent(path)}`, signal),
  analysisJob: (id: string, signal?: AbortSignal) => apiGet<Job<Analysis>>(`/api/wechat/jobs/${id}`, signal),
  collectionJob: (id: string, signal?: AbortSignal) => apiGet<Job<Collection>>(`/api/wechat/jobs/${id}`, signal),
  dispatchHistory: (filters: { project_id: string; limit?: string }, signal?: AbortSignal) =>
    apiGet<{ items: DispatchRecord[] }>(`/api/dispatch/history?${new URLSearchParams(filters)}`, signal),
  dispatchStatus: (filters: { project_id: string; dispatch_id: string }) =>
    apiGet<DispatchStatus>(`/api/dispatch/status?${new URLSearchParams(filters)}`),
  assistantStatus: (query: string) => apiGet<Record<string, AssistantStatus>>(`${assistantAccounts}?${query}`),
  loginAssistantAccount: (body: { action: "login"; agent: string; account: string; label: string }) => apiPost(assistantAccounts, body),
  saveAssistantAccount: (body: { action: "save"; agent: string; label: string }) => apiPost(assistantAccounts, body),
  removeAssistantAccount: (body: { action: "remove"; agent: string; account: string }) => apiPost(assistantAccounts, body),
  refreshAssistantAccount: (body: { action: "refresh"; agent: string }) => apiPost(assistantAccounts, body),
  switchAssistantAccount: (body: { action: "switch"; agent: string; account: string; confirmation?: SwitchPreview }) =>
    apiPost<SwitchResult>(assistantAccounts, body),
  saveEndpointProfile: (body: { action: "save"; label: string; platform: string; base_url: string; model: string; key: string }) =>
    apiPost(endpointProfiles, body),
  removeEndpointProfile: (body: { action: "remove"; profile: string }) => apiPost(endpointProfiles, body),
  switchEndpointProfile: (body: { action: "switch"; profile: string; confirmation?: Preview }) =>
    apiPost<Preview & { switched: boolean }>(endpointProfiles, body),
  probeWechat: () => apiPost<SettingsResult>("/api/setup/probe-wechat"),
  saveGooglePreferences: (body: GooglePreferences) => apiPost<SettingsResult>("/api/settings/google-preferences", body),
  saveTimezone: (body: { time_zone: string; browser_time_zone: string }) => apiPost<SettingsResult>("/api/setup/timezone", body),
  saveBriefSettings: (body: { mode: string; time: string }) => apiPost<SettingsResult>("/api/setup/brief", body),
  sendOrcaDispatch: (body: DispatchRequest & { orca_worktree: string; orca_focus: boolean; model?: string; effort?: string }) =>
    apiPost<{ agent: string; orca_launch: OrcaLaunch }>(dispatchSend, body),
  closeSession: (id: string) => apiPost(sessionPath(id, "close")),
  cancelSession: (id: string) => apiPost(sessionPath(id, "cancel")),
  continueSession: (id: string, body: { prompt: string }) => apiPost(sessionPath(id, "continue"), body),
  retryCoordination: (id: string, body: { task_number?: number }) => apiPost<Coordination>(sessionPath(id, "coordination/retry"), body),
  createContinuation: (id: string, body: { prompt: string; agent: string; model: string; effort: string;
    confirmed?: boolean; turn_index?: number; history?: string }) =>
    apiPost<{ confirmation_required?: boolean; session?: Session; created?: boolean }>(sessionPath(id, "continuation"), body),
  approveCoordination: (id: string, body: { instructions: Record<string, string> }) =>
    apiPost<Coordination>(sessionPath(id, "coordination/approve"), body),
  replanCoordination: (id: string) => apiPost<Coordination>(sessionPath(id, "coordination/replan")),
  conversation: (id: string) => apiGet<{ turns: Turn[] }>(sessionPath(id, "conversation")),
  coordination: (id: string) => apiGet<Coordination>(sessionPath(id, "coordination")),
  handoffSession: (id: string, body: { agent: string; summary: string }) =>
    apiPost<Session>(sessionPath(id, "handoff"), body),
  eventsSocket: () => openSocket("/ws/events"),
};
