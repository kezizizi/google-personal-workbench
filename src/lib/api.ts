import type { CalendarEntry, CalendarWrite } from "./calendarWeek";
import type { Adapters, Overview, Setup, WechatSessionRow } from "./model";
import type { ConnectionAction, ConnectionOverview, ConnectionResult } from "./connections";
import type { DetectedAgent, InstallResult } from "./setup";
import type {
  BackfillStatus,
  AgentEvent, AgentRun, RunStart,
  AiSettings, Analysis, PaletteContext, AssistantProposal, ProposalAction, ProposalResult, ApiResult, ArchiveDetail, AssistantStatus, AttachmentCandidate, ChatHistory, Collection,
  DiagnosticKind, DiagnosticResult, DispatchRecord, DispatchRequest, DispatchScope, DispatchStatus, GeneratedDispatch,
  ActivityEntry, InboxAction, InboxItem, InboxResult, InboxTypeCount, VerificationAction, VerificationResult, Job, LocalFile, Log, MessageSettings, OrcaLaunch, OrcaOptions, Preview,
  ProjectUpdate, Report, Runs, ScheduleValues,
  SettingsResult, Snapshot, SwitchPreview, SwitchResult,
  UpdateResult, IdentityProfileState, ScopeBoardResult, ScopeColumn, ScopeScan, DispatchPreference, SuggestionAction, SuggestionResult, PreferenceAction, PreferenceResult, PreferenceScope,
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

export const api = {
  diagnostics: (kind: DiagnosticKind, id: string) =>
    apiGet<DiagnosticResult>(`/api/diagnostics?${new URLSearchParams({ kind, id })}`),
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
  saveProject: (body: ProjectUpdate, signal?: AbortSignal) => apiPost<{ id: string }>("/api/projects/upsert", body, signal),
  refreshBrief: (signal?: AbortSignal) => apiPost<Pick<Overview, "human_brief" | "brief_generation"> & ApiResult & { skipped?: string }>("/api/brief/refresh", undefined, signal),
  chatHistory: (signal?: AbortSignal) => apiGet<ChatHistory>("/api/llm/chat/history", signal),
  memory: (signal?: AbortSignal) => apiGet<{ content: string; dismissed?: boolean }>("/api/memory", signal),
  dismissLegacyMemory: (signal?: AbortSignal) => apiPost<{ ok: boolean; dismissed: boolean }>("/api/setup/dismiss-legacy-memory", undefined, signal),
  identityProfile: () => apiGet<IdentityProfileState>("/api/identity-profile"),
  saveIdentityProfile: (text: string, expected_revision: string) =>
    apiPost<IdentityProfileState>("/api/identity-profile", { text, expected_revision }),
  chat: (body: { message: string; context?: PaletteContext }, signal?: AbortSignal) => apiPost<{ ok: boolean; mode: string; reply: string; error?: string; fallback_reason?: string; proposals: AssistantProposal[] }>("/api/llm/chat", body, signal),
  inboxProposals: (body: { action: "apply" | "dismiss" | "defer"; items?: ProposalAction[] }, signal?: AbortSignal) =>
    apiPost<{ results: ProposalResult[] }>("/api/inbox/proposals", body, signal),
  inboxPreferences: (body: { action: "accept" | "dismiss"; items: PreferenceAction[] }, signal?: AbortSignal) =>
    apiPost<{ results: PreferenceResult[] }>("/api/inbox/preferences", body, signal),
  inboxSuggestions: (body: { action: "accept" | "dismiss"; items: SuggestionAction[] }, signal?: AbortSignal) =>
    apiPost<{ results: SuggestionResult[] }>("/api/inbox/suggestions", body, signal),
  reviewLearning: (signal?: AbortSignal) =>
    apiPost<{ created: number; reviewed: number }>("/api/learning-suggestions", { action: "review" }, signal),
  dispatchPreferences: (signal?: AbortSignal) =>
    apiGet<{ preferences: DispatchPreference[]; suggestions: DispatchPreference[] }>("/api/dispatch-preferences", signal),
  saveDispatchPreference: (body: { action: "create" | "update" | "delete"; id?: string; expected_revision?: number;
    scope?: PreferenceScope; content?: string; default_agent?: string; enabled?: boolean }, signal?: AbortSignal) =>
    apiPost<{ preference?: DispatchPreference }>("/api/dispatch-preferences", body, signal),
  reviewDispatches: (signal?: AbortSignal) =>
    apiPost<{ created: number; reviewed: number }>("/api/dispatch-preferences", { action: "review" }, signal),
  saveMemory: (body: { content?: string }, signal?: AbortSignal) => apiPost<ApiResult>("/api/memory", body, signal),
  clearChat: (signal?: AbortSignal) => apiPost<ApiResult>("/api/llm/chat/clear", undefined, signal),
  wechatRuns: (signal?: AbortSignal) => apiGet<Runs>("/api/wechat/collect/status?limit=10", signal),
  startAnalysis: (body: { md_path: string }, signal?: AbortSignal) => apiPost<Job<Analysis>>("/api/wechat/analyze/start", body, signal),
  parseText: (body: { text: string }, signal?: AbortSignal) => apiPost<Analysis>("/api/llm/parse-text-proposals", body, signal),
  undoWatermark: (body: { end: string; run_id: string }, signal?: AbortSignal) => apiPost<{ end: string | null }>("/api/wechat/collect/undo-watermark", body, signal),
  startCollection: (body: { mode: "since_last"; no_advance: boolean }, signal?: AbortSignal) => apiPost<Job<Collection>>("/api/wechat/collect/start", body, signal),
  wechatLogs: (signal?: AbortSignal) => apiGet<{ logs: Log[] }>("/api/wechat/recent-logs", signal),
  categoryUsage: (id: string, signal?: AbortSignal) => apiGet<{ usage: { cards: number; entries: number } }>(`/api/store/categories?id=${encodeURIComponent(id)}&usage=1`, signal),
  saveCategory: (body: { action: "create" | "rename"; id?: string; name: string; icon: string; color: string } | { action: "delete"; id: string; delete_entries?: boolean }, signal?: AbortSignal) => apiPost<ApiResult>("/api/categories/upsert", body, signal),
  saveLocalSchedule: (body: ScheduleValues & { action: "create" | "update"; id: string; bound_project_id?: string; notes?: string }, signal?: AbortSignal) => apiPost<ApiResult>("/api/local-schedules/upsert", body, signal),
  inbox: (state: "pending" | "handled", type = "", signal?: AbortSignal) => apiGet<{ types: InboxTypeCount[]; items: InboxItem[]; backfill?: BackfillStatus }>(
    `/api/inbox?state=${state}${type ? `&type=${encodeURIComponent(type)}` : ""}`, signal),
  inboxCandidates: (body: { action: "confirm" | "ignore" | "restore"; items: InboxAction[] }, signal?: AbortSignal) =>
    apiPost<{ results: InboxResult[] }>("/api/inbox/candidates", body, signal),
  inboxVerifications: (body: { action: "confirm" | "return"; items: VerificationAction[] }, signal?: AbortSignal) =>
    apiPost<{ results: VerificationResult[] }>("/api/inbox/verifications", body, signal),
  cardActivity: (cardId: string, signal?: AbortSignal) =>
    apiGet<{ items: ActivityEntry[] }>(`/api/store/activity?${new URLSearchParams({ card_id: cardId, limit: "100" })}`, signal),
  saveMessages: (body: MessageSettings, signal?: AbortSignal) => apiPost<SettingsResult>("/api/setup/messages", body, signal),
  scopeScan: (signal?: AbortSignal) => apiPost<ScopeScan>("/api/wechat/scope", { action: "scan" }, signal),
  scopeDecline: (scan_id: string) => apiPost<{ ok: boolean }>("/api/wechat/scope", { action: "decline", scan_id }),
  scopeIdentity: (scan_id: string, consent: boolean, signal?: AbortSignal) =>
    apiPost<IdentityProfileState>("/api/wechat/scope", { action: "identity", scan_id, consent }, signal),
  scopeConfirmIdentity: (scan_id: string, text: string, expected_revision: string) =>
    apiPost<IdentityProfileState>("/api/wechat/scope", { action: "confirm_identity", scan_id, text, expected_revision }),
  scopeClassify: (scan_id: string, signal?: AbortSignal) =>
    apiPost<ScopeBoardResult>("/api/wechat/scope", { action: "classify", scan_id }, signal),
  scopeApply: (scan_id: string, placement: Record<string, ScopeColumn | "pending">, keywords: string[]) =>
    apiPost<{ ok: boolean; changed: number; keyword_rules: number; undo_available: boolean }>(
      "/api/wechat/scope", { action: "apply", scan_id, placement, keywords }),
  scopeUndo: () => apiPost<{ ok: boolean }>("/api/wechat/scope", { action: "undo" }),
  scopeStatus: () => apiPost<{ undo_available: boolean }>("/api/wechat/scope", { action: "status" }),
  wechatSessions: (signal?: AbortSignal) => apiGet<{ sessions: WechatSessionRow[]; counts: Record<string, number> }>("/api/wechat/sessions", signal),
  endpointProfiles: (signal?: AbortSignal) => apiGet<Snapshot>(endpointProfiles, signal),
  assistantConnections: (signal?: AbortSignal) => apiGet<ConnectionOverview>("/api/assistant-connections", signal),
  assistantConnectionAction: (body: { agent: string; action: ConnectionAction; confirm?: boolean }, signal?: AbortSignal) =>
    apiPost<ConnectionResult>("/api/assistant-connections", body, signal),
  detectAgents: (signal?: AbortSignal) => apiPost<SettingsResult & { installed?: DetectedAgent[] }>("/api/setup/detect-agents", undefined, signal),
  installWechatCollector: (signal?: AbortSignal) => apiPost<InstallResult>("/api/setup/install-wechat-collector", undefined, signal),
  saveCredential: (body: { provider: string; key: string; builtin_model: string; custom_api: string }, signal?: AbortSignal) => apiPost<ApiResult>("/api/setup/credential", body, signal),
  checkUpdate: (body?: { stage?: boolean }, signal?: AbortSignal) => apiPost<UpdateResult>("/api/update", body, signal),
  legacyReport: (signal?: AbortSignal) => apiGet<Report>("/api/migration/legacy", signal),
  migrateLegacy: (body: { dry_run: boolean }, signal?: AbortSignal) => apiPost<Report>("/api/migration/legacy", body, signal),
  dispatchAdapters: (signal?: AbortSignal) => apiGet<Adapters>("/api/dispatch/adapters", signal),
  orcaOptions: (signal?: AbortSignal) => apiGet<OrcaOptions>("/api/dispatch/orca/options", signal),
  generateDispatch: (body: DispatchScope & { online: boolean; selected_skills: string[] }, signal?: AbortSignal) => apiPost<GeneratedDispatch>("/api/llm/generate-prompt", body, signal),
  linkAttachments: (body: { project_id: string; files: LocalFile[] }, signal?: AbortSignal) => apiPost<ApiResult>("/api/attachments/link-local", body, signal),
  pickFolder: (signal?: AbortSignal) => apiPost<ApiResult & { path?: string }>("/api/system/pick-folder", undefined, signal),
  openPath: (body: { path: string }, signal?: AbortSignal) => apiPost<ApiResult>("/api/system/open-path", body, signal),
  pickFiles: (signal?: AbortSignal) => apiPost<{ files?: LocalFile[] }>("/api/system/pick-files", undefined, signal),
  attachmentCandidates: (signal?: AbortSignal) => apiGet<{ candidates: AttachmentCandidate[] }>("/api/attachments/candidates", signal),
  uploadAttachment: (body: { project_id: string; filename: string; content_base64: string }, signal?: AbortSignal) => apiPost<ApiResult>("/api/attachments/upload", body, signal),
  completeSetup: (signal?: AbortSignal) => apiPost<ApiResult>("/api/setup/complete", undefined, signal),
  saveAi: (body: AiSettings, signal?: AbortSignal) => apiPost<SettingsResult>("/api/setup/ai", body, signal),
  saveModelSources: (body: Required<Pick<Setup["settings"], "conversation_model_source" | "background_model_source">>) =>
    apiPost<SettingsResult>("/api/setup/model-sources", body),
  removeGoogleCredential: () => apiPost<{ ok: boolean; removed: boolean }>("/api/setup/remove-google-credential", {}),
  saveScheduleMode: () => apiPost<SettingsResult>("/api/setup/schedule", {}),

  wechatArchive: (path: string, signal?: AbortSignal) =>
    apiGet<ArchiveDetail>(`/api/wechat/archive?md_path=${encodeURIComponent(path)}`, signal),
  wechatBackfill: (action: "start" | "dismiss", signal?: AbortSignal) => apiPost<ApiResult>("/api/wechat/backfill", { action }, signal),
  cancelAnalysis: (body: { job_id: string }, signal?: AbortSignal) => apiPost<Job<Analysis>>("/api/wechat/analyze/cancel", body, signal),
  analysisJob: (id: string, signal?: AbortSignal) => apiGet<Job<Analysis>>(`/api/wechat/jobs/${id}`, signal),
  collectionJob: (id: string, signal?: AbortSignal) => apiGet<Job<Collection>>(`/api/wechat/jobs/${id}`, signal),
  dispatchHistory: (filters: { project_id: string; limit?: string }, signal?: AbortSignal) =>
    apiGet<{ items: DispatchRecord[] }>(`/api/dispatch/history?${new URLSearchParams(filters)}`, signal),
  dispatchStatus: (filters: { project_id: string; dispatch_id: string }) =>
    apiGet<DispatchStatus>(`/api/dispatch/status?${new URLSearchParams(filters)}`),
  endOrcaDispatch: (body: { project_id: string; dispatch_id: string }) =>
    apiPost<{ state: string }>("/api/dispatch/orca/end", body),
  answerOrcaDispatch: (body: { project_id: string; dispatch_id: string; text: string }) =>
    apiPost<{ id: string }>("/api/dispatch/orca/answer", body),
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
  saveTimezone: (body: { time_zone: string; browser_time_zone: string }) => apiPost<SettingsResult>("/api/setup/timezone", body),
  saveBriefSettings: (body: { mode: string; time: string }) => apiPost<SettingsResult>("/api/setup/brief", body),
  sendOrcaDispatch: (body: DispatchRequest & { orca_worktree: string; orca_focus: boolean; model?: string; effort?: string }) =>
    apiPost<{ agent: string; orca_launch: OrcaLaunch }>(dispatchSend, body),
  runs: (signal?: AbortSignal) => apiGet<{ runs: AgentRun[] }>("/api/runs", signal),
  runEvents: (runId: string, after = 0, signal?: AbortSignal) =>
    apiGet<{ events: AgentEvent[] }>(`/api/runs/events?run_id=${encodeURIComponent(runId)}&after=${after}`, signal),
  startRun: (body: RunStart) => apiPost<{ run: AgentRun }>("/api/runs", { action: "start", ...body }),
  interruptRun: (runId: string) => apiPost<{ run: AgentRun }>("/api/runs", { action: "interrupt", run_id: runId }),
  messageRun: (runId: string, text: string) => apiPost<{ run: AgentRun }>("/api/runs", { action: "message", run_id: runId, text }),
  resumeRun: (runId: string, text = "") => apiPost<{ run: AgentRun }>("/api/runs", { action: "resume", run_id: runId, text }),
  eventsSocket: () => openSocket("/ws/events"),
};
