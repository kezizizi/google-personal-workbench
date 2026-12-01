import { browserTimeZone, zonedInput } from "/time_zone.js";
import { ActionCanvas } from "/action_canvas.js";
import { WB_ICON, WB_CAT_ICON, WB_CATEGORY_ICON_CHOICES } from "/icons.js";
const STATUS_LABEL = {
  proposed: "待纳管候选",
  active: "进行中",
  in_progress: "进行中",
  needs_decision: "待拍板",
  needs_verification: "待核验",
  blocked: "卡住",
  pending: "待启动",
  done: "已完成",
  archived: "已完成",
  deprecated: "已停用",
};

const STATUS_RANK = {
  blocked: 0,
  needs_decision: 1,
  in_progress: 2,
  needs_verification: 3,
  pending: 4,
  done: 5,
  archived: 6,
};

const BUCKET_META = [
  { key: "overdue", label: "逾期未完成", cls: "overdue" },
  { key: "today", label: "今天", cls: "" },
  { key: "next_48h", label: "未来 48 小时", cls: "" },
  { key: "within_7d", label: "未来 3 至 7 天", cls: "" },
  { key: "within_14d", label: "未来 8 至 14 天", cls: "" },
  { key: "no_due", label: "无截止日期 Tasks", cls: "" },
];

const OVERVIEW_CACHE_KEY = "workbench_overview_cache_v1";

let STATE = {
  overview: null,
  activeCat: "all",
  searchQuery: "",
  selectedProjectId: null,
  selectedAgents: [],
  warningsDismissed: false,
  dragItem: null,
  wechatProposals: [],
  dispatchDrafts: loadDispatchDrafts(),
  dispatchSelectedNodeIds: [],
  selectedSourceItem: null,
  dispatchLead: "",
  dispatchAgentSettings: {},
  orcaModels: null,
  orcaModelsAt: 0,
};

let ACTION_CANVAS = null;
let OVERVIEW_REQ_SEQ = 0;
function initActionCanvas() {
  if (ACTION_CANVAS) return ACTION_CANVAS;
  ACTION_CANVAS = new ActionCanvas($("action-canvas-shell"), { onDispatch: () => { syncDispatchScopeFromCanvas(); switchDrawerTab("dispatch"); }, onChange: async (graph) => {
    const pid = STATE.selectedProjectId;
    if (!pid) return;
    const res = await apiPost("/api/projects/upsert", { action: "update", id: pid, action_graph: graph });
    if (res.project) upsertLocalProject(res.project);
    saveLocalOverviewCache(STATE.overview);
    renderProjects(); startSyncStatusPolling();
    renderDispatchScope();
  }});
  // 画布节点的"负责 Agent"可选项来自后端清单
  ACTION_CANVAS.getAgents = () => STATE.overview?.assistant_agents || STATE.overview?.agents || [];
  return ACTION_CANVAS;
}
function renderDispatchScope() {
  const box = $("dispatch-scope-box");
  const ids = STATE.dispatchSelectedNodeIds || [];
  box.classList.toggle("hidden", !ids.length);
  const graph = ACTION_CANVAS?.getGraph();
  const nodes = (graph?.nodes || []).filter(n => ids.includes(n.id));
  const chips = nodes.map(n => '<span class="canvas-chip ' + (n.owner === "agent" ? "owner-agent" : "owner-human") + '">' + (n.owner === "agent" ? "Agent" + (Array.isArray(n.agents) && n.agents.length ? "[" + n.agents.join("、") + "]" : "") + " \u8d1f\u8d23" : "\u4eba\u8d1f\u8d23") + ": " + escapeHtml(n.text) + (n.blocker ? " \u25b2" : "") + "</span>");
  const selected = new Set(nodes.map(n => n.id));
  const relations = (graph?.edges || []).filter(e => selected.has(e.from) && selected.has(e.to)).map(e => {
    const from = nodes.find(n => n.id === e.from)?.text || e.from;
    const to = nodes.find(n => n.id === e.to)?.text || e.to;
    const glyph = ({arrow:"\u2192",dashed:"\u21e2",bi_arrow:"\u21c4",line:"\u2014"})[e.style] || "\u2192";
    return '<span class="canvas-relation">' + escapeHtml(from) + " " + glyph + " " + escapeHtml(to) + (e.label ? "\uff08" + escapeHtml(e.label) + "\uff09" : "") + "</span>";
  });
  $("dispatch-scope-steps").innerHTML = chips.concat(relations).join(" ");
}

let SYNC_POLL_TIMER = null;
let SYNC_POLL_COUNT = 0;
let LAST_KNOWN_REVISION = 0;

function pad2(n) {
  return String(n).padStart(2, "0");
}

function activeTimeZone() {
  return STATE.overview?.time_zone || browserTimeZone;
}

function isoToLocalDatetimeInput(isoStr, fallbackTime = "09:00") {
  const value = String(isoStr || "").trim();
  if (/^\d{4}-\d{2}-\d{2}$/.test(value)) return `${value}T${fallbackTime}`;
  if (/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(?::\d{2})?$/.test(value)) return value.slice(0, 16);
  return value ? zonedInput(new Date(value), activeTimeZone()) : "";
}

function isoToDateInput(isoStr) {
  const value = String(isoStr || "").trim();
  if (/^\d{4}-\d{2}-\d{2}$/.test(value)) return value;
  return isoToLocalDatetimeInput(value).slice(0, 10);
}

function addHoursToLocalDatetimeInput(val, hours = 1) {
  const norm = isoToLocalDatetimeInput(val);
  if (!norm) return "";
  const wall = new Date(norm + ":00Z");
  return new Date(wall.getTime() + hours * 3600000).toISOString().slice(0, 16);
}

function nextDateStr(dateStr, days = 1) {
  const s = String(dateStr || "").trim();
  if (!/^\d{4}-\d{2}-\d{2}$/.test(s)) return s;
  const [y, m, d] = s.split("-").map(Number);
  const dt = new Date(Date.UTC(y, m - 1, d + days));
  return `${dt.getUTCFullYear()}-${pad2(dt.getUTCMonth() + 1)}-${pad2(dt.getUTCDate())}`;
}

function loadDispatchDrafts() {
  try {
    const raw = localStorage.getItem("workbench_dispatch_drafts_v1");
    const parsed = raw ? JSON.parse(raw) : {};
    return parsed && typeof parsed === "object" ? parsed : {};
  } catch {
    return {};
  }
}

function persistDispatchDrafts() {
  try {
    localStorage.setItem("workbench_dispatch_drafts_v1", JSON.stringify(STATE.dispatchDrafts));
  } catch {
    // ignore storage quota errors
  }
}

function saveCurrentDispatchDraft(pid = STATE.selectedProjectId, extra = {}) {
  if (!pid) return;
  const prev = STATE.dispatchDrafts[pid] || {};
  STATE.dispatchDrafts[pid] = {
    agents: [...STATE.selectedAgents],
    lead: STATE.dispatchLead || $("dispatch-lead").value || "",
    channel: $("dispatch-channel").value || "direct_chat",
    orcaAgentSettings: JSON.parse(JSON.stringify(orcaAgentSettings())),
    objective: $("dispatch-objective").value || "",
    planMode: $("dispatch-plan-mode") ? $("dispatch-plan-mode").checked : Boolean(prev.planMode),
    promptText: $("dispatch-prompt-text").value || "",
    meta: $("gen-prompt-meta").textContent || "",
    lastGeneratedPrompt: extra.lastGeneratedPrompt !== undefined ? extra.lastGeneratedPrompt : (prev.lastGeneratedPrompt || ""),
    lastSelectedSkills: extra.lastSelectedSkills !== undefined ? extra.lastSelectedSkills : (prev.lastSelectedSkills || []),
    selectedNodeIds: extra.selectedNodeIds !== undefined ? extra.selectedNodeIds : (prev.selectedNodeIds || []),
    lastGeneratedNodeIds: extra.lastGeneratedNodeIds !== undefined ? extra.lastGeneratedNodeIds : (prev.lastGeneratedNodeIds || []),
  };
  persistDispatchDrafts();
}

const $ = (id) => document.getElementById(id);

function escapeHtml(s) {
  return String(s ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

export function showToast(msg, type = "info", durationMs = null) {
  const el = $("toast");
  el.textContent = msg;
  el.className = "toast";
  if (type === "success" || type === "warn" || type === "error") {
    el.classList.add(`toast-${type}`);
  }
  clearTimeout(window.__toastTimer);
  const dur = durationMs ?? (type === "error" ? 4500 : type === "warn" ? 3800 : 2800);
  window.__toastTimer = setTimeout(() => el.classList.add("hidden"), dur);
}

async function withButtonBusy(btn, busyText, fn) {
  if (!btn) return fn();
  if (btn.dataset.busy === "1") return;
  const prevHtml = btn.innerHTML;
  const prevDisabled = btn.disabled;
  btn.dataset.busy = "1";
  btn.disabled = true;
  btn.innerHTML = `<span class="btn-spinner" aria-hidden="true"></span>${escapeHtml(busyText)}`;
  try {
    return await fn();
  } finally {
    delete btn.dataset.busy;
    btn.innerHTML = prevHtml;
    btn.disabled = prevDisabled;
  }
}

async function apiGet(url) {
  const res = await fetch(url);
  if (!res.ok) throw new Error(await res.text());
  return res.json();
}

async function apiPost(url, body) {
  const csrf = document.querySelector('meta[name="workbench-csrf"]')?.content || "";
  const res = await fetch(url, {
    method: "POST",
    headers: { "Content-Type": "application/json", "X-CSRF-Token": csrf },
    body: JSON.stringify(body),
  });
  const data = await res.json();
  if (!res.ok) {
    const error = new Error(data.error || "请求失败");
    error.status = res.status;
    error.payload = data;
    throw error;
  }
  return data;
}

function getTodayStr() {
  return zonedInput(new Date(), activeTimeZone()).slice(0, 10);
}

function formatNowStamp() {
  return zonedInput(new Date(), activeTimeZone()).slice(5).replace("T", " ");
}

function bucketForDate(dateStr) {
  if (!dateStr) return "no_due";
  const today = getTodayStr();
  if (dateStr < today) return "overdue";
  if (dateStr === today) return "today";
  const diff = (new Date(dateStr + "T00:00:00Z") - new Date(today + "T00:00:00Z")) / 86400000;
  if (diff <= 2) return "next_48h";
  if (diff <= 7) return "within_7d";
  return diff <= 14 ? "within_14d" : null;
}

function saveLocalOverviewCache(ov) {
  if (!ov) return;
  const compact = {
    ...ov,
    human_brief: ov.human_brief ? { ...ov.human_brief, content: (ov.human_brief.content || "").slice(0, 12000) } : null,
    attachments: (ov.attachments || []).slice(0, 40).map((a) => ({ ...a, preview: "" })),
    skills: [],
  };
  delete compact.agent_brief;
  try {
    localStorage.setItem(OVERVIEW_CACHE_KEY, JSON.stringify(compact));
  } catch {
    try {
      localStorage.setItem(OVERVIEW_CACHE_KEY, JSON.stringify({
        ...compact,
        human_brief: null,
        attachments: [],
      }));
    } catch {
      // ignore storage quota errors
    }
  }
}

function hydrateFromLocalCache() {
  try {
    const raw = localStorage.getItem(OVERVIEW_CACHE_KEY);
    if (!raw) return false;
    const cached = JSON.parse(raw);
    if (!cached || !Array.isArray(cached.projects)) return false;
    delete cached.agent_brief;
    cached.sync_meta = { ...(cached.sync_meta || {}), remote_refreshing: false };
    STATE.overview = cached;
    renderSyncBadge();
    renderTimeline();
    renderProposed();
    renderProjects();
    renderBrief();
    return true;
  } catch {
    return false;
  }
}

function renderInitialSkeletons() {
  $("timeline-summary").textContent = "加载中…";
  $("timeline-container").innerHTML = Array.from({ length: 5 }, () =>
    `<div class="skeleton-line" style="height:36px;margin-bottom:8px;"></div>`
  ).join("");
  $("projects-grid").innerHTML = `<div class="cards-subgrid">${Array.from({ length: 6 }, () =>
    `<div class="skeleton-card"><div class="skeleton-line" style="width:65%;height:16px;"></div><div class="skeleton-line" style="width:90%;height:12px;"></div><div class="skeleton-line" style="width:45%;height:12px;"></div></div>`
  ).join("")}</div>`;
}

function cloneJson(val) {
  return JSON.parse(JSON.stringify(val));
}

function syncTimelineBindings() {
  if (!STATE.overview) return;
  const boundMap = new Map();
  for (const p of STATE.overview.projects || []) {
    if (p.status === "archived" || p.status === "deprecated") continue;
    const ls = p.linked_source;
    if (ls && ls.kind && ls.item_id) {
      boundMap.set(`${ls.kind}:${ls.item_id}:${Boolean(ls.local)}`, p.id);
    }
  }
  for (const e of STATE.overview.calendar_events || []) {
    e.bound_project_id = boundMap.get(`event:${e.id || ""}:${Boolean(e.local)}`) || null;
  }
  for (const t of STATE.overview.tasks?.items || []) {
    t.bound_project_id = boundMap.get(`task:${t.id || ""}:${Boolean(t.local)}`) || null;
  }
}

function driveSyncOn() {
  const state = STATE.overview?.drive_sync?.state;
  return Boolean(state && state !== "disabled");
}

function savedToastText(hasSource, hasTime = false) {
  if (!driveSyncOn()) {
    return hasSource && hasTime ? "已保存，含绑定日程与时间" : (hasSource ? "已保存，含绑定日程" : "已保存");
  }
  return "已保存，等待同步 Drive";
}

function upsertLocalProject(proj, { prepend = false } = {}) {
  if (!STATE.overview || !proj || !proj.id) return;
  const list = STATE.overview.projects || (STATE.overview.projects = []);
  const idx = list.findIndex((p) => p.id === proj.id);
  if (idx >= 0) {
    list[idx] = proj;
  } else if (prepend) {
    list.unshift(proj);
  } else {
    list.push(proj);
  }
}

function removeLocalProject(pid) {
  if (!STATE.overview || !pid) return;
  STATE.overview.projects = (STATE.overview.projects || []).filter((p) => p.id !== pid);
}

function markLocalSyncing({ drive = true, source = false, message = "正在同步…" } = {}) {
  if (!STATE.overview) return;
  if (drive && STATE.overview.drive_sync && STATE.overview.drive_sync.state !== "disabled") {
    STATE.overview.drive_sync = {
      ...STATE.overview.drive_sync,
      state: "syncing",
      last_message: message,
    };
  }
  if (source && STATE.overview.sync_meta?.source_sync?.state !== "disabled") {
    const meta = STATE.overview.sync_meta || (STATE.overview.sync_meta = {});
    const src = meta.source_sync || (meta.source_sync = { pending: 0, state: "idle", last_message: "就绪" });
    src.pending = Math.max(1, Number(src.pending || 0));
    src.state = "syncing";
    src.last_message = message;
  }
}

function rerenderBoardAndTimeline() {
  if (!STATE.overview) return;
  syncTimelineBindings();
  renderSyncBadge();
  renderTimeline();
  renderProposed();
  renderProjects();
  saveLocalOverviewCache(STATE.overview);
}

function closeProjectDrawer() {
  if (STATE.selectedProjectId) {
    saveCurrentDispatchDraft(STATE.selectedProjectId);
    STATE.selectedProjectId = null;
  }
  $("project-drawer").classList.add("hidden");
  document.querySelectorAll(".card.highlighted").forEach((el) => el.classList.remove("highlighted"));
  document.querySelectorAll(".tl-item.linked-active").forEach((el) => el.classList.remove("linked-active"));
  clearTimelineSelection();
}

/* 左栏条目点击后的选中反馈：蓝框 + 淡蓝底，与右侧详情联动 */
function selectTimelineRow(item) {
  STATE.selectedTimelineId = item?.id || null;
  document.querySelectorAll(".tl-item.is-selected").forEach((el) => el.classList.remove("is-selected"));
  if (!STATE.selectedTimelineId) return;
  const el = document.querySelector(`.tl-item[data-tl-id="${CSS.escape(STATE.selectedTimelineId)}"]`);
  if (el) el.classList.add("is-selected");
}

function clearTimelineSelection() {
  STATE.selectedTimelineId = null;
  document.querySelectorAll(".tl-item.is-selected").forEach((el) => el.classList.remove("is-selected"));
}

function buildSourcePayload(item) {
  if (item.local) {
    return {
      action: "create_from_source",
      kind: item.kind === "task" ? "task" : "event",
      item_id: item.id,
      container_id: "local",
      source_name: "本地日程",
      summary: item.summary,
      due_at: item.raw_start || item.sort_ts || item.due_date || item.date || "",
      end_at: item.end_at || "",
      location: item.location || "",
      notes: item.description || item.notes || "",
      local: true,
      category: item.category || "",
      status: item.status || "",
      goal: item.goal || "",
      background: item.description || item.notes || "",
    };
  }
  if (item.kind === "event") {
    return {
      action: "create_from_source",
      kind: "event",
      item_id: item.id,
      container_id: item.cal_id,
      source_name: item.cal_name,
      summary: item.summary,
      due_at: item.raw_start || item.sort_ts || item.date,
      end_at: item.raw_end || item.end_at || "",
      location: item.location || "",
      notes: item.description || "",
    };
  }
  return {
    action: "create_from_source",
    kind: "task",
    item_id: item.id,
    container_id: item.list_id,
    source_name: item.list_title,
    summary: item.summary,
    due_at: item.due_date || "",
    location: "",
    notes: item.notes || "",
  };
}

async function sendSourceToBoard(item, triggerBtn = null) {
  return withButtonBusy(triggerBtn, "上板中…", async () => {
    try {
      const res = await apiPost("/api/projects/upsert", buildSourcePayload(item));
      if (res.project) {
        upsertLocalProject(res.project, { prepend: !res.already_exists });
      }
      STATE.selectedProjectId = res.id;
      markLocalSyncing({ drive: true });
      rerenderBoardAndTimeline();
      startSyncStatusPolling();
      if (res.already_exists) {
        showToast("该事项已在工作台，已为你高亮定位");
      } else {
        showToast(`已生成卡片：${item.summary}`, "success");
      }
      const cardEl = document.querySelector(`[data-pid="${CSS.escape(res.id)}"]`);
      if (cardEl) cardEl.scrollIntoView({ behavior: "smooth", block: "center" });
    } catch (err) {
      showToast(`上板失败：${err.message}`, "error");
    }
  });
}

async function completeTaskOptimistic(item, rowEl = null) {
  if (!STATE.overview || !item || item.kind !== "task") return;
  const prevTasks = cloneJson(STATE.overview.tasks || { counts: {}, items: [] });
  const prevProjects = cloneJson(STATE.overview.projects || []);
  const stamp = formatNowStamp();

  if (rowEl) rowEl.classList.add("completing");

  STATE.overview.tasks = STATE.overview.tasks || { counts: {}, items: [] };
  STATE.overview.tasks.items = (STATE.overview.tasks.items || []).filter((t) => t.id !== item.id || Boolean(t.local) !== Boolean(item.local));
  for (const p of STATE.overview.projects || []) {
    if (p.linked_source?.kind === "task" && p.linked_source?.item_id === item.id && Boolean(p.linked_source.local) === Boolean(item.local)) {
      p.status = "done";
      p.linked_source.remote_completed = true;
      const msg = `${stamp} 已在左栏勾选完成待办`;
      p.completed = p.completed || [];
      if (!p.completed.includes(msg)) p.completed.push(msg);
      if (STATE.selectedProjectId === p.id) closeProjectDrawer();
    }
  }
  markLocalSyncing({ drive: true });
  rerenderBoardAndTimeline();
  showToast(`已完成：${item.summary}`, "success");

  try {
    const res = await apiPost("/api/tasks/complete", { list_id: item.list_id, task_id: item.id });
    for (const up of res.updated_projects || []) {
      upsertLocalProject(up);
    }
    rerenderBoardAndTimeline();
    startSyncStatusPolling();
  } catch (err) {
    STATE.overview.tasks = prevTasks;
    STATE.overview.projects = prevProjects;
    rerenderBoardAndTimeline();
    showToast(`完成失败：${err.message}`, "error");
  }
}

async function changeCardStatusOptimistic(pid, newStatus, successMsg, triggerBtn = null) {
  if (!STATE.overview || !pid) return;
  const prevProjects = cloneJson(STATE.overview.projects || []);
  const prevTasks = cloneJson(STATE.overview.tasks || { counts: {}, items: [] });
  const target = (STATE.overview.projects || []).find((x) => x.id === pid);
  if (!target) return;

  const isCompleting = newStatus === "done" || newStatus === "archived";
  target.status = newStatus;
  if (isCompleting && target.linked_source?.kind === "task" && target.linked_source?.item_id) {
    const tid = target.linked_source.item_id;
    STATE.overview.tasks.items = (STATE.overview.tasks?.items || []).filter((t) => t.id !== tid || Boolean(t.local) !== Boolean(target.linked_source.local));
  }
  if (isCompleting && STATE.selectedProjectId === pid) {
    closeProjectDrawer();
  }
  markLocalSyncing({ drive: true, source: Boolean(target.linked_source && !target.linked_source.local) });
  rerenderBoardAndTimeline();

  return withButtonBusy(triggerBtn, "更新中…", async () => {
    try {
      const res = await apiPost("/api/projects/upsert", { action: "update", id: pid, status: newStatus });
      if (res.project) upsertLocalProject(res.project);
      if (target.linked_source?.local) await loadOverview(false, {localOnly: true, silent: true}).catch(() => {});
      rerenderBoardAndTimeline();
      startSyncStatusPolling();
      showToast(successMsg, "success");
    } catch (err) {
      STATE.overview.projects = prevProjects;
      STATE.overview.tasks = prevTasks;
      rerenderBoardAndTimeline();
      showToast(`状态更新失败：${err.message}`, "error");
    }
  });
}

function buildTimelineRow(item) {
  const row = document.createElement("div");
  row.className = "tl-item";
  row.draggable = true;
  row.tabIndex = 0;
  if (item.id) row.dataset.tlId = item.id;
  if (STATE.selectedProjectId && item.bound_project_id === STATE.selectedProjectId) {
    row.classList.add("linked-active");
  }
  if (STATE.selectedTimelineId && item.id === STATE.selectedTimelineId) {
    row.classList.add("is-selected");
  }

  row.addEventListener("dragstart", (ev) => {
    STATE.dragItem = item;
    row.classList.add("dragging");
    ev.dataTransfer.effectAllowed = "copy";
    ev.dataTransfer.setData("text/plain", item.id || "");
  });
  row.addEventListener("dragend", () => {
    row.classList.remove("dragging");
    $("main-drop-zone").classList.remove("drag-over");
    $("drop-zone-hint").classList.add("hidden");
  });

  if (item.kind === "task") {
    const chk = document.createElement("input");
    chk.type = "checkbox";
    chk.className = "tl-check";
    chk.title = "完成待办";
    chk.addEventListener("click", (ev) => {
      ev.stopPropagation();
      chk.disabled = true;
      completeTaskOptimistic(item, row);
    });
    row.appendChild(chk);
  }

  const body = document.createElement("div");
  body.className = "tl-body";
  const timeTag = item.kind === "event"
    ? `${item.date.slice(5)} ${item.time_label}`
    : (item.due_date ? item.due_date.slice(5) : "无日期");
  const srcTag = item.kind === "event" ? item.cal_name : item.list_title;

  body.innerHTML = `
    <div class="tl-title">${escapeHtml(item.summary)}</div>
    <div class="tl-meta">
      <span>${escapeHtml(timeTag)} · ${escapeHtml(srcTag)}</span>
    </div>
  `;
  row.appendChild(body);

  const act = document.createElement("div");
  act.className = "tl-action";
  if (item.bound_project_id) {
    const details = document.createElement("button");
    details.type = "button";
    details.className = "tl-bound-tag";
    details.textContent = "已上板";
    details.title = "编辑来源详情";
    details.setAttribute("aria-label", "编辑来源详情");
    details.addEventListener("click", (event) => {
      event.stopPropagation();
      selectTimelineRow(item);
      openSourceDetailModal(item);
    });
    act.appendChild(details);
  } else {
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "tl-add-btn";
    btn.textContent = "+ 上板";
    btn.addEventListener("click", (ev) => {
      ev.stopPropagation();
      sendSourceToBoard(item, btn);
    });
    act.appendChild(btn);
  }
  row.appendChild(act);

  row.addEventListener("click", () => {
    selectTimelineRow(item);
    if (item.bound_project_id) {
      openProjectDrawer(item.bound_project_id, "progress");
      const cardEl = document.querySelector(`[data-pid="${CSS.escape(item.bound_project_id)}"]`);
      if (cardEl) cardEl.scrollIntoView({ behavior: "smooth", block: "center" });
    } else {
      openSourceDetailModal(item);
    }
  });

  // 键盘也能选中，回车等同点击
  row.addEventListener("keydown", (ev) => {
    if (ev.target === row && (ev.key === "Enter" || ev.key === " ")) {
      ev.preventDefault();
      row.click();
    }
  });

  row.addEventListener("dblclick", () => {
    if (item.bound_project_id) {
      openProjectDrawer(item.bound_project_id, "progress");
    } else {
      sendSourceToBoard(item);
    }
  });

  return row;
}

function renderTimeline() {
  const container = $("timeline-container");
  const events = STATE.overview?.calendar_events || [];
  const tasks = STATE.overview?.tasks?.items || [];

  const groups = { overdue: [], today: [], next_48h: [], within_7d: [], within_14d: [], no_due: [] };
  for (const e of events) groups[bucketForDate(e.date)]?.push(e);
  for (const t of tasks) groups[t.due_date ? bucketForDate(t.due_date) : "no_due"]?.push(t);

  $("timeline-summary").textContent = `今日 ${groups.today.length}`;

  container.innerHTML = "";
  let totalRendered = 0;

  for (const b of BUCKET_META) {
    const items = groups[b.key] || [];
    if (!items.length) continue;
    totalRendered += items.length;

    if (b.key === "no_due") {
      const details = document.createElement("details");
      details.className = "tl-collapse";
      const sum = document.createElement("summary");
      sum.textContent = `无截止日期的待办 · ${items.length}`;
      details.appendChild(sum);
      for (const item of items) details.appendChild(buildTimelineRow(item));
      container.appendChild(details);
      continue;
    }

    const block = document.createElement("div");
    block.className = "group-block";
    block.innerHTML = `<div class="group-title ${b.cls}"><span>${b.label}</span><span>${items.length}</span></div>`;
    for (const item of items) block.appendChild(buildTimelineRow(item));
    container.appendChild(block);
  }

  if (!totalRendered) {
    container.innerHTML = `<p class="empty-state">未来 14 天暂无日程或待办。</p>`;
  }
}

function renderProposed() {
  const banner = $("proposed-banner");
  const proposed = (STATE.overview?.projects || []).filter((p) => p.status === "proposed");
  if (!proposed.length) {
    banner.classList.add("hidden");
    banner.innerHTML = "";
    return;
  }
  banner.classList.remove("hidden");
  banner.innerHTML = `<div class="group-title" style="padding:0;margin-bottom:4px;"><span>AI 候选事务 ${proposed.length} 条</span></div>`;
  for (const p of proposed) {
    const row = document.createElement("div");
    row.className = "proposed-row";
    row.innerHTML = `
      <div>
        <strong>${escapeHtml(p.name)}</strong>
        <span class="meta-text"> · ${escapeHtml(p.provenance || "")}</span>
      </div>
      <div style="display:flex;gap:6px;">
        <button class="btn btn-primary btn-sm" data-accept="${escapeHtml(p.id)}">纳管</button>
        <button class="btn btn-ghost btn-sm" data-dismiss="${escapeHtml(p.id)}">忽略</button>
      </div>
    `;
    row.querySelector(`[data-accept]`).addEventListener("click", (ev) => {
      changeCardStatusOptimistic(p.id, "in_progress", `已纳管：${p.name}`, ev.currentTarget);
    });
    row.querySelector(`[data-dismiss]`).addEventListener("click", async (ev) => {
      const prevProjects = cloneJson(STATE.overview.projects || []);
      removeLocalProject(p.id);
      markLocalSyncing({ drive: true });
      rerenderBoardAndTimeline();
      await withButtonBusy(ev.currentTarget, "忽略中…", async () => {
        try {
          await apiPost("/api/projects/upsert", { action: "delete", id: p.id });
          startSyncStatusPolling();
          showToast(`已忽略：${p.name}`);
        } catch (err) {
          STATE.overview.projects = prevProjects;
          rerenderBoardAndTimeline();
          showToast(`操作失败：${err.message}`, "error");
        }
      });
    });
    banner.appendChild(row);
  }
}

function renderCategoryTabs() {
  const categories = STATE.overview?.categories || [];
  const all = (STATE.overview?.projects || []).filter((p) => p.status !== "proposed" && p.status !== "deprecated");
  const counts = { all: 0, archived: 0 };
  for (const c of categories) counts[c.id] = 0;

  for (const p of all) {
    if (p.status === "archived" || p.status === "done") {
      counts.archived += 1;
    } else {
      counts.all += 1;
      if (counts[p.category] !== undefined) counts[p.category] += 1;
    }
  }

  const wrap = $("category-tabs");
  wrap.innerHTML = "";

  const makeTab = (id, label) => {
    const btn = document.createElement("button");
    btn.className = `tab-btn ${STATE.activeCat === id ? "active" : ""}`;
    const countHtml = counts[id] ? `<span class="tab-count">${counts[id]}</span>` : "";
    const catIcon = (categories.find((c) => c.id === id)?.icon) || WB_CAT_ICON[id] || "layers";
    btn.innerHTML = `${WB_ICON(catIcon, "icon-sm")}<span>${escapeHtml(label)}</span>${countHtml}`;
    btn.addEventListener("click", () => {
      STATE.activeCat = id;
      renderCategoryTabs();
      renderProjects();
    });
    wrap.appendChild(btn);
  };

  makeTab("all", "全部");
  for (const c of categories) makeTab(c.id, c.name);
  makeTab("archived", "已完成");

  const catOptions = categories.map((c) => `<option value="${escapeHtml(c.id)}">${escapeHtml(c.name)}</option>`).join("");
  $("edit-category").innerHTML = catOptions;
}

function formatDueBadge(dueAt) {
  if (!dueAt) return null;
  const display = dueAt.includes("T") ? isoToLocalDatetimeInput(dueAt) || dueAt : dueAt;
  const datePart = display.slice(0, 10);
  const timePart = display.slice(11, 16);
  const label = timePart && timePart !== "00:00" ? `${datePart.slice(5)} ${timePart}` : datePart.slice(5);
  const today = getTodayStr();
  const diff = (new Date(datePart + "T00:00:00Z") - new Date(today + "T00:00:00Z")) / 86400000;
  let cls = "";
  if (diff < 0) cls = "overdue";
  else if (diff <= 2) cls = "soon";
  return { label, cls };
}

function createCardElement(p) {
  const card = document.createElement("div");
  card.className = "card";
  card.dataset.pid = p.id;
  if (STATE.selectedProjectId === p.id) card.classList.add("highlighted");

  const ls = p.linked_source;
  const badge = ls?.due_at ? formatDueBadge(ls.due_at) : null;
  const localSchedule = p.local_schedule;
  const localBadge = !ls && localSchedule?.start_at ? formatDueBadge(localSchedule.start_at) : null;
  const dueHtml = ls
    ? `<div class="card-due-row">
         ${badge ? `<span class="due-badge ${badge.cls}">${escapeHtml(badge.label)}</span>` : ""}
         <span class="meta-text">${escapeHtml(ls.source_name || "")}</span>
       </div>`
    : localBadge
      ? `<div class="card-due-row">
           <span class="due-badge ${localBadge.cls}">${escapeHtml(localBadge.label)}</span>
           <span class="meta-text">本地日程</span>
         </div>`
      : "";

  const graphNodes = p.action_graph?.nodes || [];
  const graphEdges = p.action_graph?.edges || [];
  const activeNodes = graphNodes.filter((n) => n.status !== "done");
  // 起点 = 没有被其他未完成步骤指向的步骤；改起点或删连线后自动跟着变
  const activeIds = new Set(activeNodes.map((n) => n.id));
  const pointedIds = new Set(
    graphEdges.filter((e) => activeIds.has(e.from) && activeIds.has(e.to)).map((e) => e.to)
  );
  const rootNodes = activeNodes.filter((n) => !pointedIds.has(n.id));
  const startNodes = rootNodes.length ? rootNodes : activeNodes;
  const SHOW_LIMIT = 3;
  const shownNodes = startNodes.slice(0, SHOW_LIMIT);
  const nextHtml = shownNodes.length
    ? shownNodes
        .map(
          (n) =>
            `<span class="card-next-item"><span class="owner-tag ${n.owner === "agent" ? "agent" : "human"}">${n.owner === "agent" ? "Agent" : "人"}</span>${n.owner === "agent" && Array.isArray(n.agents) && n.agents.length ? `<span class="owner-agents">${escapeHtml(n.agents.slice(0, 2).join("、"))}${n.agents.length > 2 ? `+${n.agents.length - 2}` : ""}</span>` : ""}<span class="card-next-text">${escapeHtml(n.text || "")}</span></span>`
        )
        .join("") +
      (startNodes.length > shownNodes.length
        ? `<span class="card-next-more">另有 ${startNodes.length - shownNodes.length} 个起点</span>`
        : "")
    : `<span class="card-next-item"><span class="card-next-text">${escapeHtml((p.next_actions || [])[0] || p.goal || "暂无待办")}</span></span>`;
  const graphBlocker = activeNodes.find((n) => n.blocker)?.blocker;
  const blockerText = graphBlocker || (p.blockers || [])[0];
  const blockerHtml = blockerText
    ? `<div class="card-blocker" title="${escapeHtml(blockerText)}">▲ ${escapeHtml(blockerText)}</div>`
    : "";

  const catObj = (STATE.overview?.categories || []).find((c) => c.id === p.category);
  const catLabel = catObj ? catObj.name : (p.category || "");
  const orphanHtml = p.remote_missing
    ? `<div><button class="remote-missing-badge" type="button" data-archive-orphan>远端已完成或删除 · 标记完成</button></div>`
    : "";
  const calendarDeletedHtml = p.linked_source?.kind === "event" && p.linked_source?.calendar_event_deleted
    ? `<div class="card-source-warning" role="status">关联的 Google 日程已删除，事务卡仍保留。</div>`
    : "";
  const isArchivedView = p.status === "archived" || p.status === "done";
  const doneOrRestoreBtn = isArchivedView
    ? `<button class="card-hover-btn" data-restore type="button">恢复进行中</button>`
    : `<button class="card-hover-btn done-btn" data-done type="button">${WB_ICON("check", "icon-sm")}完成</button>
       <button class="card-hover-btn" data-disp type="button">${WB_ICON("send", "icon-sm")}派单</button>`;

  card.innerHTML = `
    <div class="card-top">
      <h3 class="card-title">${escapeHtml(p.name)}</h3>
      <span class="pill pill-${escapeHtml(p.status)}">${escapeHtml(STATUS_LABEL[p.status] || p.status)}</span>
    </div>
    ${dueHtml}
    ${calendarDeletedHtml}
    ${orphanHtml}
    <div class="card-next" title="起点步骤：没有任何其他步骤指向它">${nextHtml}</div>
    ${blockerHtml}
    <div class="card-footer">
      <span class="card-cat">${WB_ICON(catObj?.icon || WB_CAT_ICON[p.category] || "layers", "icon-sm")}${escapeHtml(catLabel)}</span>
      <div class="card-footer-actions">
        ${ls && !ls.local ? `<button class="card-hover-btn" data-unlink type="button">${WB_ICON("link", "icon-sm")}取消上版</button>` : ""}
        <button class="card-hover-btn danger" data-del type="button">${WB_ICON("trash", "icon-sm")}删除</button>
        ${doneOrRestoreBtn}
      </div>
    </div>
  `;

  if (p.remote_missing) {
    card.querySelector("[data-archive-orphan]").addEventListener("click", (ev) => {
      ev.stopPropagation();
      changeCardStatusOptimistic(p.id, "done", `已完成「${p.name}」`, ev.currentTarget);
    });
  }
  card.querySelector("[data-del]").addEventListener("click", async (ev) => {
    ev.stopPropagation();
    await deleteProjectCard(p.id, p.name);
  });
  const unlinkBtn = card.querySelector("[data-unlink]");
  if (unlinkBtn) {
    unlinkBtn.addEventListener("click", async (ev) => {
      ev.stopPropagation();
      await unlinkProjectCard(p.id, p.name);
    });
  }
  const doneBtn = card.querySelector("[data-done]");
  if (doneBtn) {
    doneBtn.addEventListener("click", (ev) => {
      ev.stopPropagation();
      changeCardStatusOptimistic(p.id, "done", `已完成「${p.name}」`, doneBtn);
    });
  }
  const restoreBtn = card.querySelector("[data-restore]");
  if (restoreBtn) {
    restoreBtn.addEventListener("click", (ev) => {
      ev.stopPropagation();
      changeCardStatusOptimistic(p.id, "in_progress", `已恢复「${p.name}」为进行中`, restoreBtn);
    });
  }
  const dispBtn = card.querySelector("[data-disp]");
  if (dispBtn) {
    dispBtn.addEventListener("click", (ev) => {
      ev.stopPropagation();
      openProjectDrawer(p.id, "dispatch");
    });
  }
  card.addEventListener("click", () => openProjectDrawer(p.id, "progress"));
  return card;
}

function renderProjects() {
  renderCategoryTabs();
  const grid = $("projects-grid");
  const all = STATE.overview?.projects || [];
  let filtered = all.filter((p) => p.status !== "proposed" && p.status !== "deprecated");

  if (STATE.activeCat === "archived") {
    filtered = filtered.filter((p) => p.status === "archived" || p.status === "done");
  } else {
    filtered = filtered.filter((p) => p.status !== "archived" && p.status !== "done");
    if (STATE.activeCat !== "all") {
      filtered = filtered.filter((p) => p.category === STATE.activeCat);
    }
  }

  const q = STATE.searchQuery.trim().toLowerCase();
  if (q) {
    filtered = filtered.filter((p) =>
      `${p.name} ${p.background || ""} ${p.goal || ""} ${(p.next_actions || []).join(" ")} ${(p.action_graph?.nodes || []).map(n => `${n.text || ""} ${n.blocker || ""}`).join(" ")}`.toLowerCase().includes(q)
    );
  }

  grid.innerHTML = "";

  if (!filtered.length) {
    const emptyEl = document.createElement("p");
    emptyEl.className = "empty-state";
    emptyEl.textContent = "当前分类下暂无卡片，可使用左栏「新建日程」创建或从日程区拖入。";
    grid.appendChild(emptyEl);
    return;
  }

  const timed = filtered.filter((p) => p.linked_source?.due_at);
  const untimed = filtered.filter((p) => !p.linked_source?.due_at);

  timed.sort((a, b) => (a.linked_source.due_at || "").localeCompare(b.linked_source.due_at || ""));
  untimed.sort((a, b) => (STATUS_RANK[a.status] ?? 9) - (STATUS_RANK[b.status] ?? 9));

  if (timed.length) {
    const sub = document.createElement("div");
    sub.className = "cards-subgrid";
    for (const p of timed) sub.appendChild(createCardElement(p));
    grid.appendChild(sub);
  }

  if (untimed.length) {
    if (timed.length) {
      const div = document.createElement("div");
      div.className = "zone-divider";
      div.textContent = "持续推进 · 无固定时间";
      grid.appendChild(div);
    }
    const sub = document.createElement("div");
    sub.className = "cards-subgrid";
    for (const p of untimed) sub.appendChild(createCardElement(p));
    grid.appendChild(sub);
  }
}

async function saveGooglePreference(payload) {
  const paths = ["/api/settings/google-preferences", "/api/setup/google-preferences"];
  let lastError = null;
  for (const path of paths) {
    try {
      return await apiPost(path, payload);
    } catch (err) {
      lastError = err;
      if (err.status !== 403 && err.status !== 404) break;
    }
  }
  throw lastError || new Error("偏好保存失败");
}

function showDeleteSourceConfirm(name, { fallbackOnly = false, error = "" } = {}) {
  const modal = $("delete-source-modal");
  const skipRow = $("delete-source-skip-row");
  const skip = $("delete-source-skip");
  const confirmBtn = $("btn-delete-source-confirm");
  const localBtn = $("btn-delete-source-local");
  const cancelBtn = $("btn-delete-source-cancel");
  const closeBtn = $("btn-delete-source-close");
  const errBox = $("delete-source-error");
  const message = $("delete-source-message");

  message.textContent = fallbackOnly
    ? "Google 记录删除失败，卡片和本地状态均已保留。可以改为仅删除本地卡片，Google 原日程或待办会继续保留。"
    : `确认删除卡片「${name}」？这张卡片已绑定 Google 日程或待办，删除卡片会同时删除 Google 上的原记录，且无法撤销。`;
  skipRow.classList.toggle("hidden", fallbackOnly);
  confirmBtn.classList.toggle("hidden", fallbackOnly);
  localBtn.classList.toggle("hidden", !fallbackOnly);
  localBtn.textContent = "仅删除本地卡片";
  skip.checked = false;
  errBox.textContent = error || "";
  errBox.classList.toggle("hidden", !error);
  modal.classList.remove("hidden");

  return new Promise((resolve) => {
    const onKey = (ev) => {
      if (ev.key === "Escape") finish(null);
    };
    const onBackdrop = () => finish(null);
    const finish = (value) => {
      modal.classList.add("hidden");
      confirmBtn.removeEventListener("click", onConfirm);
      localBtn.removeEventListener("click", onLocal);
      cancelBtn.removeEventListener("click", onCancel);
      closeBtn.removeEventListener("click", onCancel);
      modal.querySelector("[data-delete-cancel]")?.removeEventListener("click", onBackdrop);
      document.removeEventListener("keydown", onKey);
      resolve(value);
    };
    const onConfirm = async () => {
      if (skip.checked) {
        try {
          await saveGooglePreference({ skip_delete_remote_confirm: true });
          if (STATE.overview) STATE.overview.skip_delete_remote_confirm = true;
        } catch {
          // Preference is best-effort; the deletion still proceeds.
        }
      }
      finish({ deleteSource: true });
    };
    const onLocal = () => finish({ deleteSource: true, forceLocalOnly: true });
    const onCancel = () => finish(null);
    confirmBtn.addEventListener("click", onConfirm);
    localBtn.addEventListener("click", onLocal);
    cancelBtn.addEventListener("click", onCancel);
    closeBtn.addEventListener("click", onCancel);
    modal.querySelector("[data-delete-cancel]")?.addEventListener("click", onBackdrop);
    document.addEventListener("keydown", onKey);
  });
}

async function performProjectDelete(pid, name, source, forceLocalOnly) {
  const prevProjects = cloneJson(STATE.overview?.projects || []);
  if (STATE.selectedProjectId === pid) {
    closeProjectDrawer();
  }
  removeLocalProject(pid);
  markLocalSyncing({ drive: true });
  rerenderBoardAndTimeline();
  try {
    await apiPost("/api/projects/upsert", {
      action: "delete", id: pid,
      ...(source ? {
        delete_google_source: true,
        google_source: [source.kind, source.item_id, source.container_id],
      } : {}),
      ...(forceLocalOnly ? { force_local_only: true } : {}),
    });
    startSyncStatusPolling();
    return true;
  } catch (err) {
    if (STATE.overview) STATE.overview.projects = prevProjects;
    rerenderBoardAndTimeline();
    throw err;
  }
}

async function deleteProjectCard(pid, name) {
  const source = STATE.overview?.projects?.find(project => project.id === pid)?.linked_source;
  const remote = source && !source.local && !source.calendar_event_deleted
    && source.item_id && source.container_id && googleServiceConnected(source.kind);
  const skipPrompt = remote && STATE.overview?.skip_delete_remote_confirm === true;
  if (!remote) {
    if (!confirm(`确认从工作台删除卡片「${name}」？原日程会保留。`)) return;
  } else if (!skipPrompt) {
    const choice = await showDeleteSourceConfirm(name);
    if (!choice) return;
  }
  let deleted = false;
  try {
    await performProjectDelete(pid, name, remote ? source : null, false);
    deleted = true;
  } catch (err) {
    if (remote && err.payload?.remote_delete_failed) {
      const fallback = await showDeleteSourceConfirm(name, { fallbackOnly: true, error: err.message });
      if (fallback?.forceLocalOnly) {
        try {
          await performProjectDelete(pid, name, null, true);
          deleted = true;
          showToast("已仅删除本地卡片，Google 记录保留", "warn");
        } catch (err2) {
          showToast(`删除失败：${err2.message}`, "error");
          return;
        }
      } else {
        showToast("已保留卡片和 Google 记录", "warn");
        return;
      }
    } else {
      showToast(`删除失败：${err.message}`, "error");
      return;
    }
  }
  if (deleted) {
    if (remote) await loadOverview(false, { localOnly: true }).catch(() => {});
    showToast(`已删除卡片：${name}`, "success");
  }
}

async function unlinkProjectCard(pid, name) {
  if (!confirm(`取消上版「${name}」？卡片会从工作台移除，Google 原日程或待办保留。`)) return;
  const prevProjects = cloneJson(STATE.overview?.projects || []);
  if (STATE.selectedProjectId === pid) {
    closeProjectDrawer();
  }
  removeLocalProject(pid);
  markLocalSyncing({ drive: true });
  rerenderBoardAndTimeline();
  try {
    await apiPost("/api/projects/upsert", { action: "unlink_source", id: pid });
    startSyncStatusPolling();
    showToast(`已取消上版：${name}`, "success");
  } catch (err) {
    if (STATE.overview) STATE.overview.projects = prevProjects;
    rerenderBoardAndTimeline();
    showToast(`取消上版失败：${err.message}`, "error");
  }
}

function autoResizeTextarea(el) {
  if (!el) return;
  el.style.height = "auto";
  const minH = Number(el.dataset.minHeight || (el.id === "dispatch-prompt-text" ? 160 : 54));
  if (el.scrollHeight > 0) {
    el.style.height = `${Math.max(el.scrollHeight + 4, minH)}px`;
  }
}

function resizeDrawerTextareas() {
  ["edit-background", "edit-goal", "dispatch-objective", "dispatch-prompt-text"].forEach((id) => {
    autoResizeTextarea($(id));
  });
}

function switchDrawerTab(tabName) {
  document.querySelectorAll(".dtab").forEach((b) => {
    b.classList.toggle("active", b.dataset.dtab === tabName);
  });
  $("dtab-progress").classList.toggle("hidden", tabName !== "progress");
  $("dtab-dispatch").classList.toggle("hidden", tabName !== "dispatch");
  resizeDrawerTextareas();
  requestAnimationFrame(resizeDrawerTextareas);
  if (tabName === "progress") requestAnimationFrame(() => ACTION_CANVAS?.renderEdges());
  if (tabName === "dispatch") syncDispatchScopeFromCanvas();
}

// 只有对应 Google 服务实际连接、具备读写能力时，才把卡片上的关联元数据
// 当作“已连接远端”。分服务判断，避免只连 Tasks 时 Calendar 卡片也冒充已连接。
function googleServiceConnected(kind) {
  const caps = STATE.overview?.google_capabilities;
  if (caps && typeof caps === "object") {
    return kind === "event" ? Boolean(caps.calendar) : Boolean(caps.tasks);
  }
  return Boolean(STATE.overview?.google_connected);
}

function renderDrawerBoundChip(p) {
  const chip = $("drawer-bound-chip");
  if (!p.linked_source) {
    chip.classList.add("hidden");
    chip.innerHTML = "";
    return;
  }
  const ls = p.linked_source;
  const remoteConnected = !ls.local && googleServiceConnected(ls.kind);
  const kindName = remoteConnected ? (ls.kind === "event" ? "Google 日历" : "Google Tasks") : "";
  const badge = formatDueBadge(ls.due_at);
  const icon = ls.kind === "event"
    ? WB_ICON("calendar", "icon-sm")
    : WB_ICON("check", "icon-sm");
  chip.innerHTML = [
    `<span class="bound-chip-icon">${icon}</span>`,
    kindName ? `<span class="bound-kind">${escapeHtml(kindName)}</span>` : "",
    `<span class="bound-name" title="${escapeHtml(ls.source_name || "")}">${escapeHtml(ls.source_name || "未命名条目")}</span>`,
    badge ? `<span class="bound-due ${badge.cls}">${escapeHtml(badge.label)}</span>` : "",
    ls.location ? `<span class="bound-loc" title="${escapeHtml(ls.location)}">${escapeHtml(ls.location)}</span>` : "",
    remoteConnected ? `<span class="bound-sync">${WB_ICON("refresh", "icon-sm")}双向同步</span>` : "",
  ].filter(Boolean).join("");
  chip.classList.remove("hidden");
}

function openProjectDrawer(pid, defaultTab = "progress") {
  if (STATE.selectedProjectId && STATE.selectedProjectId !== pid) {
    saveCurrentDispatchDraft(STATE.selectedProjectId);
  }
  STATE.selectedProjectId = pid;
  renderTimeline();
  renderProjects();

  const p = (STATE.overview?.projects || []).find((x) => x.id === pid);
  if (!p) return;
  initActionCanvas().setGraph(p.action_graph || {version:1,nodes:[],edges:[]}, { selectedIds: (STATE.dispatchDrafts[pid]?.selectedNodeIds || []).filter(id => (p.action_graph?.nodes || []).some(n => n.id === id)) });
  STATE.dispatchSelectedNodeIds = (STATE.dispatchDrafts[pid]?.selectedNodeIds || []).filter(id => (p.action_graph?.nodes || []).some(n => n.id === id));

  $("drawer-pid").textContent = p.id;
  $("drawer-title").textContent = p.name;
  $("drawer-title").classList.remove("hidden");
  $("drawer-title-input").classList.add("hidden");
  $("drawer-title-input").value = p.name || "";

  renderDrawerBoundChip(p);

  const statusForSelect = p.status === "archived" ? "done" : (p.status === "active" ? "in_progress" : p.status);
  $("edit-status").value = statusForSelect || "in_progress";
  $("edit-category").value = p.category || (STATE.overview?.categories?.[0]?.id || "workbench");
  const isDoneOrArchived = p.status === "done" || p.status === "archived";
  $("btn-toggle-done-project").textContent = isDoneOrArchived ? "恢复进行中" : "✓ 标记完成";

  const lsKind = p.linked_source?.kind || "";
  if (lsKind === "event") {
    $("edit-time-event-row").classList.remove("hidden");
    $("edit-event-loc-wrap").classList.remove("hidden");
    $("edit-time-task-row").classList.add("hidden");
    const rawS = String(p.linked_source?.due_at || "").trim();
    const rawE = String(p.linked_source?.end_at || "").trim();
    $("edit-start-time").value = isoToLocalDatetimeInput(rawS);
    $("edit-end-time").value = isoToLocalDatetimeInput(rawE);
    $("edit-event-location").value = p.linked_source?.location || "";
  } else {
    $("edit-time-event-row").classList.add("hidden");
    $("edit-event-loc-wrap").classList.add("hidden");
    $("edit-time-task-row").classList.remove("hidden");
    $("edit-task-due-wrap").classList.toggle("hidden", lsKind !== "task");
    // 必须归一为布尔值：classList.toggle 的 force 参数只有传真正的布尔才对状态取反，
    // 传 undefined 会退化成“每次翻转”，导致同一张卡的日期字段隔次出现。
    const isLocalTask = lsKind === "task" && Boolean(p.linked_source && p.linked_source.local);
    $("edit-task-due-wrap").querySelector("span").textContent = isLocalTask ? "截止日期" : "排期日";
    $("edit-deadline-wrap").classList.toggle("hidden", isLocalTask);
    $("edit-task-due").value = lsKind === "task" ? String(p.linked_source?.due_at || "").slice(0, 10) : "";
    $("edit-deadline-date").value = String(p.deadline_at || p.linked_source?.deadline_at || "").slice(0, 10);
  }
  $("edit-background").value = p.background || "";
  $("edit-goal").value = p.goal || "";
  $("edit-workspace-dir").value = p.workspace_dir || p.local_file_path || "";
  $("quick-progress-input").value = "";

  const completed = p.completed || [];
  $("completed-count").textContent = completed.length;
  $("detail-completed").innerHTML = completed.map((c) => `<li>${escapeHtml(c)}</li>`).join("") || "<li>暂无记录</li>";

  const selectedSet = new Set(p.attachments || []);
  const allAtts = STATE.overview?.attachments || [];
  $("att-search").value = "";
  const isAttSelected = (a) => Boolean(
    (a.local_path && selectedSet.has(a.local_path)) ||
    (a.att_id && selectedSet.has(a.att_id)) ||
    (a.filename && selectedSet.has(a.filename))
  );
  const selectedCount = allAtts.filter(isAttSelected).length;
  $("att-count").textContent = `已选 ${selectedCount} 份，共 ${allAtts.length} 份`;
  const attWrap = $("detail-attachments");
  if (!allAtts.length) {
    attWrap.innerHTML = `<p class="meta-text">暂无近期 &lt;2MB 微信附件或本机原路径文件。</p>`;
  } else {
    attWrap.innerHTML = "";
    for (const a of allAtts) {
      const box = document.createElement("div");
      box.className = "att-pick-row";
      const refVal = a.local_path || a.att_id || a.filename;
      box.dataset.searchText = `${a.filename} ${a.chat} ${a.sender || ""} ${a.local_path || ""} ${a.preview || ""}`.toLowerCase();
      const pathHint = a.local_path ? `<div class="meta-text" style="font-size:11px;margin-top:2px;word-break:break-all;">本机：${escapeHtml(a.local_path)}</div>` : "";
      box.innerHTML = `
        <div class="att-pick-header">
          <input type="checkbox" data-att-ref="${escapeHtml(refVal)}" ${isAttSelected(a) ? "checked" : ""} />
          <div style="min-width:0;flex:1;">
            <strong>${escapeHtml(a.filename)}</strong>
            <span class="meta-text"> (${escapeHtml(a.chat)} · ${escapeHtml(a.time)})</span>
            ${pathHint}
          </div>
        </div>
      `;
      box.querySelector("input[type='checkbox']").addEventListener("change", async () => {
        const checkedList = Array.from(attWrap.querySelectorAll("input[type='checkbox']:checked"))
          .map((el) => el.dataset.attRef)
          .filter(Boolean);
        $("att-count").textContent = `已选 ${checkedList.length} 份，共 ${allAtts.length} 份`;
        p.attachments = checkedList;
        saveLocalOverviewCache(STATE.overview);
        try {
          const res = await apiPost("/api/projects/upsert", {
            action: "update",
            id: pid,
            attachments: checkedList,
          });
          if (res.project) upsertLocalProject(res.project);
          markLocalSyncing({ drive: true, source: Boolean(p.linked_source && !p.linked_source.local) });
          renderSyncBadge();
          startSyncStatusPolling();
          showToast(`已保存 ${checkedList.length} 份参考原件`, "success");
        } catch (err) {
          showToast(`附件保存失败：${err.message}`, "error");
        }
      });
      attWrap.appendChild(box);
    }
  }

  const draft = STATE.dispatchDrafts[pid] || {};
  STATE.selectedAgents = Array.isArray(draft.agents) ? [...draft.agents] : [];
  const channel = $("dispatch-channel");
  channel.value = Array.from(channel.options).some(option => option.value === draft.channel)
    ? draft.channel : "direct_chat";
  $("dispatch-objective").value = draft.objective || "";
  if ($("dispatch-plan-mode")) $("dispatch-plan-mode").checked = Boolean(draft.planMode);
  $("dispatch-prompt-text").value = draft.promptText || "";
  $("gen-prompt-meta").textContent = draft.meta || "";

  STATE.dispatchLead = draft.lead || "";
  STATE.dispatchAgentSettings = (draft.orcaAgentSettings && typeof draft.orcaAgentSettings === "object")
    ? JSON.parse(JSON.stringify(draft.orcaAgentSettings))
    : {};
  renderDispatchTab();
  renderOrcaModelRows();
  renderDispatchScope();
  switchDrawerTab(defaultTab);
  $("project-drawer").classList.remove("hidden");
  requestAnimationFrame(resizeDrawerTextareas);
  loadProjectDispatchHistory(pid);
}

["edit-background", "edit-goal", "dispatch-objective", "dispatch-prompt-text"].forEach((id) => {
  const el = $(id);
  if (el) {
    el.addEventListener("input", () => {
      autoResizeTextarea(el);
      if (id === "dispatch-objective" || id === "dispatch-prompt-text") {
        saveCurrentDispatchDraft();
      }
      if (id === "dispatch-prompt-text") renderSendOrcaButton();
    });
  }
});

["dispatch-channel", "dispatch-lead", "dispatch-plan-mode"].forEach((id) => {
  const el = $(id);
  if (el) {
    el.addEventListener("change", () => {
      if (id === "dispatch-channel") {
        if (el.value === "orca") {
          const orcaAgents = orcaAvailableAgents();
          const kept = STATE.selectedAgents.filter((a) => orcaAgents.includes(a));
          const dropped = STATE.selectedAgents.filter((a) => !orcaAgents.includes(a));
          if (dropped.length || !kept.length) {
            const pick = dispatchAssistants().find((agent) => orcaAgents.includes(agent));
            STATE.selectedAgents = kept.length ? kept : (pick ? [pick] : []);
          }
          if (dropped.length) {
            const names = dropped.map((a) => `${a}（${compatStateLabel(agentCompat(a)?.state || "unknown")}）`);
            showToast(`已移出不能由 Orca 直发的：${names.join("、")}；它们仍可用本机聊天框派单`, "warn");
          }
          renderDispatchTab();
        } else {
          updateDispatchChannelUI();
        }
      }
      if (id === "dispatch-lead") {
        STATE.dispatchLead = el.value || "";
        updateDispatchChannelUI();
      }
      saveCurrentDispatchDraft();
    });
  }
});


$("dispatch-agent-compat")?.addEventListener("click", async (ev) => {
  const button = ev.target.closest("[data-orca-compat-refresh]");
  if (!button) return;
  await withButtonBusy(button, "检测中…", async () => {
    await loadOrcaCompat(true);
    showToast("已重新检测 Orca Agent 兼容性", "success");
  });
});

$("orca-model-rows")?.addEventListener("change", (ev) => {
  const row = ev.target.closest(".orca-agent-row");
  const role = ev.target.dataset.role;
  if (!row || !role) return;
  if (role === "model") {
    const agent = row.dataset.agent;
    updateAgentSetting(agent, { model: ev.target.value });
    renderOrcaModelRows();
    [...$("orca-model-rows").children].find((item) => item.dataset.agent === agent)
      ?.querySelector('[data-role="model"]')?.focus();
  } else if (role === "effort") {
    updateAgentSetting(row.dataset.agent, { effort: ev.target.value });
  }
  saveCurrentDispatchDraft();
});

$("orca-model-rows")?.addEventListener("input", (ev) => {
  const row = ev.target.closest(".orca-agent-row");
  if (!row || ev.target.dataset.role !== "custom") return;
  updateAgentSetting(row.dataset.agent, { custom: ev.target.value });
  saveCurrentDispatchDraft();
});

$("btn-refresh-orca-models")?.addEventListener("click", async () => {
  const btn = $("btn-refresh-orca-models");
  await withButtonBusy(btn, "刷新中…", () => loadOrcaModels(true));
});

function dispatchAssistants() {
  return STATE.overview?.assistant_agents || [];
}

// --- Orca 直发兼容性：只用运行时结论（overview.orca_agent_compat），不猜 -----------------
function orcaCompatDoc() {
  return STATE.orcaCompat || STATE.overview?.orca_agent_compat || null;
}

function agentCompat(name) {
  return (orcaCompatDoc()?.agents || {})[name] || null;
}

function orcaAvailableAgents() {
  const compat = orcaCompatDoc();
  if (compat && Array.isArray(compat.available)) return compat.available;
  return STATE.overview?.orca_agents || ["Codex"];
}

function compatStateLabel(state) {
  return ({available: "可直发", not_installed: "本机未安装", unavailable: "不可直发",
    unknown: "无法确认", unsupported: "未接入"})[state] || "未知";
}

function compatShortReason(entry) {
  if (!entry) return "";
  return entry.reason || compatStateLabel(entry.state);
}

// 探测未成功（probe_state 非 ok）时给出可执行的下一步提示；判定仍只看既有兼容结论。
function orcaProbeHint() {
  const state = orcaCompatDoc()?.orca?.probe_state;
  return state === "ok" ? "" : "打开 Orca 桌面端后点「重新检测」。";
}

async function loadOrcaCompat(force = false) {
  try {
    STATE.orcaCompat = await apiGet("/api/orca/compat" + (force ? "?refresh=1" : ""));
  } catch {
    STATE.orcaCompat = null;
  }
  renderDispatchTab();
  renderOrcaModelRows();
  return STATE.orcaCompat;
}

function renderDispatchTab() {
  const agents = dispatchAssistants();
  const orcaMode = $("dispatch-channel")?.value === "orca";
  const availableAgents = orcaMode ? orcaAvailableAgents() : agents;
  STATE.selectedAgents = STATE.selectedAgents.filter((agent) => agents.includes(agent));
  if (!STATE.selectedAgents.length && agents.length) {
    // Orca 通道下不要默认勾一个不能直发的 Agent：可用时才自动选中。
    const fallback = agents.find((agent) => availableAgents.includes(agent));
    STATE.selectedAgents = fallback ? [fallback] : [];
  }
  const wrap = $("dispatch-agents");
  wrap.innerHTML = "";
  if (!agents.length) {
    wrap.innerHTML = '<p class="meta-text">请在设置的助手与分工中选择常用助手</p>';
  }
  for (const a of agents) {
    const chip = document.createElement("button");
    chip.type = "button";
    const active = STATE.selectedAgents.includes(a);
    const blockedEntry = orcaMode ? agentCompat(a) : null;
    const blocked = Boolean(blockedEntry && blockedEntry.state !== "available");
    chip.className = `agent-chip ${active ? "selected" : ""} ${blocked ? "agent-chip-blocked" : ""}`;
    chip.setAttribute("aria-pressed", String(active));
    if (blocked) {
      chip.setAttribute("aria-disabled", "true");
      chip.title = compatShortReason(blockedEntry);
    }
    chip.textContent = `${active ? "✓ " : ""}${a}${blocked ? " · " + compatStateLabel(blockedEntry.state) : ""}`;
    chip.addEventListener("click", () => {
      if (blocked) {
        showToast(compatShortReason(blockedEntry), "warn");
        return;
      }
      if (active) {
        STATE.selectedAgents = STATE.selectedAgents.filter((x) => x !== a);
      } else {
        STATE.selectedAgents = [...STATE.selectedAgents, a];
      }
      if (!STATE.selectedAgents.includes(STATE.dispatchLead)) {
        STATE.dispatchLead = STATE.selectedAgents[0] || "";
      }
      renderDispatchTab();
      saveCurrentDispatchDraft();
    });
    wrap.appendChild(chip);
  }

  const leadWrap = $("lead-agent-wrap");
  const leadSel = $("dispatch-lead");
  if (STATE.selectedAgents.length > 1) {
    leadWrap.classList.remove("hidden");
    const prev = STATE.dispatchLead || leadSel.value || "";
    leadSel.innerHTML = STATE.selectedAgents.map((a) => `<option value="${escapeHtml(a)}">${escapeHtml(a)} · 主导</option>`).join("");
    const chosen = STATE.selectedAgents.includes(prev) ? prev : STATE.selectedAgents[0];
    leadSel.value = chosen;
    STATE.dispatchLead = chosen;
  } else {
    leadWrap.classList.add("hidden");
    STATE.dispatchLead = STATE.selectedAgents[0] || "";
  }


  const onlineWrap = $("dispatch-online");
  if (onlineWrap) {
    const canOptimize = Boolean(STATE.overview?.model_configured);
    onlineWrap.classList.toggle("hidden", !canOptimize);
    if (!canOptimize && $("dispatch-online-opt")) $("dispatch-online-opt").checked = false;
  }
  updateDispatchChannelUI();
}

function resolveOrcaTarget() {
  // Orca 直发目标以「主导 Agent」为准，绝不静默改拉其他已勾选 Agent。
  // 可用与否只看运行时兼容结论：unknown/unsupported 都不能冒充可用。
  const orcaAgents = orcaAvailableAgents();
  const lead = (STATE.selectedAgents.length > 1
    ? (STATE.dispatchLead || "")
    : (STATE.selectedAgents[0] || "")).trim();
  const supported = STATE.selectedAgents.filter((a) => orcaAgents.includes(a));
  if (lead && orcaAgents.includes(lead)) {
    return { target: lead, lead, orcaAgents, supported, reason: "" };
  }
  if (lead) {
    const entry = agentCompat(lead);
    const reason = entry && entry.state !== "available"
      ? `${compatShortReason(entry)} 可改用「本机 Agent 聊天框」。`
      : `主导 Agent「${lead}」暂不可由 Orca 直发。当前可直发：${orcaAgents.join("、") || "暂无"}；可改用「本机 Agent 聊天框」。${orcaProbeHint()}`;
    return { target: "", lead, orcaAgents, supported, reason };
  }
  if (supported.length) {
    return { target: supported[0], lead, orcaAgents, supported, reason: "" };
  }
  return {
    target: "",
    lead,
    orcaAgents,
    supported,
    reason: orcaAgents.length
      ? `请先勾选 Orca 可直发的助手：${orcaAgents.join("、")}`
      : `当前没有可由 Orca 直发的 Agent；可改用「本机 Agent 聊天框」。${orcaProbeHint()}`,
  };
}

function localCliAvailableAgents() {
  return STATE.overview?.dispatch_adapters?.local_cli?.available || [];
}

function resolveLocalCliTarget() {
  const available = localCliAvailableAgents();
  const lead = STATE.selectedAgents.length > 1 ? STATE.dispatchLead : STATE.selectedAgents[0];
  if (STATE.selectedAgents.includes(lead) && available.includes(lead)) {
    return { target: lead, reason: "" };
  }
  return {
    target: "",
    reason: available.length
      ? `请选择可用的本机 CLI 主导助手（${available.join("、")}）`
      : "未检测到可用的本机 CLI，可使用「复制任务包」",
  };
}

function orcaAgentKey(agentName) {
  const map = STATE.overview?.orca_agent_id_map || {};
  return map[agentName] || String(agentName || "").toLowerCase();
}

function orcaAgentSettings() {
  if (!STATE.dispatchAgentSettings || typeof STATE.dispatchAgentSettings !== "object") {
    STATE.dispatchAgentSettings = {};
  }
  return STATE.dispatchAgentSettings;
}

function agentSetting(key) {
  const store = orcaAgentSettings();
  if (!store[key] || typeof store[key] !== "object") {
    store[key] = { model: "", effort: "", custom: "" };
  }
  return store[key];
}

function selectedOrcaModelFor(agentName) {
  const s = agentSetting(orcaAgentKey(agentName));
  if (s.model === "__custom__") return (s.custom || "").trim();
  return s.model || "";
}

function orcaEffortModeFor(agentName) {
  const cat = STATE.orcaModels || STATE.overview?.orca_models || {};
  const agentCat = (cat.agents || {})[orcaAgentKey(agentName)] || {};
  return agentCat.effort_mode || "separate";
}

function selectedOrcaEffortFor(agentName) {
  // 强度已含在模型名里的 Agent（如 Antigravity）不单独传 --effort
  if (orcaEffortModeFor(agentName) !== "separate") return "";
  if (!selectedOrcaModelFor(agentName)) return "";
  return agentSetting(orcaAgentKey(agentName)).effort || "";
}

// 兼容旧调用：不指定 Agent 时取主导 Agent 的设置（实际直发的就是它）
function selectedOrcaModel() {
  return selectedOrcaModelFor(resolveOrcaTarget().target);
}

function selectedOrcaEffort() {
  return selectedOrcaEffortFor(resolveOrcaTarget().target);
}

function updateAgentSetting(agentName, patch) {
  Object.assign(agentSetting(orcaAgentKey(agentName)), patch || {});
}

async function loadOrcaModels(force = false) {
  const meta = $("orca-model-meta");
  STATE.orcaModelsAt = Date.now();
  try {
    if (meta) meta.textContent = force ? "正在重新拉取模型目录…" : "模型目录加载中…";
    const res = await apiGet(`/api/orca/models${force ? "?refresh=1" : ""}`);
    STATE.orcaModels = res;
    STATE.orcaModelsAt = Date.now();
    const total = Object.values(res.agents || {}).reduce((n, a) => n + ((a.models || []).length), 0);
    const warn = (res.warnings || [])[0];
    if (meta) meta.textContent = warn ? `已加载 ${total} 个模型 · ${warn}` : `目录已加载：${total} 个模型`;
  } catch (err) {
    if (meta) meta.textContent = `模型目录加载失败：${err.message}`;
  }
  renderOrcaModelRows();
}

function renderOrcaModelRows() {
  const ch = $("dispatch-channel")?.value;
  const show = ch === "orca";
  $("orca-model-wrap")?.classList.toggle("hidden", !show);
  $("orca-model-actions")?.classList.toggle("hidden", !show);
  const rowsEl = $("orca-model-rows");
  if (!rowsEl) return;
  if (!show) {
    rowsEl.innerHTML = "";
    return;
  }
  const cat = STATE.orcaModels || STATE.overview?.orca_models || {};
  const globalEfforts = cat.efforts || [];
  const orcaAgents = orcaAvailableAgents();
  const targets = STATE.selectedAgents.filter((a) => orcaAgents.includes(a) && dispatchAssistants().includes(a));
  const lead = resolveOrcaTarget().target;
  rowsEl.innerHTML = targets.map((agent) => {
    const key = orcaAgentKey(agent);
    const agentCat = (cat.agents || {})[key] || { models: [] };
    const models = agentCat.models || [];
    const s = agentSetting(key);
    const isCustom = s.model === "__custom__";
    const chosen = models.find((m) => m.id === s.model);
    const effortMode = agentCat.effort_mode || "separate";
    const effList = (chosen && chosen.efforts && chosen.efforts.length) ? chosen.efforts : globalEfforts;
    const modelOpts = [`<option value="">默认模型</option>`]
      .concat(models.map((m) => `<option value="${escapeHtml(m.id)}"${s.model === m.id ? " selected" : ""}>${escapeHtml(m.label || m.id)}</option>`))
      .concat([`<option value="__custom__"${isCustom ? " selected" : ""}>自定义模型 ID…</option>`])
      .join("");
    const effOpts = [`<option value="">默认强度</option>`]
      .concat(effList.map((e) => `<option value="${escapeHtml(e)}"${s.effort === e ? " selected" : ""}>${escapeHtml(e)}</option>`))
      .join("");
    const badge = agent === lead ? `<span class="orca-model-lead">将直发</span>` : "";
    const effortCell = effortMode === "separate"
      ? `<select data-role="effort" aria-label="思考强度" title="思考强度"${s.model ? "" : " disabled"}>${effOpts}</select>`
      : `<span class="orca-effort-note" title="思考强度随模型切换">强度随模型</span>`;
    return `<div class="orca-agent-row${isCustom ? " has-custom" : ""}" data-agent="${escapeHtml(agent)}">`
      + `<span class="orca-agent-name">${escapeHtml(agent)}${badge}</span>`
      + `<select data-role="model" aria-label="模型" title="模型">${modelOpts}</select>`
      + effortCell
      + `<input data-role="custom" class="${isCustom ? "" : "hidden"}" type="text" value="${escapeHtml(s.custom || "")}" aria-label="自定义模型 ID" placeholder="模型 ID" />`
      + `</div>`;
  }).join("");
}

function renderOrcaCompatNote() {
  const note = $("dispatch-agent-compat");
  if (!note) return;
  const ch = $("dispatch-channel").value;
  if (ch !== "orca") {
    note.textContent = "";
    note.classList.add("hidden");
    return;
  }
  const doc = orcaCompatDoc();
  const available = orcaAvailableAgents();
  const probeMessage = doc?.orca?.probe_message || "";
  const blocked = STATE.selectedAgents.map((a) => [a, agentCompat(a)])
    .filter(([, entry]) => entry && entry.state !== "available");
  const parts = [];
  if (!available.length) {
    parts.push(`当前没有可由 Orca 直发的 Agent${probeMessage ? `（${probeMessage}）` : ""}。可改用「本机 Agent 聊天框」；先启动 Orca 桌面端后点「重新检测」。`);
  } else {
    parts.push(`Orca 可直接唤起：${available.join("、")}。其它 Agent 请改用「本机 Agent 聊天框」。`);
  }
  for (const [name, entry] of blocked) {
    parts.push(`${name}：${compatShortReason(entry)}`);
  }
  note.innerHTML = `<span>${escapeHtml(parts.join(" "))}</span>
    <button type="button" class="btn btn-subtle btn-sm" data-orca-compat-refresh>重新检测</button>`;
  note.classList.remove("hidden");
  note.classList.toggle("is-warn", !available.length || blocked.length > 0);
}

function sendOrcaDisabledReason() {
  const channel = $("dispatch-channel").value;
  if (channel !== "orca" && channel !== "local_cli") {
    return "请选择本机 CLI 或 Orca 直发，也可使用「复制任务包」";
  }
  const resolved = channel === "local_cli" ? resolveLocalCliTarget() : resolveOrcaTarget();
  if (!resolved.target) {
    return resolved.reason || "请先勾选 Orca 支持的执行 Agent";
  }
  if (!$("dispatch-prompt-text").value.trim()) {
    return "请先生成或填写派单提示词";
  }
  return "";
}

function renderSendOrcaButton() {
  const btn = $("btn-send-orca");
  if (!btn || btn.dataset.busy === "1") return;
  const channel = $("dispatch-channel").value;
  const labels = { local_cli: "发送到本机 CLI", orca: "发送到 Orca", direct_chat: "直发需选 CLI/Orca" };
  btn.textContent = labels[channel] || labels.direct_chat;
  const reason = sendOrcaDisabledReason();
  btn.disabled = Boolean(reason);
  btn.title = reason || "";
}

function updateDispatchChannelUI() {
  const ch = $("dispatch-channel").value;
  renderOrcaModelRows();
  if (ch === "orca" && !STATE.orcaModelsAt) loadOrcaModels(false);
  renderSendOrcaButton();
  renderOrcaCompatNote();
  $("btn-copy-prompt").textContent = "复制任务包";
  document.dispatchEvent(new Event("workbench:dispatch-channel"));
}

function safeMarkdownHref(raw) {
  const text = String(raw || "")
    .replace(/&amp;/g, "&").replace(/&lt;/g, "<").replace(/&gt;/g, ">")
    .replace(/&quot;/g, '"').replace(/&#39;/g, "'").trim();
  if (!/^https?:\/\//i.test(text)) return "";
  try {
    const url = new URL(text);
    return url.protocol === "http:" || url.protocol === "https:" ? url.href : "";
  } catch {
    return "";
  }
}

function renderMarkdownInline(text) {
  const stash = [];
  const keep = (html) => { stash.push(html); return "\u0000" + (stash.length - 1) + "\u0000"; };
  let out = text;
  out = out.replace(/`([^`\n]+)`/g, (match, code) => keep(`<code>${code}</code>`));
  out = out.replace(/\[([^\]\n]+)\]\(([^)\n]+)\)/g, (match, label, url) => {
    const href = safeMarkdownHref(url);
    return href ? keep(`<a href="${escapeHtml(href)}" target="_blank" rel="noopener noreferrer">${label}</a>`) : label;
  });
  out = out.replace(/(^|[\s(])(https?:\/\/[^\s<>()]+)/g, (match, lead, url) => {
    const href = safeMarkdownHref(url);
    return href ? lead + keep(`<a href="${escapeHtml(href)}" target="_blank" rel="noopener noreferrer">${url}</a>`) : match;
  });
  out = out.replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>").replace(/__([^_]+)__/g, "<strong>$1</strong>");
  out = out.replace(/(^|[^*])\*([^*\n]+)\*(?!\*)/g, "$1<em>$2</em>");
  return out.replace(/\u0000(\d+)\u0000/g, (match, index) => stash[Number(index)] || "");
}

function renderMarkdownList(tree) {
  const tag = tree.type === "ol" ? "ol" : "ul";
  const items = tree.items.map((item) => {
    const children = (item.children || []).map(renderMarkdownList).join("");
    return `<li>${renderMarkdownInline(item.text)}${children}</li>`;
  }).join("");
  return `<${tag}>${items}</${tag}>`;
}

function renderSimpleMarkdown(mdText) {
  const lines = escapeHtml(mdText || "").split(/\r?\n/);
  const blocks = [];
  let listStack = [];
  let para = [];
  let fence = null;
  let fenceLines = [];

  const flushPara = () => {
    if (para.length) {
      blocks.push({html: `<p>${para.map(renderMarkdownInline).join("<br />")}</p>`});
      para = [];
    }
  };

  const matchList = (line) => {
    const m = /^(\s*)([-*+]|\d+[.)])\s+(.*)$/.exec(line);
    if (!m) return null;
    return {indent: m[1].replace(/\t/g, "    ").length, ordered: /^\d/.test(m[2]), text: m[3]};
  };
  const addListItem = (info) => {
    const type = info.ordered ? "ol" : "ul";
    while (listStack.length && info.indent < listStack[listStack.length - 1].indent) listStack.pop();
    const top = listStack[listStack.length - 1];
    if (top && info.indent === top.indent) {
      if (top.type === type) { top.items.push({text: info.text, children: []}); return; }
      listStack.pop();
    } else if (top && info.indent > top.indent) {
      const parentItem = top.items[top.items.length - 1];
      if (parentItem) {
        const node = {type, indent: info.indent, items: [{text: info.text, children: []}]};
        parentItem.children = parentItem.children || [];
        parentItem.children.push(node);
        listStack.push(node);
        return;
      }
    }
    const node = {type, indent: info.indent, items: [{text: info.text, children: []}]};
    const parent = listStack[listStack.length - 1];
    if (parent) {
      const parentItem = parent.items[parent.items.length - 1];
      parentItem.children = parentItem.children || [];
      parentItem.children.push(node);
    } else {
      blocks.push({tree: node});
    }
    listStack.push(node);
  };

  for (const line of lines) {
    if (fence !== null) {
      if (line.trim().startsWith("```")) {
        blocks.push({html: `<pre><code>${fenceLines.join("\n")}</code></pre>`});
        fence = null;
        fenceLines = [];
      } else {
        fenceLines.push(line);
      }
      continue;
    }
    if (line.trim().startsWith("```")) {
      flushPara();
      listStack = [];
      fence = "open";
      continue;
    }
    const listInfo = matchList(line);
    if (listInfo) { flushPara(); addListItem(listInfo); continue; }
    listStack = [];
    const t = line.trim();
    if (!t) { flushPara(); continue; }
    if (/^(---|\*\*\*|___)$/.test(t)) { flushPara(); blocks.push({html: "<hr />"}); continue; }
    const heading = /^(#{1,6})\s+(.*)$/.exec(t);
    if (heading) {
      flushPara();
      const level = Math.min(3, heading[1].length);
      blocks.push({html: `<h${level}>${renderMarkdownInline(heading[2])}</h${level}>`});
      continue;
    }
    para.push(t);
  }
  flushPara();
  return blocks.map((block) => (block.tree ? renderMarkdownList(block.tree) : block.html)).join("");
}

function briefTitleAndBody(content, filename) {
  const text = String(content || "");
  // 正文若以 H1 开头（如「# 每日简报｜2026-11-30」），把它提为抽屉标题并从正文移除；
  // 只有文件名参与展示名兜底，底层文件名与写入路径保持原样。
  const heading = /^\s*#\s+(.+?)\s*(?:\r?\n|$)/.exec(text);
  if (heading) {
    return { title: heading[1].trim(), body: text.slice(heading[0].length).replace(/^\s*\n+/, "") };
  }
  const date = String(filename || "").replace(/_human\.md$/i, "").replace(/\.md$/i, "");
  return { title: date ? `每日简报｜${date}` : "今日简报", body: text };
}

function briefAutoSourceItem(entry) {
  const ov = STATE.overview || {};
  const itemId = String(entry?.item_id || "");
  if (!itemId) return null;
  const local = Boolean(entry?.local);
  if (entry?.kind === "event") {
    return (ov.calendar_events || []).find((row) => row.id === itemId && Boolean(row.local) === local) || null;
  }
  return (ov.tasks?.items || []).find((row) => row.id === itemId && Boolean(row.local) === local) || null;
}

// 日报里的「本次自动新增」：点条目打开与左栏来源详情同一个抽屉，不另造一套展示。
function renderBriefAuto() {
  const receipt = STATE.overview?.wechat_auto_apply;
  const section = $("brief-auto-section");
  const list = $("brief-auto-list");
  const created = Array.isArray(receipt?.created) ? receipt.created : [];
  list.replaceChildren();
  if (!created.length) {
    section.classList.add("hidden");
    return;
  }
  for (const entry of created) {
    const button = document.createElement("button");
    button.type = "button";
    button.className = "brief-auto-item";
    const name = document.createElement("span");
    name.textContent = entry.name || "未命名待办";
    const meta = document.createElement("span");
    meta.className = "brief-auto-meta";
    meta.textContent = entry.due_at ? `截止 ${entry.due_at}` : "无截止日期";
    button.append(name, meta);
    button.addEventListener("click", () => {
      const item = briefAutoSourceItem(entry);
      if (!item) {
        showToast("这条待办暂不在当前列表，可能还没同步完成。", "warn");
        return;
      }
      openSourceDetailModal(item);
    });
    list.append(button);
  }
  section.classList.remove("hidden");
}

function renderBrief() {
  const brief = STATE.overview?.human_brief;
  const gen = STATE.overview?.brief_generation;
  const metaEl = $("brief-gen-meta");
  if (metaEl) {
    if (gen && gen.mode === "llm") {
      metaEl.textContent = `AI 生成 · ${gen.model_used || "主力模型"}${gen.generated_at ? " · " + gen.generated_at.slice(11, 16) : ""}`;
    } else if (gen && gen.mode === "local_fallback") {
      metaEl.textContent = `本地兜底模板${gen.error ? "（" + gen.error + "）" : ""}`;
    } else {
      metaEl.textContent = "";
    }
  }
  const { title, body } = briefTitleAndBody(brief?.content || "", brief?.filename || "");
  $("brief-title").textContent = title || "今日简报";
  $("brief-content").innerHTML = body
    ? renderSimpleMarkdown(body)
    : `<p class="meta-text">今日尚未生成简报，可点击右上角「重新生成」或在「设置 → 每日简报」中配置定时生成。</p>`;
  renderBriefAuto();
}

function formatShortTime(tsStrOrEpoch) {
  if (!tsStrOrEpoch) return "--:--";
  if (typeof tsStrOrEpoch === "number" && tsStrOrEpoch > 0) {
    const d = new Date(tsStrOrEpoch * 1000);
    return `${pad2(d.getHours())}:${pad2(d.getMinutes())}`;
  }
  const s = String(tsStrOrEpoch);
  return s.length >= 16 ? s.slice(11, 16) : s;
}

function renderSyncBadge() {
  const ov = STATE.overview || {};
  const drive = ov.drive_sync || {};
  const meta = ov.sync_meta || {};
  const src = meta.source_sync || {};
  const warnings = ov.warnings || [];
  const health = ov.google_health || {};
  const actionable = Array.isArray(health.actionable) ? health.actionable : [];
  const reauth = !ov.test_mode && document.body.dataset.profile !== "private" &&
    actionable.find((item) => item.action === "/api/setup/google" &&
      ["auth_revoked", "auth_required"].includes(item.code));
  const notice = health.expiring_soon;
  const pill = $("btn-sync-pill");
  const dot = $("sync-dot");
  const label = $("sync-label");

  const isRemoteRefreshing = Boolean(meta.remote_refreshing);
  const isDriveSyncing = drive.state === "syncing";
  const isSourceSyncing = Number(src.pending || 0) > 0 || src.state === "syncing";
  const hasError = drive.state === "error" || src.state === "error" || warnings.length > 0 || Boolean(reauth);

  pill.classList.remove("is-syncing", "is-error");
  dot.className = "sync-dot";

  if (isRemoteRefreshing) {
    pill.classList.add("is-syncing");
    dot.classList.add("syncing");
    label.textContent = "同步 Google 中…";
  } else if (isSourceSyncing) {
    pill.classList.add("is-syncing");
    dot.classList.add("syncing");
    label.textContent = "回写日程中…";
  } else if (isDriveSyncing) {
    pill.classList.add("is-syncing");
    dot.classList.add("syncing");
    label.textContent = "同步 Drive 中…";
  } else if (hasError) {
    pill.classList.add("is-error");
    dot.classList.add("error");
    label.textContent = "同步异常 · 重试";
  } else {
    const tLabel = meta.google_synced_at
      ? formatShortTime(meta.google_synced_at)
      : formatShortTime(ov.updated_at);
    label.textContent = ov.test_mode ? `测试模式 ${tLabel}` :
      (drive.state === "disabled" && src.state === "disabled" ? `本地模式 ${tLabel}` : `已同步 ${tLabel}`);
  }

  const tipParts = [
    drive.last_message || "Drive 就绪",
    src.last_message && src.last_message !== "就绪" ? src.last_message : "",
    ov.updated_at ? `更新于 ${ov.updated_at}` : "",
  ].filter(Boolean);
  pill.title = `${tipParts.join(" · ")} · 点击刷新`;

  const bar = $("warnings-bar");
  const hintEl = $("warnings-hint");
  $("btn-google-reauth").classList.toggle("hidden", !reauth);
  $("btn-retry-warnings").classList.toggle("hidden", !warnings.length && !reauth);
  if ((warnings.length || reauth || notice) && !STATE.warningsDismissed) {
    const briefWarn = warnings.map((w) => w.split(":")[0]).join(" · ");
    $("warnings-text").textContent = warnings.length
      ? `部分数据源拉取异常：${briefWarn}`
      : reauth?.label || notice.label;
    const first = reauth || (warnings.length ? actionable.find((item) => item.hint) : null);
    const errorHint = [warnings.length && first?.label, first?.hint].filter(Boolean).join(" —— ");
    const cliAction = first?.action && first.action !== "/api/setup/google" ? `（${first.action}）` : "";
    const hintText = [errorHint + cliAction, notice?.hint].filter(Boolean).join(" ");
    if (hintEl) {
      hintEl.textContent = hintText;
      hintEl.classList.toggle("hidden", !hintText);
    }
    bar.title = [...warnings, hintText].filter(Boolean).join("\n");
    bar.classList.remove("hidden");
  } else {
    if (hintEl) {
      hintEl.textContent = "";
      hintEl.classList.add("hidden");
    }
    bar.classList.add("hidden");
  }
}

function shouldPollSyncStatus(ov) {
  if (!ov) return false;
  const drive = ov.drive_sync || {};
  const meta = ov.sync_meta || {};
  const src = meta.source_sync || {};
  return Boolean(
    meta.remote_refreshing ||
    drive.state === "syncing" ||
    Number(src.pending || 0) > 0 ||
    src.state === "syncing"
  );
}

function startSyncStatusPolling() {
  if (!STATE.overview || !shouldPollSyncStatus(STATE.overview)) return;
  if (SYNC_POLL_TIMER) return;
  SYNC_POLL_COUNT = 0;

  const tick = async () => {
    SYNC_POLL_TIMER = null;
    SYNC_POLL_COUNT += 1;
    if (SYNC_POLL_COUNT > 40) return;
    try {
      const st = await apiGet("/api/sync/status");
      if (!STATE.overview) return;
      const prevMeta = STATE.overview.sync_meta || {};
      const prevDrive = STATE.overview.drive_sync || {};
      const prevSource = prevMeta.source_sync || {};

      STATE.overview.drive_sync = st.drive_sync || prevDrive;
      STATE.overview.warnings = Array.isArray(st.warnings) ? st.warnings : (STATE.overview.warnings || []);
      STATE.overview.sync_meta = {
        ...prevMeta,
        remote_refreshing: Boolean(st.remote_refreshing),
        google_synced_at: st.google_synced_at ?? prevMeta.google_synced_at,
        revision: st.revision ?? prevMeta.revision,
        source_sync: st.source_sync || prevSource,
      };

      const driveJustFailed = prevDrive.state === "syncing" && st.drive_sync?.state === "error";
      const sourceJustFailed =
        (Number(prevSource.pending || 0) > 0 || prevSource.state === "syncing") &&
        st.source_sync?.state === "error";
      if (driveJustFailed || sourceJustFailed) {
        STATE.warningsDismissed = false;
        showToast(st.source_sync?.last_error || st.drive_sync?.last_message || "后台同步异常，可点击重试", "error");
      }

      renderSyncBadge();

      const newRev = Number(st.revision || 0);
      if (newRev > LAST_KNOWN_REVISION) {
        LAST_KNOWN_REVISION = newRev;
        await loadOverview(false, { localOnly: true, silent: true });
      }

      if (shouldPollSyncStatus(STATE.overview)) {
        SYNC_POLL_TIMER = setTimeout(tick, 1200);
      }
    } catch {
      // stop quietly on polling error
    }
  };

  SYNC_POLL_TIMER = setTimeout(tick, 1000);
}

function renderCategoryModalList() {
  const cats = STATE.overview?.categories || [];
  const listEl = $("cat-manage-list");
  listEl.innerHTML = "";
  for (const c of cats) {
    const row = document.createElement("div");
    row.className = "cat-manage-row";
    row.innerHTML = `
      <span>${escapeHtml(c.name)}</span>
      <div style="display:flex;gap:6px;">
        <button class="btn btn-ghost btn-sm" data-rename="${escapeHtml(c.id)}">改名</button>
        <button class="btn btn-ghost btn-sm" style="color:var(--danger)" data-delcat="${escapeHtml(c.id)}">删除</button>
      </div>
    `;
    row.querySelector("[data-rename]").addEventListener("click", async (ev) => {
      const nn = prompt(`重命名分类「${c.name}」为：`, c.name);
      if (!nn || !nn.trim()) return;
      await withButtonBusy(ev.currentTarget, "保存中…", async () => {
        try {
          const res = await apiPost("/api/categories/upsert", { action: "rename", id: c.id, name: nn.trim() });
          if (STATE.overview && res.categories) STATE.overview.categories = res.categories;
          markLocalSyncing({ drive: true });
          rerenderBoardAndTimeline();
          renderCategoryModalList();
          startSyncStatusPolling();
          showToast(`已重命名为：${nn.trim()}`, "success");
        } catch (err) {
          showToast(err.message, "error");
        }
      });
    });
    row.querySelector("[data-delcat]").addEventListener("click", async (ev) => {
      if (!confirm(`删除分类「${c.name}」？其下卡片将保留并移至默认分类。`)) return;
      await withButtonBusy(ev.currentTarget, "删除中…", async () => {
        try {
          const res = await apiPost("/api/categories/upsert", { action: "delete", id: c.id });
          if (STATE.activeCat === c.id) STATE.activeCat = "all";
          if (STATE.overview && res.categories) {
            STATE.overview.categories = res.categories;
            const fallbackCid = res.categories.some((x) => x.id === "workbench") ? "workbench" : res.categories[0]?.id;
            for (const p of STATE.overview.projects || []) {
              if (p.category === c.id && fallbackCid) p.category = fallbackCid;
            }
          }
          markLocalSyncing({ drive: true });
          rerenderBoardAndTimeline();
          renderCategoryModalList();
          startSyncStatusPolling();
          showToast(`已删除分类：${c.name}`, "success");
        } catch (err) {
          showToast(err.message, "error");
        }
      });
    });
    listEl.appendChild(row);
  }
}

async function loadOverview(force = false, opts = {}) {
  const { localOnly = false, silent = false } = opts;
  const reqSeq = ++OVERVIEW_REQ_SEQ;
  if (!silent && force) {
    $("btn-sync-pill").classList.add("is-syncing");
    $("sync-dot").className = "sync-dot syncing";
    $("sync-label").textContent = "同步中…";
  }
  try {
    const qs = `refresh=${force ? "1" : "0"}${localOnly ? "&local_only=1" : ""}`;
    const data = await apiGet(`/api/overview?${qs}`);
    if (reqSeq !== OVERVIEW_REQ_SEQ) return data;
    STATE.overview = data;
    if (data.orca_models) STATE.orcaModels = data.orca_models;
    LAST_KNOWN_REVISION = Math.max(LAST_KNOWN_REVISION, Number(data.sync_meta?.revision || 0));
    if (force) STATE.warningsDismissed = false;
    saveLocalOverviewCache(data);
    renderSyncBadge();
    renderTimeline();
    renderProposed();
    renderProjects();
    renderBrief();
    startSyncStatusPolling();
    return data;
  } catch (err) {
    if (!silent) {
      $("btn-sync-pill").classList.add("is-error");
      $("sync-dot").className = "sync-dot error";
      $("sync-label").textContent = "同步异常 · 重试";
      showToast(`加载失败：${err.message}`, "error");
    }
    throw err;
  }
}

async function triggerManualRefresh(btn = null) {
  const pill = $("btn-sync-pill");
  pill.disabled = true;
  try {
    const run = async () => {
      try {
        const ov = await loadOverview(true);
        const evCnt = (ov?.calendar_events || []).length;
        const tkCnt = (ov?.tasks?.items || []).length;
        const warnCnt = (ov?.warnings || []).length;
        if (warnCnt > 0) {
          showToast(`同步完成，${warnCnt} 项数据源有告警`, "warn");
        } else {
          showToast(`已刷新 · 日程 ${evCnt} 条 · 待办 ${tkCnt} 条`, "success");
        }
      } catch {
        // loadOverview already notified
      }
    };
    if (btn && btn !== pill) {
      await withButtonBusy(btn, "重试中…", run);
    } else {
      await run();
    }
  } finally {
    pill.disabled = false;
  }
}

let BACKGROUND_REFRESH_TIMER = null;
let LAST_BACKGROUND_REFRESH_AT = 0;
const BACKGROUND_REFRESH_INTERVAL_MS = 60000;
const BACKGROUND_REFRESH_MIN_GAP_MS = 55000;

function backgroundRefreshDue() {
  if (document.visibilityState !== "visible") return false;
  if (!STATE.overview?.google_connected) return false;
  const syncedAt = Number(STATE.overview?.sync_meta?.google_synced_at || 0) * 1000;
  const last = Math.max(LAST_BACKGROUND_REFRESH_AT, syncedAt);
  return Date.now() - last >= BACKGROUND_REFRESH_MIN_GAP_MS;
}

async function runBackgroundRefresh() {
  if (!backgroundRefreshDue()) return;
  LAST_BACKGROUND_REFRESH_AT = Date.now();
  try {
    await loadOverview(false, { silent: true });
  } catch {
    // Background refresh is best-effort; the sync badge already reports errors.
  }
}

function startBackgroundRefresh() {
  if (BACKGROUND_REFRESH_TIMER) return;
  document.addEventListener("visibilitychange", () => {
    if (document.visibilityState === "visible") runBackgroundRefresh();
  });
  window.addEventListener("focus", () => runBackgroundRefresh());
  BACKGROUND_REFRESH_TIMER = setInterval(() => {
    if (document.visibilityState === "visible") runBackgroundRefresh();
  }, BACKGROUND_REFRESH_INTERVAL_MS);
}

async function saveProjectEdits(extraProgress = "", triggerBtn = null) {
  const pid = STATE.selectedProjectId;
  if (!pid || !STATE.overview) return;
  const p = (STATE.overview.projects || []).find((x) => x.id === pid);
  if (!p) return;

  const prevProjects = cloneJson(STATE.overview.projects || []);
  const prevTasks = cloneJson(STATE.overview.tasks || { counts: {}, items: [] });

  const lsKind = p.linked_source?.kind || "";
  const checkedAtts = Array.from(document.querySelectorAll("#detail-attachments input[type='checkbox']:checked"))
    .map((el) => el.dataset.attRef)
    .filter(Boolean);
  const wsDir = $("edit-workspace-dir").value.trim();
  const nextStatus = $("edit-status").value;
  const wasActive = p.status !== "done" && p.status !== "archived";
  const nowCompleted = nextStatus === "done" || nextStatus === "archived";

  await ACTION_CANVAS?.flush();
  const actionGraph = ACTION_CANVAS?.getGraph() || p.action_graph || {version:1,nodes:[],edges:[]};
  const payload = {
    action: "update",
    id: pid,
    name: $("drawer-title").textContent.trim(),
    status: nextStatus,
    category: $("edit-category").value,
    background: $("edit-background").value.trim(),
    goal: $("edit-goal").value.trim(),
    workspace_dir: wsDir,
    add_progress: extraProgress,
    action_graph: actionGraph,
    attachments: checkedAtts,
  };
  if (lsKind === "event") {
    const sVal = $("edit-start-time").value.trim();
    const eVal = $("edit-end-time").value.trim();
    if (p.linked_source?.local && (!sVal || (eVal && eVal < sVal))) {
      showToast("请检查活动起止时间", "warn");
      return;
    }
    const timeChanged = sVal !== isoToLocalDatetimeInput(p.linked_source.due_at)
      || eVal !== isoToLocalDatetimeInput(p.linked_source.end_at);
    if (timeChanged) {
      if (sVal) payload.start_at = sVal;
      if (eVal || p.linked_source.local) payload.end_at = eVal;
    }
    payload.location = $("edit-event-location").value.trim();
  } else {
    if (lsKind === "task") {
      payload.due_at = $("edit-task-due").value.trim();
      if (p.linked_source?.local && !payload.due_at) {
        showToast("请选择截止日期", "warn");
        return;
      }
    }
    payload.deadline_at = lsKind === "task" && p.linked_source.local
      ? payload.due_at : $("edit-deadline-date").value.trim();
  }

  // Optimistic local state update
  p.name = payload.name;
  p.status = nextStatus;
  p.category = payload.category;
  p.background = payload.background;
  p.goal = payload.goal;
  p.workspace_dir = wsDir;
  p.local_file_path = wsDir;
  p.action_graph = actionGraph;
  p.next_actions = actionGraph.nodes.filter(n => n.status !== "done").map(n => n.text);
  p.blockers = actionGraph.nodes.filter(n => n.status !== "done" && n.blocker).flatMap(n => n.blocker.split("；"));
  p.attachments = checkedAtts;
  if (extraProgress) {
    p.completed = p.completed || [];
    p.completed.push(`${formatNowStamp()} ${extraProgress}`);
  }
  if (lsKind === "event" && p.linked_source) {
    if (payload.start_at) p.linked_source.due_at = payload.start_at;
    if (payload.end_at) p.linked_source.end_at = payload.end_at;
    p.linked_source.location = payload.location;
  } else if (lsKind === "task" && p.linked_source) {
    p.linked_source.due_at = payload.due_at;
    p.deadline_at = payload.deadline_at;
  } else {
    p.deadline_at = payload.deadline_at;
  }

  if (nowCompleted && lsKind === "task" && p.linked_source?.item_id) {
    const tid = p.linked_source.item_id;
    STATE.overview.tasks.items = (STATE.overview.tasks?.items || []).filter((t) => t.id !== tid || Boolean(t.local) !== Boolean(p.linked_source.local));
  }
  if (wasActive && nowCompleted) {
    closeProjectDrawer();
  }
  markLocalSyncing({ drive: true, source: Boolean(p.linked_source && !p.linked_source.local) });
  rerenderBoardAndTimeline();

  return withButtonBusy(triggerBtn, "保存中…", async () => {
    try {
      const res = await apiPost("/api/projects/upsert", payload);
      if (res.project) {
        upsertLocalProject(res.project);
      }
      if (p.linked_source?.local) await loadOverview(false, {localOnly: true, silent: true}).catch(() => {});
      if (extraProgress) $("quick-progress-input").value = "";
      rerenderBoardAndTimeline();
      if (STATE.selectedProjectId === pid && res.project) {
        renderDrawerBoundChip(res.project);
        $("btn-toggle-done-project").textContent =
          (res.project.status === "done" || res.project.status === "archived") ? "恢复进行中" : "✓ 标记完成";
        const comp = res.project.completed || [];
        $("completed-count").textContent = comp.length;
        $("detail-completed").innerHTML = comp.map((c) => `<li>${escapeHtml(c)}</li>`).join("") || "<li>暂无记录</li>";
      }
      startSyncStatusPolling();
      showToast(savedToastText(Boolean(res.project?.linked_source), lsKind === "event"), "success");
    } catch (err) {
      STATE.overview.projects = prevProjects;
      STATE.overview.tasks = prevTasks;
      rerenderBoardAndTimeline();
      showToast(`保存失败：${err.message}`, "error");
      throw err;
    }
  });
}

// Drag & drop onto main board
const dropZone = $("main-drop-zone");
dropZone.addEventListener("dragover", (ev) => {
  if (!STATE.dragItem) return;
  ev.preventDefault();
  ev.dataTransfer.dropEffect = "copy";
  dropZone.classList.add("drag-over");
  $("drop-zone-hint").classList.remove("hidden");
});
dropZone.addEventListener("dragleave", (ev) => {
  if (!dropZone.contains(ev.relatedTarget)) {
    dropZone.classList.remove("drag-over");
    $("drop-zone-hint").classList.add("hidden");
  }
});
dropZone.addEventListener("drop", async (ev) => {
  ev.preventDefault();
  dropZone.classList.remove("drag-over");
  $("drop-zone-hint").classList.add("hidden");
  const item = STATE.dragItem;
  STATE.dragItem = null;
  if (item) await sendSourceToBoard(item);
});

// Event bindings
document.querySelectorAll("[data-close]").forEach((el) => {
  el.addEventListener("click", () => {
    if (el.dataset.close === "project-drawer") {
      closeProjectDrawer();
    } else {
      $(el.dataset.close).classList.add("hidden");
      clearTimelineSelection();
    }
  });
});

document.addEventListener("keydown", (ev) => {
  if (ev.key === "Escape") {
    if (ACTION_CANVAS?.handleEscape()) return;
    closeProjectDrawer();
    ["brief-drawer", "chat-drawer", "cat-modal", "import-modal", "source-detail-modal", "delete-source-modal"].forEach((id) => {
      const el = $(id);
      if (el) el.classList.add("hidden");
    });
    clearTimelineSelection();
  }
});

$("project-search").addEventListener("input", (ev) => {
  STATE.searchQuery = ev.target.value;
  renderProjects();
});

$("att-search").addEventListener("input", (ev) => {
  const q = ev.target.value.trim().toLowerCase();
  document.querySelectorAll("#detail-attachments .att-pick-row").forEach((row) => {
    const hay = row.dataset.searchText || "";
    row.classList.toggle("hidden", Boolean(q) && !hay.includes(q));
  });
});

// 双击卡号复制到剪贴板
const writeClipboard = async (text) => {
  // 先试异步剪贴板；被权限策略拒绝时退回 execCommand；再不行就把文字选中，让用户直接 Ctrl+C
  try {
    if (navigator.clipboard && navigator.clipboard.writeText) {
      await navigator.clipboard.writeText(text);
      return true;
    }
  } catch (err) {
    /* 落到下面的兜底 */
  }
  try {
    const ta = document.createElement("textarea");
    ta.value = text;
    ta.setAttribute("readonly", "");
    ta.style.position = "fixed";
    ta.style.top = "-1000px";
    ta.style.opacity = "0";
    document.body.appendChild(ta);
    ta.select();
    const ok = document.execCommand("copy");
    ta.remove();
    if (ok) return true;
  } catch (err) {
    /* 继续兜底 */
  }
  return false;
};

const copyCardId = async () => {
  const el = $("drawer-pid");
  const raw = (el.textContent || "").trim();
  if (!raw) return;
  const ok = await writeClipboard(raw);
  if (ok) {
    showToast(`已复制卡号：${raw}`, "success");
    return;
  }
  // 系统不让写剪贴板时，至少把卡号选中，用户按下 Ctrl+C 即可
  try {
    const range = document.createRange();
    range.selectNodeContents(el);
    const sel = window.getSelection();
    sel.removeAllRanges();
    sel.addRange(range);
  } catch (err) {
    /* 忽略选中失败 */
  }
  showToast("浏览器未授权剪贴板，卡号已选中，按 Ctrl+C 复制", "warn");
};
$("drawer-pid").addEventListener("dblclick", copyCardId);
$("drawer-pid").addEventListener("keydown", (ev) => {
  if (ev.key === "Enter" || ev.key === " ") {
    ev.preventDefault();
    copyCardId();
  }
});

// Double-click drawer title to rename inline
$("drawer-title").addEventListener("dblclick", () => {
  const pid = STATE.selectedProjectId;
  if (!pid) return;
  const titleEl = $("drawer-title");
  const inp = $("drawer-title-input");
  inp.value = titleEl.textContent.trim();
  titleEl.classList.add("hidden");
  inp.classList.remove("hidden");
  inp.focus();
  inp.select();
});

async function commitInlineRename() {
  const titleEl = $("drawer-title");
  const inp = $("drawer-title-input");
  if (inp.classList.contains("hidden")) return;
  const newName = inp.value.trim();
  const oldName = titleEl.textContent.trim();
  inp.classList.add("hidden");
  titleEl.classList.remove("hidden");
  if (!newName || newName === oldName) return;
  const pid = STATE.selectedProjectId;
  if (!pid || !STATE.overview) return;

  const prevProjects = cloneJson(STATE.overview.projects || []);
  titleEl.textContent = newName;
  const card = (STATE.overview.projects || []).find((x) => x.id === pid);
  if (card) card.name = newName;
  markLocalSyncing({ drive: true, source: Boolean(card?.linked_source && !card.linked_source.local) });
  rerenderBoardAndTimeline();

  try {
    const res = await apiPost("/api/projects/upsert", { action: "update", id: pid, name: newName });
    if (res.project) upsertLocalProject(res.project);
    rerenderBoardAndTimeline();
    startSyncStatusPolling();
    showToast(driveSyncOn()
      ? "已重命名，等待同步 Drive"
      : (card?.linked_source ? "已重命名，含绑定日程" : "已重命名"), "success");
  } catch (err) {
    STATE.overview.projects = prevProjects;
    titleEl.textContent = oldName;
    rerenderBoardAndTimeline();
    showToast(`重命名失败：${err.message}`, "error");
  }
}

$("drawer-title-input").addEventListener("keydown", (ev) => {
  if (ev.key === "Enter") {
    ev.preventDefault();
    commitInlineRename();
  } else if (ev.key === "Escape") {
    ev.stopPropagation();
    $("drawer-title-input").classList.add("hidden");
    $("drawer-title").classList.remove("hidden");
  }
});
$("drawer-title-input").addEventListener("blur", commitInlineRename);

// Workspace directory actions
$("btn-pick-workspace").addEventListener("click", async () => {
  const btn = $("btn-pick-workspace");
  await withButtonBusy(btn, "选择中…", async () => {
    try {
      const res = await apiPost("/api/system/pick-folder", {});
      if (res.ok && res.path) {
        $("edit-workspace-dir").value = res.path;
        await saveProjectEdits("");
      } else if (res.error) {
        showToast(res.error, "warn");
      }
    } catch (err) {
      showToast(`选文件夹失败：${err.message}`, "error");
    }
  });
});

$("btn-copy-workspace").addEventListener("click", async () => {
  const path = $("edit-workspace-dir").value.trim();
  if (!path) return showToast("工作区目录为空");
  await navigator.clipboard.writeText(path);
  showToast("已复制工作区路径", "success");
});

$("btn-open-workspace").addEventListener("click", async () => {
  const path = $("edit-workspace-dir").value.trim();
  if (!path) return showToast("请先填写或选择工作区目录");
  try {
    await apiPost("/api/system/open-path", { path });
  } catch (err) {
    showToast(`打开失败：${err.message}`, "error");
  }
});

// Link local reference attachments (zero-copy original path)
$("btn-link-local-att").addEventListener("click", async () => {
  const pid = STATE.selectedProjectId;
  if (!pid) return;
  const btn = $("btn-link-local-att");
  await withButtonBusy(btn, "选择中…", async () => {
    try {
      const pick = await apiPost("/api/system/pick-files", {});
      if (!pick.ok) {
        if (pick.error) showToast(pick.error, "warn");
        return;
      }
      if (!pick.files?.length) return;
      const res = await apiPost("/api/attachments/link-local", {
        project_id: pid,
        files: pick.files,
      });
      if (res.suggested_workspace_dir) {
        showToast(`已关联 ${res.added.length} 份原路径文件，并自动设置工作区为母文件夹`, "success");
      } else {
        showToast(`已关联 ${res.added.length} 份本机参考文件`, "success");
      }
      await loadOverview(false, { localOnly: true });
      openProjectDrawer(pid, "progress");
    } catch (err) {
      showToast(`关联失败：${err.message}`, "error");
    }
  });
});

// Smart Import modal (unified Paste + WeChat)
let importSession = 0;
let adoptingImport = false;
const skippedProposals = new Set();

function showImportProposals(proposals, message, session) {
  if (session !== importSession || adoptingImport) return;
  STATE.wechatProposals = proposals;
  skippedProposals.clear();
  $("wechat-proposals-list").replaceChildren();
  $("wechat-proposals-sub").textContent = message;
  $("import-adoption-result").hidden = true;
  renderWechatProposals();
  if (proposals.length && matchMedia("(max-width: 660px)").matches) {
    $("import-preview-heading").scrollIntoView({ block: "nearest" });
  }
}

function wechatAutoApplyText(auto) {
  const parts = [`采集完成：主归档已整理，自动新增 ${auto.new_count} 张、更新 ${auto.updated_count} 张卡片。`];
  if (auto.skipped_count) parts.push(`另有 ${auto.skipped_count} 条候选留待人工确认。`);
  const failures = Array.isArray(auto.failures) ? auto.failures : [];
  if (failures.length) {
    const timeout = failures.filter((row) => row.kind === "timeout").length;
    const detail = failures[0].reason || "原因未记录";
    parts.push(timeout
      ? `有 ${failures.length} 段记录因模型超时未能分析（${detail}），其余记录已落地。`
      : `有 ${failures.length} 段记录分析失败（${detail}）。`);
  }
  return parts.join("");
}

function wechatScheduleHint() {
  const last = STATE.overview?.wechat_last_schedule;
  if (!last || typeof last !== "object") return null;
  const code = Number(last.code);
  const errors = Number(last.errors_count || 0);
  if (code === 0 && !errors) return null;
  const at = last.at ? `最近一次定时采集（${last.at}）` : "最近一次定时采集";
  const total = Number(last.total_messages || 0);
  if (code === 1 && total > 0) {
    return {
      text: `${at}部分会话失败：已采集 ${total} 条，${errors || 1} 个会话异常，可稍后手动重试。`,
      type: "info",
    };
  }
  return {
    text: `${at}失败：${last.error || "请检查微信采集工具与网络后重试。"}`,
    type: "error",
  };
}

function setWechatCollectStatus(msg, type = "info") {  const box = $("wechat-collect-status");
  if (!box) return;
  if (!msg) {
    box.textContent = "";
    box.className = "import-status-banner hidden";
    return;
  }
  box.textContent = msg;
  box.className = "import-status-banner";
  if (type === "error") box.classList.add("is-error");
  else if (type === "success") box.classList.add("is-success");
}

function syncWechatLogsViewport() {
  const listEl = $("wechat-logs-list");
  const collapse = $("wechat-logs-collapse");
  if (!listEl || !collapse) return;
  if (!collapse.open) {
    listEl.style.maxHeight = "";
    return;
  }
  const rows = [...listEl.querySelectorAll(".cat-manage-row")];
  if (rows.length <= 3) {
    listEl.style.maxHeight = "";
    return;
  }
  const first = rows[0].getBoundingClientRect();
  const third = rows[2].getBoundingClientRect();
  const style = getComputedStyle(listEl);
  const chrome = (parseFloat(style.paddingTop) || 0) + (parseFloat(style.paddingBottom) || 0)
    + (parseFloat(style.borderTopWidth) || 0) + (parseFloat(style.borderBottomWidth) || 0);
  listEl.style.maxHeight = `${Math.ceil(third.bottom - first.top + chrome)}px`;
}

async function loadWechatLogsIntoImportModal() {
  const listEl = $("wechat-logs-list");
  const countEl = $("wechat-logs-count");
  if (countEl) countEl.textContent = "";
  listEl.style.maxHeight = "";
  listEl.innerHTML = `<div class="meta-text">正在读取最近增量微信记录…</div>`;
  try {
    const res = await apiGet("/api/wechat/recent-logs");
    const logs = res.logs || [];
    listEl.innerHTML = "";
    for (const lg of logs) {
      const row = document.createElement("div");
      row.className = "cat-manage-row";
      row.innerHTML = `
        <div style="min-width:0;flex:1;">
          <strong>${escapeHtml(lg.filename)}</strong>
          <div class="meta-text">${escapeHtml(lg.mtime)} · ${Math.max(1, Math.round((lg.size_bytes || 0) / 1024))} KB</div>
        </div>
        <button class="btn btn-subtle btn-sm" type="button">${lg.proposals_ready ? "查看候选卡片" : "AI 识别"}</button>
      `;
      row.querySelector("button").addEventListener("click", async (ev) => {
        const b = ev.currentTarget;
        await withButtonBusy(b, "分析中…", async () => {
          const session = ++importSession;
          setWechatCollectStatus(`正在 AI 分析 ${lg.filename}…`, "info");
          try {
            const aiRes = await apiPost("/api/wechat/analyze-proposals", { md_path: lg.md_path });
            if (aiRes.ok && Array.isArray(aiRes.proposals) && aiRes.proposals.length > 0) {
              setWechatCollectStatus("");
              showImportProposals(aiRes.proposals, `从微信记录识别出 ${aiRes.proposals.length} 张候选卡片。`, session);
            } else if (aiRes.ok) {
              setWechatCollectStatus(`${lg.filename} 中无新增待办或日程。`, "success");
              showToast(`${lg.filename} 中无新增待办或日程`);
            } else {
              setWechatCollectStatus(`AI 识别失败：${aiRes.error || "LLM 暂不可用"}`, "error");
              showToast(`AI 识别失败：${aiRes.error || "LLM 暂不可用"}`, "error");
            }
          } catch (err) {
            setWechatCollectStatus(`AI 识别出错：${err.message}`, "error");
            showToast(`AI 识别出错：${err.message}`, "error");
          }
        });
      });
      listEl.appendChild(row);
    }
    if (countEl) countEl.textContent = String(logs.length);
    syncWechatLogsViewport();
  } catch (err) {
    listEl.innerHTML = `<div class="meta-text">读取失败：${escapeHtml(err.message)}</div>`;
  }
}

$("wechat-logs-collapse")?.addEventListener("toggle", syncWechatLogsViewport);
window.addEventListener("resize", () => { if ($("wechat-logs-collapse")?.open) syncWechatLogsViewport(); });

function switchImportTab(tabName) {
  document.querySelectorAll(".itab").forEach((b) => {
    const active = b.dataset.itab === tabName;
    b.classList.toggle("active", active);
    b.setAttribute("aria-pressed", String(active));
  });
  $("itab-paste").classList.toggle("hidden", tabName !== "paste");
  $("itab-wechat").classList.toggle("hidden", tabName !== "wechat");
  if (tabName === "paste") {
    $("paste-source-text").focus();
  } else {
    syncWechatCollectionRange();
    loadWechatLogsIntoImportModal();
  }
}

document.querySelectorAll(".itab").forEach((btn) => {
  btn.addEventListener("click", () => switchImportTab(btn.dataset.itab));
});

document.addEventListener("workbench:installation-changed", () => {
  loadOverview(false, {localOnly: true}).then(() => {
    if (STATE.selectedProjectId) renderDispatchTab();
  }).catch(() => {});
});

$("btn-smart-import").addEventListener("click", () => {
  if (adoptingImport) {
    $("import-modal").classList.remove("hidden");
    return;
  }
  showImportProposals([], "", ++importSession);
  $("paste-source-text").value = "";
  const errBox = $("paste-error-msg");
  if (errBox) {
    errBox.textContent = "";
    errBox.classList.add("hidden");
  }
  setWechatCollectStatus("");
  $("import-modal").classList.remove("hidden");
  switchImportTab("paste");
});

document.querySelectorAll(".dtab").forEach((btn) => {
  btn.addEventListener("click", () => switchDrawerTab(btn.dataset.dtab));
});

$("btn-canvas-add-agent").addEventListener("click", () => ACTION_CANVAS?.add("agent"));
$("btn-canvas-add-human").addEventListener("click", () => ACTION_CANVAS?.add("human"));
$("btn-canvas-layout").addEventListener("click", () => {
  // 分层与按实测尺寸排布统一由画布模块负责；这里原先另有一份坐标算法（写死 256×128），
  // 与模块里的那份各算各的，是节点叠字的一个来源，已删掉，只保留这一处入口。
  ACTION_CANVAS?.autoLayout();
});
// 画布上方的「对此派单」：把选中步骤带进智能派单页
$("btn-canvas-dispatch").addEventListener("click", () => {
  const ids = ACTION_CANVAS?.getSelectedIds() || [];
  if (!ids.length) {
    showToast("先在画布上选中至少一个步骤", "warn");
    return;
  }
  syncDispatchScopeFromCanvas();
  switchDrawerTab("dispatch");
});

// 画布上选中的步骤同时成为派单范围（切页时自动同步）
function syncDispatchScopeFromCanvas() {
  const ids = ACTION_CANVAS?.getSelectedIds() || [];
  if (!STATE.selectedProjectId) return;
  if (JSON.stringify(STATE.dispatchSelectedNodeIds || []) === JSON.stringify(ids)) return;
  const prior = STATE.dispatchDrafts[STATE.selectedProjectId] || {};
  if (JSON.stringify(prior.lastGeneratedNodeIds || []) !== JSON.stringify(ids)) {
    $("dispatch-prompt-text").value = "";
    prior.lastGeneratedPrompt = "";
    prior.lastGeneratedNodeIds = [];
    saveCurrentDispatchDraft(STATE.selectedProjectId, prior);
    renderSendOrcaButton();
  }
  STATE.dispatchSelectedNodeIds = ids;
  saveCurrentDispatchDraft(STATE.selectedProjectId, { selectedNodeIds: ids });
  renderDispatchScope();
}
$("btn-scope-reselect").addEventListener("click", () => switchDrawerTab("progress"));
$("btn-scope-clear").addEventListener("click", () => {
  STATE.dispatchSelectedNodeIds = [];
  $("dispatch-prompt-text").value = "";
  saveCurrentDispatchDraft(STATE.selectedProjectId, { selectedNodeIds: [], lastGeneratedPrompt: "", lastGeneratedNodeIds: [] });
  renderDispatchScope();
  renderSendOrcaButton();
});

$("btn-sync-pill").addEventListener("click", () => triggerManualRefresh($("btn-sync-pill")));
$("btn-retry-warnings").addEventListener("click", () => triggerManualRefresh($("btn-retry-warnings")));
$("btn-google-reauth").addEventListener("click", async (event) => {
  const button = event.currentTarget;
  button.disabled = true;
  try {
    if (STATE.overview?.google_health?.bundle_token?.has_client_creds) {
      const endpoint = document.body.dataset.profile === "private" ? "/api/settings/google-oauth" : "/api/setup/google";
      const result = await apiPost(endpoint, {enabled: true, reuse_saved: true});
      if (!result.url) throw new Error("Google 授权链接未返回");
      location.assign(result.url);
    } else {
      const {openGoogleSettings} = await import("/onboarding.js");
      await openGoogleSettings();
    }
  } catch (error) {
    showToast(error.message, "error");
  } finally {
    button.disabled = false;
  }
});
$("btn-dismiss-warnings").addEventListener("click", () => {
  STATE.warningsDismissed = true;
  $("warnings-bar").classList.add("hidden");
});

const PROPOSAL_CONTAINERS = ["工作", "学习", "个人生活", "我的任务"];

function syncProposalInputsToState() {
  const cards = $("wechat-proposals-list").querySelectorAll(".proposal-card");
  cards.forEach((cardEl) => {
    const idx = Number(cardEl.dataset.idx);
    const p = STATE.wechatProposals[idx];
    if (!p) return;
    p.mode = cardEl.querySelector(".prop-mode").value;
    p.target_project_id = cardEl.querySelector(".prop-target-pid").value;
    p.kind = cardEl.querySelector(".prop-kind").value;
    p.container_name = cardEl.querySelector(".prop-container").value;
    p.summary = cardEl.querySelector(".prop-summary").value.trim();
    p.due_at = cardEl.querySelector(".prop-due").value.trim();
    p.start_at = cardEl.querySelector(".prop-start").value.trim();
    p.end_at = cardEl.querySelector(".prop-end").value.trim();
    p.location = cardEl.querySelector(".prop-location").value.trim();
    p.background = cardEl.querySelector(".prop-bg").value.trim();
    p.goal = cardEl.querySelector(".prop-goal").value.trim();
    p.progress = cardEl.querySelector(".prop-progress").value.split("\n").map((x) => x.trim()).filter(Boolean);
    p.blockers = cardEl.querySelector(".prop-blockers").value.split(/[；;\n]/).map((x) => x.trim()).filter((x) => x && x !== "暂无");
    p.local_file_path = cardEl.querySelector(".prop-local-path").value.trim();
  });
}

function renderWechatProposals() {
  const listEl = $("wechat-proposals-list");
  const expanded = new Set([...listEl.querySelectorAll(".proposal-editor[open]")]
    .map((editor) => editor.closest(".proposal-card").dataset.idx));
  $("wechat-proposals-sub").hidden = !STATE.wechatProposals.length;
  $("btn-adopt-all-proposals").hidden = !STATE.wechatProposals.length;
  if (!STATE.wechatProposals.length) {
    listEl.innerHTML = $("import-adoption-result").hidden
      ? `<div class="import-empty">粘贴文本或采集微信消息后，候选卡片会显示在这里。</div>`
      : "";
    return;
  }
  $("btn-adopt-all-proposals").disabled = STATE.wechatProposals.every((proposal) => skippedProposals.has(proposal));
  const activeProjects = (STATE.overview?.projects || []).filter((x) => x.status !== "done" && x.status !== "archived" && x.status !== "deprecated");
  listEl.innerHTML = STATE.wechatProposals.map((p, idx) => {
    const configuredContainers = STATE.overview?.proposal_containers?.[p.kind];
    const containerOpts = (configuredContainers?.length ? configuredContainers : PROPOSAL_CONTAINERS).map(
      (c) => `<option value="${escapeHtml(c)}" ${p.container_name === c ? "selected" : ""}>${escapeHtml(c)}</option>`
    ).join("");
    const targetOpts = [`<option value="">-- 选择要追加的已有卡片 --</option>`]
      .concat(activeProjects.map((ap) => `<option value="${escapeHtml(ap.id)}" ${p.target_project_id === ap.id ? "selected" : ""}>${escapeHtml(ap.id)} · ${escapeHtml(ap.name)}</option>`))
      .join("");
    const isEvent = p.kind === "event";
    const isAppend = p.mode === "append";
    return `
      <div class="proposal-card" data-idx="${idx}">
        <div class="proposal-card-head">
          <label class="proposal-select">
            <input type="checkbox" class="prop-select" ${skippedProposals.has(p) ? "" : "checked"}>
            <strong class="prop-preview-title">${escapeHtml(p.summary || "未命名候选卡")}</strong>
          </label>
          <span class="code-tag proposal-kind ${isEvent && !isAppend ? "is-event" : ""}">${isAppend ? "追加进展" : isEvent ? "活动" : "待办"}</span>
        </div>
        <div class="proposal-preview-meta">${escapeHtml(isEvent ? String(p.start_at || "").slice(0, 16).replace("T", " ") : isoToDateInput(p.due_at || ""))}</div>
        <details class="proposal-editor" ${expanded.has(String(idx)) ? "open" : ""}>
        <summary>编辑候选卡</summary>
        <div class="proposal-grid-2">
          <label class="proposal-field">
            <span>处理方式</span>
            <select class="prop-mode">
              <option value="create" ${!isAppend ? "selected" : ""}>新建日程并上板</option>
              <option value="append" ${isAppend ? "selected" : ""}>追加进展到已有卡片</option>
            </select>
          </label>
          <label class="proposal-field prop-target-wrap ${isAppend ? "" : "hidden"}">
            <span>目标已有卡片</span>
            <select class="prop-target-pid">${targetOpts}</select>
          </label>
        </div>
        <div class="proposal-grid-2 prop-create-only ${isAppend ? "hidden" : ""}">
          <label class="proposal-field">
            <span>类型</span>
            <select class="prop-kind">
              <option value="task" ${!isEvent ? "selected" : ""}>Google Tasks 待办</option>
              <option value="event" ${isEvent ? "selected" : ""}>Google 日历活动</option>
            </select>
          </label>
          <label class="proposal-field">
            <span>归属日历或清单</span>
            <select class="prop-container">${containerOpts}</select>
          </label>
        </div>
        <label class="proposal-field">
          <span>标题</span>
          <input type="text" class="prop-summary" value="${escapeHtml(p.summary || "")}" />
        </label>
        <div class="proposal-grid-2 prop-create-only ${isAppend ? "hidden" : ""}">
          <label class="proposal-field ${isEvent ? "hidden" : ""}">
            <span>Tasks 截止日期</span>
            <input type="date" class="prop-due" value="${escapeHtml(isoToDateInput(p.due_at || ""))}" />
          </label>
          <label class="proposal-field ${isEvent ? "" : "hidden"}">
            <span>开始时间</span>
            <input type="datetime-local" class="prop-start" value="${escapeHtml(isoToLocalDatetimeInput(p.start_at || ""))}" />
          </label>
          <label class="proposal-field ${isEvent ? "" : "hidden"}">
            <span>结束时间</span>
            <input type="datetime-local" class="prop-end" value="${escapeHtml(isoToLocalDatetimeInput(p.end_at || ""))}" />
          </label>
        </div>
        <div class="proposal-grid-2 prop-create-only ${isAppend ? "hidden" : ""}">
          <label class="proposal-field">
            <span>背景</span>
            <input type="text" class="prop-bg" value="${escapeHtml(p.background || "")}" />
          </label>
          <label class="proposal-field">
            <span>地点</span>
            <input type="text" class="prop-location" value="${escapeHtml(p.location || "")}" />
          </label>
        </div>
        <label class="proposal-field">
          <span>${isAppend ? "要追加的进展内容" : "目标"}</span>
          <input type="text" class="prop-goal" value="${escapeHtml(p.goal || "")}" />
        </label>
        <div class="proposal-grid-2">
          <label class="proposal-field ${isAppend ? "hidden" : ""}">
            <span>进展<span class="label-hint">每行一条</span></span>
            <textarea class="prop-progress" rows="2">${escapeHtml((p.progress || []).join("\n"))}</textarea>
          </label>
          <label class="proposal-field">
            <span>卡点</span>
            <textarea class="prop-blockers" rows="2">${escapeHtml((p.blockers || []).join("；") || "暂无")}</textarea>
          </label>
        </div>
        <label class="proposal-field">
          <span>本机文件路径</span>
          <input type="text" class="prop-local-path" value="${escapeHtml(p.local_file_path || "")}" placeholder="填写完整文件路径" />
        </label>
        </details>
      </div>
    `;
  }).join("");

  listEl.querySelectorAll(".prop-select").forEach((checkbox) => {
    checkbox.addEventListener("change", () => {
      const proposal = STATE.wechatProposals[Number(checkbox.closest(".proposal-card").dataset.idx)];
      if (checkbox.checked) skippedProposals.delete(proposal);
      else skippedProposals.add(proposal);
      $("btn-adopt-all-proposals").disabled = STATE.wechatProposals.every((item) => skippedProposals.has(item));
    });
  });
  listEl.querySelectorAll(".prop-summary").forEach((input) => {
    input.addEventListener("input", () => {
      input.closest(".proposal-card").querySelector(".prop-preview-title").textContent = input.value.trim() || "未命名候选卡";
    });
  });

  listEl.querySelectorAll(".prop-mode").forEach((sel) => {
    sel.addEventListener("change", () => {
      syncProposalInputsToState();
      renderWechatProposals();
    });
  });

  listEl.querySelectorAll(".prop-kind").forEach((sel) => {
    sel.addEventListener("change", () => {
      syncProposalInputsToState();
      const idx = Number(sel.closest(".proposal-card").dataset.idx);
      const item = STATE.wechatProposals[idx];
      if (item) {
        if (item.kind === "event" && !item.start_at && item.due_at) {
          item.start_at = `${isoToDateInput(item.due_at)}T09:00`;
          item.end_at = `${isoToDateInput(item.due_at)}T10:00`;
        } else if (item.kind === "task" && !item.due_at && item.start_at) {
          item.due_at = isoToDateInput(item.start_at);
        }
      }
      renderWechatProposals();
    });
  });

}

$("btn-adopt-all-proposals").addEventListener("click", async () => {
  if (adoptingImport) return;
  syncProposalInputsToState();
  const selected = STATE.wechatProposals.filter((item) => !skippedProposals.has(item));
  if (!selected.length) return;
  const button = $("btn-adopt-all-proposals");
  const result = $("import-adoption-result");
  adoptingImport = true;
  $("wechat-proposals-list").inert = true;
  $("import-modal").querySelector(".import-inputs").inert = true;
  try {
    await withButtonBusy(button, "正在纳管…", async () => {
      const res = await apiPost("/api/wechat/adopt-proposals", { proposals: selected });
      const count = (res.adopted || []).length;
      const errors = res.errors || [];
      const completed = new Set((res.adopted_indices || []).map((index) => selected[index]));
      STATE.wechatProposals = STATE.wechatProposals.filter((item) => !completed.has(item));
      result.textContent = errors.length
        ? `已纳管 ${count} 张，失败 ${errors.length} 张：${errors[0]}`
        : `已纳管 ${count} 张卡片`;
      result.hidden = false;
      $("wechat-proposals-list").replaceChildren();
      renderWechatProposals();
      for (const item of res.created_projects || []) upsertLocalProject(item, { prepend: true });
      for (const item of res.updated_projects || []) upsertLocalProject(item);
      if (count) await loadOverview(false, { localOnly: true });
    });
  } catch (error) {
    showToast(`纳管结果读取失败：${error.message}`, "error");
  } finally {
    adoptingImport = false;
    button.disabled = STATE.wechatProposals.every((item) => skippedProposals.has(item));
    $("wechat-proposals-list").inert = false;
    $("import-modal").querySelector(".import-inputs").inert = false;
  }
});

function syncWechatCollectionRange() {
  const mode = $("wechat-collect-mode");
  const sinceLast = mode.querySelector('[value="since_last"]');
  const hasHistory = Boolean(STATE.overview?.wechat_has_collected);
  const previouslyDisabled = sinceLast.disabled;
  sinceLast.disabled = !hasHistory;
  if (!hasHistory) mode.value = "days";
  else if (previouslyDisabled) mode.value = "since_last";
  $("wechat-collect-days-field").hidden = mode.value !== "days";
  const hint = wechatScheduleHint();
  const statusBox = $("wechat-collect-status");
  if (hint && statusBox?.classList.contains("hidden")) {
    setWechatCollectStatus(hint.text, hint.type);
  }
}

$("wechat-collect-mode").addEventListener("change", (event) => {
  $("wechat-collect-days-field").hidden = event.target.value !== "days";
});

$("btn-collect").addEventListener("click", async () => {
  const btn = $("btn-collect");
  const mode = $("wechat-collect-mode").value;
  const daysInput = $("wechat-collect-days");
  const payload = {mode};
  if (mode === "days") {
    const days = daysInput.valueAsNumber;
    if (!Number.isSafeInteger(days) || days < 1) {
      daysInput.focus();
      setWechatCollectStatus("请输入正整数天数。", "error");
      return;
    }
    payload.days = days;
  }
  await withButtonBusy(btn, "采集中…", async () => {
    const session = ++importSession;
    setWechatCollectStatus("正在采集微信消息与附件…", "info");
    try {
      const res = await apiPost("/api/wechat/collect", payload);
      showToast(`采集完成：主归档 ${res.total_messages} 条，附件 ${res.attachments_summary?.eligible_extracted || 0} 份`, "success");
      await loadOverview(false, { localOnly: true });
      syncWechatCollectionRange();
      await loadWechatLogsIntoImportModal();
      const auto = res.wechat_auto_apply;
      if (auto && auto.automation) {
        // 服务端已按定时任务同一条链条自动落地，卡片此刻就在板上；
        // 这里不再弹候选清单，免得同一件事被人工再纳管一遍。
        setWechatCollectStatus(wechatAutoApplyText(auto), auto.status === "failed" ? "error" : "success");
        showToast(
          auto.new_count || auto.updated_count
            ? `已自动新增 ${auto.new_count} 张、更新 ${auto.updated_count} 张卡片`
            : "自动整理已完成：本轮无需新增卡片",
          auto.status === "failed" ? "warn" : "success",
        );
      } else if (res.total_messages > 0 && res.md_path) {
        setWechatCollectStatus(`已采集 ${res.total_messages} 条消息，正在识别候选卡…`, "info");
        btn.innerHTML = `<span class="btn-spinner" aria-hidden="true"></span>AI 分析中…`;
        const aiRes = await apiPost("/api/wechat/analyze-proposals", { md_path: res.md_path });
        if (aiRes.ok && Array.isArray(aiRes.proposals) && aiRes.proposals.length > 0) {
          setWechatCollectStatus("");
          showImportProposals(aiRes.proposals, `本次微信采集识别出 ${aiRes.proposals.length} 张候选卡片。`, session);
        } else if (aiRes.ok) {
          setWechatCollectStatus("采集并分析完成：本次增量记录无新增待办或日程。", "success");
          showToast("AI 分析完成：本次增量记录无新增待办或日程");
        } else {
          setWechatCollectStatus(`采集已完成，但 AI 识别跳过：${aiRes.error || "LLM 暂不可用"}`, "error");
          showToast(`AI 识别跳过：${aiRes.error || "LLM 暂不可用"}`, "warn");
        }
      } else {
        setWechatCollectStatus("采集完成：暂无新的增量微信消息。", "success");
      }
    } catch (err) {
      setWechatCollectStatus(`采集出错：${err.message}`, "error");
      showToast(`采集出错：${err.message}`, "error");
    }
  });
});

$("btn-brief").addEventListener("click", () => $("brief-drawer").classList.remove("hidden"));
$("btn-refresh-brief")?.addEventListener("click", async () => {
  const btn = $("btn-refresh-brief");
  await withButtonBusy(btn, "生成中…", async () => {
    try {
      const res = await apiPost("/api/brief/refresh", {});
      if (res.skipped === "recent_attempt") {
        showToast("刚刚已刷新过简报，请稍后再试", "warn");
        return;
      }
      if (res.ok && STATE.overview) {
        if (res.human_brief) STATE.overview.human_brief = res.human_brief;
        if (res.brief_generation) STATE.overview.brief_generation = res.brief_generation;
        renderBrief();
        showToast(res.mode === "llm" ? "已重新生成今日简报" : "主力模型暂不可用，已用本地兜底模板刷新", res.mode === "llm" ? "success" : "warn");
      }
    } catch (err) {
      showToast(`刷新简报失败：${err.message}`, "error");
    }
  });
});
$("btn-ai-chat").addEventListener("click", () => {
  $("chat-drawer").classList.remove("hidden");
  loadChatHistory();
});
$("btn-manage-cats").addEventListener("click", () => {
  renderCategoryModalList();
  renderCatIconPicker();
  $("cat-modal").classList.remove("hidden");
});

let newCatIcon = WB_CATEGORY_ICON_CHOICES[0];

function renderCatIconPicker() {
  const wrap = $("cat-icon-picker");
  if (!wrap) return;
  wrap.innerHTML = WB_CATEGORY_ICON_CHOICES.map((name) => {
    const active = name === newCatIcon;
    return `<button type="button" class="cat-icon-choice${active ? " active" : ""}" role="radio" aria-checked="${active}" data-cat-icon="${name}" title="${name}">${WB_ICON(name, "icon-sm")}</button>`;
  }).join("");
}

$("cat-icon-picker")?.addEventListener("click", (event) => {
  const btn = event.target.closest("[data-cat-icon]");
  if (!btn) return;
  newCatIcon = btn.dataset.catIcon;
  renderCatIconPicker();
});

$("btn-add-cat").addEventListener("click", async () => {
  const name = $("new-cat-name").value.trim();
  if (!name) return showToast("请输入分类名称", "warn");
  await withButtonBusy($("btn-add-cat"), "创建中…", async () => {
    try {
      const res = await apiPost("/api/categories/upsert", { action: "create", name, icon: newCatIcon });
      $("new-cat-name").value = "";
      newCatIcon = WB_CATEGORY_ICON_CHOICES[0];
      renderCatIconPicker();
      if (STATE.overview && res.categories) STATE.overview.categories = res.categories;
      markLocalSyncing({ drive: true });
      rerenderBoardAndTimeline();
      renderCategoryModalList();
      startSyncStatusPolling();
      showToast(`已新增分类：${name}`, "success");
    } catch (err) {
      showToast(err.message, "error");
    }
  });
});

$("btn-quick-progress").addEventListener("click", async () => {
  const pid = STATE.selectedProjectId;
  const text = $("quick-progress-input").value.trim();
  if (!text) return showToast("请输入进展内容", "warn");
  if (!pid || !STATE.overview) return;
  const p = (STATE.overview.projects || []).find((x) => x.id === pid);
  if (!p) return;

  const prevProjects = cloneJson(STATE.overview.projects || []);
  const optimisticLine = `${formatNowStamp()} ${text}`;
  p.completed = p.completed || [];
  p.completed.push(optimisticLine);
  $("quick-progress-input").value = "";
  $("completed-count").textContent = p.completed.length;
  $("detail-completed").innerHTML = p.completed.map((c) => `<li>${escapeHtml(c)}</li>`).join("") || "<li>暂无记录</li>";
  markLocalSyncing({ drive: true, source: Boolean(p.linked_source && !p.linked_source.local) });
  rerenderBoardAndTimeline();

  await withButtonBusy($("btn-quick-progress"), "记录中…", async () => {
    try {
      const res = await apiPost("/api/projects/upsert", {
        action: "update",
        id: pid,
        add_progress: text,
      });
      if (res.project) {
        upsertLocalProject(res.project);
        const comp = res.project.completed || [];
        $("completed-count").textContent = comp.length;
        $("detail-completed").innerHTML = comp.map((c) => `<li>${escapeHtml(c)}</li>`).join("") || "<li>暂无记录</li>";
      }
      rerenderBoardAndTimeline();
      startSyncStatusPolling();
      showToast(driveSyncOn() ? "已记录进展并同步" : "进展已保存", "success");
    } catch (err) {
      STATE.overview.projects = prevProjects;
      $("quick-progress-input").value = text;
      const oldCard = STATE.overview.projects.find((x) => x.id === pid);
      const comp = oldCard?.completed || [];
      $("completed-count").textContent = comp.length;
      $("detail-completed").innerHTML = comp.map((c) => `<li>${escapeHtml(c)}</li>`).join("") || "<li>暂无记录</li>";
      rerenderBoardAndTimeline();
      showToast(`记录失败：${err.message}`, "error");
    }
  });
});

$("quick-progress-input").addEventListener("keydown", (ev) => {
  if (ev.key === "Enter") {
    ev.preventDefault();
    $("btn-quick-progress").click();
  }
});

$("btn-save-project").addEventListener("click", async () => {
  try {
    await saveProjectEdits($("quick-progress-input").value.trim(), $("btn-save-project"));
  } catch {
    // toast shown inside saveProjectEdits
  }
});

$("btn-toggle-done-project").addEventListener("click", () => {
  const pid = STATE.selectedProjectId;
  if (!pid || !STATE.overview) return;
  const p = (STATE.overview.projects || []).find((x) => x.id === pid);
  if (!p) return;
  const isDoneOrArchived = p.status === "done" || p.status === "archived";
  const nextStatus = isDoneOrArchived ? "in_progress" : "done";
  const msg = isDoneOrArchived ? `已恢复「${p.name}」为进行中` : `已完成「${p.name}」`;
  changeCardStatusOptimistic(pid, nextStatus, msg, $("btn-toggle-done-project"));
});

$("btn-delete-project").addEventListener("click", async () => {
  const pid = STATE.selectedProjectId;
  if (!pid) return;
  const p = (STATE.overview?.projects || []).find((x) => x.id === pid);
  await deleteProjectCard(pid, p?.name || pid);
});

$("btn-gen-prompt").addEventListener("click", async () => {
  if (!STATE.selectedAgents.length) return showToast("请先勾选至少 1 个 Agent", "warn");
  const btn = $("btn-gen-prompt");
  await withButtonBusy(btn, "生成中…", async () => {
    try {
      const checkedAtts = Array.from(document.querySelectorAll("#detail-attachments input[type='checkbox']:checked"))
        .map((el) => el.dataset.attRef)
        .filter(Boolean);
      const res = await apiPost("/api/llm/generate-prompt", {
        project_id: STATE.selectedProjectId,
        agents: STATE.selectedAgents,
        lead_agent: STATE.selectedAgents.length > 1 ? $("dispatch-lead").value : STATE.selectedAgents[0],
        channel: $("dispatch-channel").value,
        objective: $("dispatch-objective").value,
        online: Boolean($("dispatch-online-opt")?.checked),
        attachments: checkedAtts,
        selected_node_ids: [...(STATE.dispatchSelectedNodeIds || [])],
        plan_mode: Boolean($("dispatch-plan-mode")?.checked),
      });
      $("dispatch-prompt-text").value = res.prompt || "";
      autoResizeTextarea($("dispatch-prompt-text"));
      renderSendOrcaButton();
      const modelLabel = res.model_used || (res.mode === "gemini_cli" ? "Gemini" : "本地标准模板");
      const meta = res.mode === "gemini_cli"
        ? `${modelLabel} 生成 · 匹配技能: ${(res.matched_skills || []).join(", ") || "无"}`
        : "已按事务画像与选定附件拼装提示词";
      $("gen-prompt-meta").textContent = res.scoped ? "\u4e25\u683c\u9650\u5b9a " + (res.scoped_node_ids?.length || 0) + " \u6b65 \u00b7 " + meta : meta;
      saveCurrentDispatchDraft(STATE.selectedProjectId, {
        lastGeneratedPrompt: res.prompt || "",
        lastSelectedSkills: res.matched_skills || [],
        lastGeneratedNodeIds: res.scoped_node_ids || [],
      });
    } catch (err) {
      showToast(`生成失败：${err.message}`, "error");
    }
  });
});

async function loadProjectDispatchHistory(pid) {
  const listEl = $("dispatch-history-list");
  const countEl = $("dispatch-history-count");
  if (!pid || !listEl) return;
  try {
    const res = await apiGet(`/api/dispatch/history?project_id=${encodeURIComponent(pid)}`);
    const items = res.items || [];
    countEl.textContent = items.length;
    if (!items.length) {
      listEl.innerHTML = `<p class="meta-text">暂无派单沉淀记录</p>`;
      return;
    }
    listEl.innerHTML = items.map((it) => `
      <div class="dispatch-history-item">
        <div>
          <strong>${escapeHtml((it.timestamp || "").slice(5, 16).replace("T", " "))}</strong>
          · ${escapeHtml(it.channel || "")}${it.group_name ? ` · ${escapeHtml(it.group_name)}` : ""}
          · ${escapeHtml((it.agents || []).join(", "))}
          ${it.user_edited ? `<span class="code-tag" style="margin-left:4px;">已微调</span>` : ""}
        </div>
        <details style="margin-top:4px;">
          <summary class="meta-text" style="cursor:pointer;">查看发出终稿</summary>
          <pre>${escapeHtml(it.final_prompt || "")}</pre>
        </details>
        ${it.channel === "local_cli" || (it.channel === "orca" && it.group_id) ? `
          <button class="btn" type="button" data-orca-dispatch="${escapeHtml(it.id)}" data-channel="${escapeHtml(it.channel)}">${it.channel === "local_cli" ? "读取 CLI 状态" : "读取 Orca 会话"}</button>
          <div class="orca-dispatch-result"></div>
        ` : ""}
      </div>
    `).join("");
    listEl.querySelectorAll("[data-orca-dispatch]").forEach((btn) => {
      btn.addEventListener("click", () => loadOrcaDispatchResult(pid, btn));
    });
  } catch {
    countEl.textContent = "0";
  }
}

async function loadOrcaDispatchResult(pid, btn) {
  const box = btn.nextElementSibling;
  const source = btn.dataset.channel === "local_cli" ? "本机 CLI" : "Orca";
  const query = new URLSearchParams({ project_id: pid, dispatch_id: btn.dataset.orcaDispatch });
  await withButtonBusy(btn, "读取中…", async () => {
    try {
      const res = await apiGet(`/api/dispatch/status?${query}`);
      const states = { working: "运行中", running: "运行中", blocked: "受阻", waiting: "等待输入", done: "本轮结束", failed: "失败", unknown: "未知" };
      const terminals = { running: "终端运行中", exited: "终端已退出", unknown: "终端状态未知" };
      const info = [states[res.state] || res.state, terminals[res.terminal_status], res.warning].filter(Boolean);
      box.innerHTML = `
        <p class="meta-text">${escapeHtml(info.join(" · "))}</p>
        ${res.output ? `<pre tabindex="0" aria-label="${source} 输出">${escapeHtml(res.output)}</pre>` : ""}
        <form>
          <label>回填进展<textarea rows="3" placeholder="核对会话输出后填写本次进展" required></textarea></label>
          <button class="btn" type="submit">追加到卡片</button>
        </form>`;
      const form = box.querySelector("form");
      const receipt = res.parsed_receipt || {};
      const field = form.querySelector("textarea");
      field.value = [
        ["本次进展", receipt.progress],
        ["下一步", receipt.next_action],
        ["卡点", receipt.blocker],
        ["产出正文", receipt.output_body],
      ].filter(([, value]) => value).map(([label, value]) => `${label}：${value}`).join("\n");
      form.addEventListener("submit", async (event) => {
        event.preventDefault();
        const progress = field.value.trim();
        if (!progress) return;
        const submit = form.querySelector("button");
        await withButtonBusy(submit, "追加中…", async () => {
          try {
            const up = await apiPost("/api/projects/upsert", {
              action: "update",
              actor: "agent",
              id: pid,
              add_progress: `${source} ${btn.dataset.orcaDispatch}：${progress}`,
            });
            field.value = "";
            if (up.project) upsertLocalProject(up.project);
            rerenderBoardAndTimeline();
            startSyncStatusPolling();
            showToast("已追加到卡片进展", "success");
            if (STATE.selectedProjectId === pid) {
              const items = STATE.overview?.projects.find((project) => project.id === pid)?.completed || [];
              $("completed-count").textContent = items.length;
              $("detail-completed").innerHTML = items.map((item) => `<li>${escapeHtml(item)}</li>`).join("") || "<li>暂无记录</li>";
            }
          } catch (err) {
            showToast(`回填失败：${err.message}`, "error");
          }
        });
      });
    } catch (err) {
      box.textContent = `读取${source}状态失败：${err.message}`;
    }
  });
}


$("btn-send-orca").addEventListener("click", async () => {
  const reason = sendOrcaDisabledReason();
  if (reason) return showToast(reason, "warn");
  const localCli = $("dispatch-channel").value === "local_cli";
  const prompt = $("dispatch-prompt-text").value.trim();
  const { target } = localCli ? resolveLocalCliTarget() : resolveOrcaTarget();
  const pid = STATE.selectedProjectId;
  const draft = STATE.dispatchDrafts[pid] || {};
  const checkedAtts = Array.from(document.querySelectorAll("#detail-attachments input[type='checkbox']:checked"))
    .map((el) => el.dataset.attRef)
    .filter(Boolean);
  const wsDir = ($("edit-workspace-dir")?.value || "").trim();
  const btn = $("btn-send-orca");
  await withButtonBusy(btn, localCli ? "正在启动本机 CLI…" : "正在拉起 Orca…", async () => {
    try {
      const res = await apiPost(localCli ? "/api/dispatch/send" : "/api/dispatch/orca", {
        project_id: pid,
        workspace_dir: wsDir,
        agents: [target],
        lead_agent: target,
        ...(localCli ? { channel: "local_cli" } : {
          model: selectedOrcaModelFor(target),
          effort: selectedOrcaEffortFor(target),
        }),
        selected_skills: draft.lastSelectedSkills || [],
        attachments: checkedAtts,
        generated_prompt: draft.lastGeneratedPrompt || "",
        prompt,
        selected_node_ids: [...(STATE.dispatchSelectedNodeIds || [])],
        selected_node_texts: ACTION_CANVAS?.getGraph().nodes.filter(n => STATE.dispatchSelectedNodeIds.includes(n.id)).map(n => n.text) || [],
      });
      if (localCli) {
        showToast(`已提交本机 CLI 派单 · ${res.agent} · ${res.dispatch_id}`, "success");
      } else {
        const modeLabel = res.workspace_mode === "git" ? "Git 仓库" : "原生普通目录";
        const modelLabel = res.model ? ` · ${res.model}${res.effort ? " · " + res.effort : ""}` : "";
        showToast(`已通过 Orca 拉起 ${res.agent} · ${modeLabel}${modelLabel} · ${res.dispatch_id}`, "success");
      }
      if (STATE.selectedProjectId === pid) await loadProjectDispatchHistory(pid);
    } catch (err) {
      showToast(`${localCli ? "本机 CLI" : "Orca"} 派单失败：${err.message}`, "error");
    }
  });
  renderSendOrcaButton();
});

$("btn-handoff-save").addEventListener("click", async () => {
  const pid = STATE.selectedProjectId;
  const field = $("handoff-paste-input");
  const content = field.value.trim();
  if (!pid || !content) return showToast("请先粘贴回执或总结正文", "warn");
  const agent = STATE.dispatchLead || STATE.selectedAgents[0] || "External";
  await withButtonBusy($("btn-handoff-save"), "保存中…", async () => {
    try {
      await apiPost("/api/handoff/save", {
        project_id: pid,
        agent,
        content,
        append_progress: true,
      });
      if (STATE.selectedProjectId === pid && field.value.trim() === content) field.value = "";
      await loadOverview(false, { localOnly: true });
      if (STATE.selectedProjectId === pid) openProjectDrawer(pid, "progress");
      showToast("已保存回执并追加卡片进展", "success");
    } catch (err) {
      showToast(`回填失败：${err.message}`, "error");
    }
  });
});

function dispatchHistoryPayload(text, source) {
  const pid = STATE.selectedProjectId;
  const draft = STATE.dispatchDrafts[pid] || {};
  const ch = $("dispatch-channel").value;
  const checkedAtts = Array.from(document.querySelectorAll("#detail-attachments input[type='checkbox']:checked"))
    .map((el) => el.dataset.attRef)
    .filter(Boolean);
  return {
      project_id: pid,
      channel: ch,
      agents: STATE.selectedAgents,
      lead_agent: STATE.selectedAgents.length > 1 ? $("dispatch-lead").value : (STATE.selectedAgents[0] || ""),
      selected_skills: draft.lastSelectedSkills || [],
      attachments: checkedAtts,
      generated_prompt: draft.lastGeneratedPrompt || "",
      final_prompt: text,
      source,
      selected_node_ids: [...(STATE.dispatchSelectedNodeIds || [])],
      selected_node_texts: ACTION_CANVAS?.getGraph().nodes.filter(n => STATE.dispatchSelectedNodeIds.includes(n.id)).map(n => n.text) || [],
  };
}

export async function submitDispatch(url, extra) {
  const text = $("dispatch-prompt-text").value.trim();
  if (!text) throw new Error("提示词为空");
  const payload = dispatchHistoryPayload(text, "send");
  const result = await apiPost(url, { ...payload, ...extra, prompt: text });
  loadProjectDispatchHistory(payload.project_id);
  return result;
}

$("btn-copy-prompt").addEventListener("click", async () => {
  const text = $("dispatch-prompt-text").value;
  if (!text) return showToast("提示词为空", "warn");
  await navigator.clipboard.writeText(text);
  const payload = dispatchHistoryPayload(text, "copy_pack");
  try {
    await apiPost("/api/dispatch/log", payload);
    loadProjectDispatchHistory(payload.project_id);
    showToast("已复制并保存派单记录", "success");
  } catch {
    showToast("已复制到剪贴板", "success");
  }
});

// Left timeline source detail modal
for (const slot of $("source-detail-modal").querySelectorAll("[data-source-icon]")) {
  slot.innerHTML = WB_ICON(slot.dataset.sourceIcon,
    slot.closest("#src-title-trigger") ? "icon-source-title" : "icon-sm");
}

const sourceTitleTrigger = $("src-title-trigger");
const sourceTitleEditor = $("src-title-editor");

function beginSourceTitleEdit() {
  sourceTitleTrigger.classList.add("hidden");
  sourceTitleEditor.classList.remove("hidden");
  sourceTitleEditor.focus();
  sourceTitleEditor.select();
}

function finishSourceTitleEdit(commit) {
  if (sourceTitleEditor.classList.contains("hidden")) return;
  const title = $("src-title-text");
  if (commit && sourceTitleEditor.value.trim()) title.textContent = sourceTitleEditor.value.trim();
  sourceTitleEditor.value = title.textContent;
  sourceTitleEditor.classList.add("hidden");
  sourceTitleTrigger.classList.remove("hidden");
}

sourceTitleTrigger.addEventListener("dblclick", beginSourceTitleEdit);
sourceTitleTrigger.addEventListener("click", (event) => {
  if (event.detail === 0) beginSourceTitleEdit();
});
sourceTitleEditor.addEventListener("blur", () => finishSourceTitleEdit(true));
sourceTitleEditor.addEventListener("keydown", (event) => {
  if (event.isComposing || !["Enter", "Escape"].includes(event.key)) return;
  event.preventDefault();
  event.stopPropagation();
  finishSourceTitleEdit(event.key === "Enter");
  sourceTitleTrigger.focus();
});

function updateSourceTimeRows(isAllDay) {
  $("src-allday-row").classList.toggle("hidden", !isAllDay);
  $("src-timed-row").classList.toggle("hidden", isAllDay);
}

$("src-edit-allday").addEventListener("change", (ev) => {
  const checked = ev.target.checked;
  if (checked) {
    const startVal = $("src-edit-start-dt").value;
    if (startVal && !$("src-edit-allday-date").value) {
      $("src-edit-allday-date").value = isoToDateInput(startVal);
    }
  } else {
    const dayVal = $("src-edit-allday-date").value;
    if (dayVal && !$("src-edit-start-dt").value) {
      $("src-edit-start-dt").value = `${dayVal}T09:00`;
      $("src-edit-end-dt").value = `${dayVal}T10:00`;
    }
  }
  updateSourceTimeRows(checked);
});

function splitSourceNotes(notes) {
  const source = String(notes || "").replace(/\r\n?/g, "\n");
  const markers = [...source.matchAll(/^[^\S\n]*(?:\[(背景|目标|进展|卡点)\]|(本地文件路径[:：]))/gm)];
  const background = [source.slice(0, markers[0]?.index ?? source.length).trim()];
  const goal = [];
  const preserved = [];
  markers.forEach((marker, index) => {
    const end = markers[index + 1]?.index ?? source.length;
    const value = source.slice(marker.index + marker[0].length, end).trim();
    if (marker[1] === "背景") background.push(value);
    else if (marker[1] === "目标") goal.push(value);
    else preserved.push(source.slice(marker.index, end).trimEnd());
  });
  return {
    background: background.filter(Boolean).join("\n"),
    goal: goal.filter(Boolean).join("\n"),
    preserved,
  };
}

function sourceNotesForSave() {
  const { preserved } = splitSourceNotes($("src-edit-notes").value);
  // Treat pasted section markers as formatting so they cannot change the protected sections.
  const field = (id) => $(id).value.replace(/^[^\S\n]*(?:\[(?:背景|目标|进展|卡点)\]|本地文件路径[:：])[^\S\n]*/gm, "").trim();
  return [
    ("[背景] " + field("src-edit-background")).trimEnd(),
    ("[目标] " + field("src-edit-goal")).trimEnd(),
    ...preserved,
  ].join("\n");
}

function openSourceDetailModal(item) {
  STATE.selectedSourceItem = item;
  const isEvent = item.kind === "event";
  $("src-detail-kind").textContent = item.local ? "本地日程" :
    (isEvent ? `Google 日历 · ${item.cal_name || ""}` : `Google Tasks · ${item.list_title || ""}`);
  sourceTitleEditor.classList.add("hidden");
  sourceTitleTrigger.classList.remove("hidden");
  sourceTitleEditor.value = $("src-title-text").textContent = item.summary || "未命名日程";
  const categories = STATE.overview?.categories || [];
  const card = STATE.overview?.projects?.find((project) => project.id === item.bound_project_id);
  const category = $("src-edit-category");
  category.innerHTML = `<option value="">${item.local || card ? "未分类" : "上板后可选择分类"}</option>` + categories
    .map(({id, name}) => `<option value="${escapeHtml(id)}">${escapeHtml(name)}</option>`).join("");
  const assignedCategory = card?.category || item.category || "";
  category.value = categories.some(({id}) => id === assignedCategory) ? assignedCategory : "";
  category.disabled = !item.local && !card;
  category.options[0].disabled = Boolean(card);
  $("src-task-time-wrap").classList.toggle("hidden", isEvent);
  $("src-event-time-wrap").classList.toggle("hidden", !isEvent);
  $("src-loc-wrap").classList.toggle("hidden", !isEvent);

  if (isEvent) {
    const rawStart = item.raw_start || item.sort_ts || item.date || "";
    const rawEnd = item.raw_end || item.end_at || "";
    const isAllDay = item.all_day ?? /^\d{4}-\d{2}-\d{2}$/.test(rawStart.trim());
    $("src-edit-allday").checked = isAllDay;
    updateSourceTimeRows(isAllDay);
    if (isAllDay) {
      const day = isoToDateInput(rawStart);
      $("src-edit-allday-date").value = day;
      $("src-edit-start-dt").value = day ? day + "T09:00" : "";
      $("src-edit-end-dt").value = day ? day + "T10:00" : "";
    } else {
      const startLocal = isoToLocalDatetimeInput(rawStart);
      let endLocal = isoToLocalDatetimeInput(rawEnd);
      if (!endLocal && startLocal) {
        endLocal = addHoursToLocalDatetimeInput(startLocal, 1);
      }
      $("src-edit-start-dt").value = startLocal;
      $("src-edit-end-dt").value = endLocal;
      $("src-edit-allday-date").value = isoToDateInput(rawStart || item.date || "");
    }
  } else {
    $("src-edit-due-date").value = isoToDateInput(item.due_date || item.due_at || "");
  }

  $("src-edit-location").value = item.location || "";
  const notes = (isEvent ? item.description ?? item.notes : item.notes ?? item.description) || "";
  const { background, goal } = splitSourceNotes(notes);
  $("src-edit-notes").value = notes;
  $("src-edit-background").value = background;
  $("src-edit-goal").value = goal;
  $("btn-src-save").textContent = !item.local && googleServiceConnected(item.kind)
    ? "保存修改到 Google" : "保存修改";
  $("btn-src-complete").classList.toggle("hidden", isEvent);
  $("btn-src-retry-sync").classList.toggle("hidden",
    !item.local || !item.google_retryable || !googleServiceConnected(item.kind));
  $("btn-src-board").querySelector("span").textContent = item.bound_project_id ? "打开已绑定卡片" : "上板";
  $("source-detail-modal").classList.remove("hidden");
  $("source-detail-modal").querySelector(".source-detail-layout").scrollTop = 0;
}

$("btn-src-retry-sync").addEventListener("click", async () => {
  const item = STATE.selectedSourceItem;
  if (!item?.local || !item.google_retryable) return;
  await withButtonBusy($("btn-src-retry-sync"), "同步中…", async () => {
    try {
      const result = await apiPost("/api/schedules/create", {retry_local_id: item.id});
      if (result.google) {
        $("source-detail-modal").classList.add("hidden");
        showToast("已同步到 Google", "success");
      } else {
        $("btn-src-retry-sync").classList.toggle("hidden", !result.retryable);
        showToast(result.warning, "error");
      }
      await loadOverview();
    } catch (error) {
      showToast(error.message, "error");
    }
  });
});

$("btn-src-delete").addEventListener("click", async () => {
  const item = STATE.selectedSourceItem;
  if (!item) return;
  const title = item.summary || "未命名日程";
  const confirmText = item.local
    ? `确认从工作台删除「${title}」？`
    : `确认从工作台和 Google 删除「${title}」？此操作无法撤销。`;
  if (!window.confirm(confirmText)) return;
  await withButtonBusy($("btn-src-delete"), "删除", async () => {
    try {
      await apiPost("/api/source/delete", {
        kind: item.kind,
        item_id: item.id,
        container_id: item.kind === "event" ? item.cal_id : item.list_id,
        local: item.local === true,
        bound_project_id: item.bound_project_id || "",
      });
      $("source-detail-modal").classList.add("hidden");
      await loadOverview(false, { localOnly: true });
    } catch (error) {
      showToast(error.message, "error");
    }
  });
});

$("btn-src-save").addEventListener("click", async () => {
  const item = STATE.selectedSourceItem;
  if (!item) return;
  const btn = $("btn-src-save");
  await withButtonBusy(btn, "保存中…", async () => {
    try {
      finishSourceTitleEdit(true);
      const payload = {
        kind: item.kind,
        item_id: item.id,
        container_id: item.kind === "event" ? item.cal_id : item.list_id,
        title: $("src-title-text").textContent,
        notes: sourceNotesForSave(),
      };
      if (!$("src-edit-category").disabled) payload.category = $("src-edit-category").value;
      if (item.kind === "event") {
        if ($("src-edit-allday").checked) {
          const dayStr = $("src-edit-allday-date").value.trim();
          if (dayStr) {
            payload.start_at = dayStr;
            const start = item.raw_start || item.sort_ts || item.date || "";
            const end = item.raw_end || item.end_at || "";
            const dateOnly = /^\d{4}-\d{2}-\d{2}$/;
            const days = dateOnly.test(start) && dateOnly.test(end)
              ? Math.max(1, (Date.parse(end) - Date.parse(start)) / 86400000) : 1;
            payload.end_at = nextDateStr(dayStr, days);
          }
        } else {
          const startLocal = $("src-edit-start-dt").value.trim();
          let endLocal = $("src-edit-end-dt").value.trim();
          if (startLocal) {
            payload.start_at = startLocal;
            if (!endLocal || endLocal <= startLocal) {
              endLocal = addHoursToLocalDatetimeInput(startLocal, 1);
            }
            payload.end_at = endLocal;
            const rawStart = item.raw_start || item.sort_ts;
            const rawEnd = item.raw_end || item.end_at;
            if (rawStart?.includes("T") && isoToLocalDatetimeInput(rawStart) === startLocal) payload.start_at = rawStart;
            if (rawEnd?.includes("T") && isoToLocalDatetimeInput(rawEnd) === endLocal) payload.end_at = rawEnd;
          }
        }
        payload.location = $("src-edit-location").value.trim();
      } else {
        const dueStr = $("src-edit-due-date").value.trim();
        payload.due_at = dueStr;
      }
      if (item.local && (!payload.title || !(payload.start_at || payload.due_at))) {
        showToast("请填写事项名称和日期", "warn");
        return;
      }
      const res = item.local
        ? await apiPost("/api/local-schedules/upsert", {
          action: "update", id: item.id, name: payload.title, notes: payload.notes,
          category: payload.category, bound_project_id: item.bound_project_id,
          start_at: payload.start_at || payload.due_at, end_at: payload.end_at, location: payload.location,
        })
        : await apiPost("/api/source/update", payload);
      for (const up of res.updated_projects || []) upsertLocalProject(up);
      $("source-detail-modal").classList.add("hidden");
      showToast(item.local ? "日程已保存" : "修改已同步到 Google", "success");
      await loadOverview(false, { localOnly: true });
    } catch (err) {
      showToast(`保存失败：${err.message}`, "error");
    }
  });
});

$("btn-src-complete").addEventListener("click", async () => {
  const item = STATE.selectedSourceItem;
  if (!item || item.kind !== "task") return;
  await withButtonBusy($("btn-src-complete"), "完成中…", async () => {
    $("source-detail-modal").classList.add("hidden");
    await completeTaskOptimistic(item);
  });
});

$("btn-src-board").addEventListener("click", async () => {
  const item = STATE.selectedSourceItem;
  if (!item) return;
  $("source-detail-modal").classList.add("hidden");
  if (item.bound_project_id) {
    openProjectDrawer(item.bound_project_id, "progress");
  } else {
    await sendSourceToBoard(item);
  }
});

$("paste-source-text").addEventListener("keydown", (ev) => {
  if ((ev.ctrlKey || ev.metaKey) && ev.key === "Enter") {
    ev.preventDefault();
    $("btn-run-paste-parse").click();
  }
});

$("btn-run-paste-parse").addEventListener("click", async () => {
  const text = $("paste-source-text").value.trim();
  const errBox = $("paste-error-msg");
  const showPasteErr = (msg) => {
    if (errBox) {
      errBox.textContent = msg;
      errBox.classList.remove("hidden");
    }
    showToast(msg, "error");
  };
  if (errBox) {
    errBox.textContent = "";
    errBox.classList.add("hidden");
  }
  if (!text) return showPasteErr("请先粘贴或输入文字内容");
  const btn = $("btn-run-paste-parse");
  await withButtonBusy(btn, "AI 识别中…", async () => {
    const session = ++importSession;
    try {
      const res = await apiPost("/api/llm/parse-text-proposals", { text });
      if (res.ok && Array.isArray(res.proposals) && res.proposals.length > 0) {
        showImportProposals(res.proposals, `从粘贴文本识别出 ${res.proposals.length} 张候选卡片。`, session);
      } else if (res.ok) {
        showPasteErr("未从粘贴内容中识别出可建立的任务或活动，请补充时间或动作描述后重试。");
      } else {
        showPasteErr(`识别失败：${res.error || "LLM 暂不可用"}`);
      }
    } catch (err) {
      showPasteErr(`识别出错：${err.message}`);
    }
  });
});

// 工作台AI助手：多轮会话由服务端持久化到 DATA_DIR/01_state/chat_history.json，按当前 Profile 隔离。
const CHAT_HISTORY_TURNS = 30;
const CHAT_HISTORY_CHARS = 4000;
let chatSessionHistory = [];

function pushChatTurn(role, content) {
  const text = String(content ?? "").trim().slice(0, CHAT_HISTORY_CHARS);
  if (!text) return;
  chatSessionHistory.push({ role, content: text });
  if (chatSessionHistory.length > CHAT_HISTORY_TURNS) {
    chatSessionHistory = chatSessionHistory.slice(-CHAT_HISTORY_TURNS);
  }
}

function renderChatHistoryMessages(messages) {
  const hist = $("chat-history");
  if (!hist) return;
  hist.replaceChildren();
  chatSessionHistory = [];
  for (const item of Array.isArray(messages) ? messages : []) {
    if (!item || !item.content) continue;
    pushChatTurn(item.role, item.content);
    const el = document.createElement("div");
    el.className = item.role === "user" ? "chat-msg chat-user" : "chat-msg chat-ai";
    if (item.role === "user") el.textContent = item.content;
    else el.innerHTML = renderSimpleMarkdown(item.content);
    hist.appendChild(el);
  }
  hist.scrollTop = hist.scrollHeight;
}

function updateChatStatusNote(res) {
  const note = $("chat-status-note");
  if (!note) return;
  const st = res?.last_llm_status;
  const errText = res?.error || (st && st.ok === false ? st.error : "");
  if (errText) {
    note.textContent = `最近模型状态：${errText}`;
    note.classList.remove("hidden");
  } else {
    note.textContent = "";
    note.classList.add("hidden");
  }
  if (res?.model_label && $("chat-model-label")) {
    $("chat-model-label").textContent = res.model_label;
  }
}

async function loadChatHistory() {
  try {
    const res = await apiGet("/api/llm/chat/history");
    renderChatHistoryMessages(res.messages || []);
    updateChatStatusNote(res);
  } catch {
    // 忽略初始化读取失败，保持当前会话可用
  }
}

async function sendChatMessage() {
  if ($("btn-send-chat").disabled) return;
  const input = $("chat-input");
  const msg = input.value.trim();
  if (!msg) return;
  const hist = $("chat-history");
  const history = chatSessionHistory.map((entry) => ({ ...entry }));
  input.value = "";
  const userEl = document.createElement("div");
  userEl.className = "chat-msg chat-user";
  userEl.textContent = msg;
  hist.appendChild(userEl);
  const thinking = document.createElement("div");
  thinking.className = "chat-msg chat-ai";
  thinking.innerHTML = renderSimpleMarkdown("思考中…");
  hist.appendChild(thinking);
  hist.scrollTop = hist.scrollHeight;
  pushChatTurn("user", msg);
  await withButtonBusy($("btn-send-chat"), "发送中…", async () => {
    try {
      const res = await apiPost("/api/llm/chat", { message: msg, history });
      const reply = res.reply || res.error || "无响应";
      thinking.innerHTML = renderSimpleMarkdown(res.ok === false && res.error ? `调用失败：${res.error}` : reply);
      updateChatStatusNote(res);
      if (res.ok !== false) pushChatTurn("assistant", reply);
    } catch (err) {
      thinking.innerHTML = renderSimpleMarkdown(`出错：${err.message}`);
    }
  });
  hist.scrollTop = hist.scrollHeight;
}

$("btn-chat-clear")?.addEventListener("click", async () => {
  try {
    await apiPost("/api/llm/chat/clear", {});
    renderChatHistoryMessages([]);
    showToast("已清空对话记录", "success");
  } catch (err) {
    showToast(`清空失败：${err.message}`, "error");
  }
});

$("btn-chat-memory")?.addEventListener("click", async () => {
  const panel = $("chat-memory-panel");
  if (!panel) return;
  const willShow = panel.classList.contains("hidden");
  panel.classList.toggle("hidden", !willShow);
  if (willShow) {
    $("chat-memory-status").textContent = "读取中…";
    try {
      const res = await apiGet("/api/memory");
      $("chat-memory-text").value = res.content || "";
      $("chat-memory-status").textContent = "";
    } catch (err) {
      $("chat-memory-status").textContent = `读取失败：${err.message}`;
    }
  }
});

$("btn-save-memory")?.addEventListener("click", async () => {
  const btn = $("btn-save-memory");
  await withButtonBusy(btn, "保存中…", async () => {
    try {
      await apiPost("/api/memory", { content: $("chat-memory-text").value });
      $("chat-memory-status").textContent = "已保存";
      showToast("用户记忆已保存", "success");
    } catch (err) {
      $("chat-memory-status").textContent = err.message;
      showToast(`保存失败：${err.message}`, "error");
    }
  });
});

$("btn-send-chat").addEventListener("click", sendChatMessage);
$("chat-input").addEventListener("keydown", (ev) => {
  if ((ev.ctrlKey || ev.metaKey) && ev.key === "Enter") {
    ev.preventDefault();
    sendChatMessage();
  }
});

async function refreshChatModelLabel() {
  const label = $("chat-model-label");
  if (!label) return;
  try {
    const endpoint = document.body.dataset.profile === "private" ? "/api/settings" : "/api/setup";
    const setup = await (await fetch(endpoint)).json();
    const settings = setup.settings || {};
    const provider = settings.builtin_provider || settings.provider;
    if (setup.model_label) {
      label.textContent = setup.model_label;
    } else if (provider && setup.keys?.includes(provider)) {
      label.textContent = settings.builtin_model ? `${provider} · ${settings.builtin_model}` : provider;
    } else {
      label.textContent = "未配置主力模型";
    }
  } catch {
    label.textContent = "未配置主力模型";
  }
}

// 深链：用查询参数直接打开某块界面（?card=、?tab=、?drawer=）。
// 只读参数，不写入任何状态；参数非法（卡片编号不存在、抽屉名不认识）时安静地什么都不做。
let deepLinksApplied = false;
function applyDeepLinksOnce() {
  if (deepLinksApplied) return;
  deepLinksApplied = true;
  const params = new URLSearchParams(location.search);
  const card = params.get("card");
  const drawer = params.get("drawer");
  if (card) {
    const p = (STATE.overview?.projects || []).find((x) => x.id === card);
    if (p) {
      openProjectDrawer(card, params.get("tab") === "dispatch" ? "dispatch" : "progress");
      return;
    }
  }
  if (drawer === "brief") {
    $("brief-drawer").classList.remove("hidden");
  } else if (drawer === "chat") {
    $("chat-drawer").classList.remove("hidden");
    loadChatHistory();
  } else if (drawer === "import") {
    $("import-modal").classList.remove("hidden");
  }
}

// Boot: instant local cache paint -> background-safe server hydration
if (!hydrateFromLocalCache()) {
  renderInitialSkeletons();
}
loadOverview(false).then(applyDeepLinksOnce).catch(() => {});
startBackgroundRefresh();
refreshChatModelLabel();
loadChatHistory();
document.addEventListener("workbench:installation-changed", refreshChatModelLabel);
