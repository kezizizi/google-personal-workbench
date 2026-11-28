import { ActionCanvas } from "/action_canvas.js";
import { WB_ICON, WB_CAT_ICON } from "/icons.js";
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
  { key: "within_7d", label: "本周内（3–7天）", cls: "" },
  { key: "within_14d", label: "下周（8–14天）", cls: "" },
  { key: "no_due", label: "无截止日期 Tasks", cls: "" },
];

const OVERVIEW_CACHE_KEY = "workbench_overview_cache_v1";

let STATE = {
  overview: null,
  activeCat: "all",
  searchQuery: "",
  selectedProjectId: null,
  briefMode: "human",
  selectedAgents: ["ChatGPT"],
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
  ACTION_CANVAS.getAgents = () => STATE.overview?.agents || [];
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

function isoToLocalDatetimeInput(isoStr, fallbackTime = "09:00") {
  const s = String(isoStr || "").trim();
  if (!s) return "";
  if (/^\d{4}-\d{2}-\d{2}$/.test(s)) return `${s}T${fallbackTime}`;
  if (/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}$/.test(s)) return s;
  const d = new Date(s);
  if (Number.isNaN(d.getTime())) return "";
  return `${d.getFullYear()}-${pad2(d.getMonth() + 1)}-${pad2(d.getDate())}T${pad2(d.getHours())}:${pad2(d.getMinutes())}`;
}

function isoToDateInput(isoStr) {
  const s = String(isoStr || "").trim();
  if (!s) return "";
  if (/^\d{4}-\d{2}-\d{2}$/.test(s)) return s;
  const d = new Date(s);
  if (!Number.isNaN(d.getTime())) {
    return `${d.getFullYear()}-${pad2(d.getMonth() + 1)}-${pad2(d.getDate())}`;
  }
  const m = s.match(/^(\d{4}-\d{2}-\d{2})/);
  return m ? m[1] : "";
}

function localDatetimeInputToIso(val) {
  const s = String(val || "").trim();
  if (!s) return "";
  if (/^\d{4}-\d{2}-\d{2}$/.test(s)) return s;
  if (/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}$/.test(s)) return `${s}:00+08:00`;
  if (/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}$/.test(s)) return `${s}+08:00`;
  return s;
}

function addHoursToLocalDatetimeInput(val, hours = 1) {
  const norm = isoToLocalDatetimeInput(val);
  if (!norm) return "";
  const d = new Date(`${norm}:00+08:00`);
  if (Number.isNaN(d.getTime())) return norm;
  d.setTime(d.getTime() + hours * 3600 * 1000);
  return `${d.getFullYear()}-${pad2(d.getMonth() + 1)}-${pad2(d.getDate())}T${pad2(d.getHours())}:${pad2(d.getMinutes())}`;
}

function nextDateStr(dateStr) {
  const s = String(dateStr || "").trim();
  if (!/^\d{4}-\d{2}-\d{2}$/.test(s)) return s;
  const [y, m, d] = s.split("-").map(Number);
  const dt = new Date(Date.UTC(y, m - 1, d + 1));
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
    channel: $("dispatch-channel").value || "pachat",
    orcaAgentSettings: JSON.parse(JSON.stringify(orcaAgentSettings())),
    pachatGroup: $("dispatch-pachat-group").value || "",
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

function showToast(msg, type = "info", durationMs = null) {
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
  const res = await fetch(url, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  const data = await res.json();
  if (!res.ok) throw new Error(data.error || "请求失败");
  return data;
}

function getTodayStr() {
  const d = new Date();
  return `${d.getFullYear()}-${pad2(d.getMonth() + 1)}-${pad2(d.getDate())}`;
}

function formatNowStamp() {
  const d = new Date();
  return `${pad2(d.getMonth() + 1)}-${pad2(d.getDate())} ${pad2(d.getHours())}:${pad2(d.getMinutes())}`;
}

function bucketForDate(dateStr) {
  if (!dateStr) return "no_due";
  const today = getTodayStr();
  if (dateStr < today) return "overdue";
  if (dateStr === today) return "today";
  const diff = (new Date(dateStr + "T00:00:00") - new Date(today + "T00:00:00")) / 86400000;
  if (diff <= 2) return "next_48h";
  if (diff <= 7) return "within_7d";
  return "within_14d";
}

function saveLocalOverviewCache(ov) {
  if (!ov) return;
  const compact = {
    ...ov,
    human_brief: ov.human_brief ? { ...ov.human_brief, content: (ov.human_brief.content || "").slice(0, 12000) } : null,
    agent_brief: null,
    attachments: (ov.attachments || []).slice(0, 40).map((a) => ({ ...a, preview: "" })),
    skills: [],
  };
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
      boundMap.set(`${ls.kind}:${ls.item_id}`, p.id);
    }
  }
  for (const e of STATE.overview.calendar_events || []) {
    e.bound_project_id = boundMap.get(`event:${e.id || ""}`) || null;
  }
  for (const t of STATE.overview.tasks?.items || []) {
    t.bound_project_id = boundMap.get(`task:${t.id || ""}`) || null;
  }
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
  if (source && STATE.overview.drive_sync?.state !== "disabled") {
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
  if (item.kind === "event") {
    return {
      action: "create_from_source",
      kind: "event",
      item_id: item.id,
      container_id: item.cal_id,
      source_name: item.cal_name,
      summary: item.summary,
      due_at: item.sort_ts || `${item.date}T00:00:00+08:00`,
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
      const cardEl = document.querySelector(`[data-pid="${res.id}"]`);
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
  STATE.overview.tasks.items = (STATE.overview.tasks.items || []).filter((t) => t.id !== item.id);
  for (const p of STATE.overview.projects || []) {
    if (p.linked_source?.kind === "task" && p.linked_source?.item_id === item.id) {
      p.status = "done";
      p.linked_source.remote_completed = true;
      const msg = `${stamp} 已在左栏勾选完成 Google Task`;
      p.completed = p.completed || [];
      if (!p.completed.includes(msg)) p.completed.push(msg);
      if (STATE.selectedProjectId === p.id) closeProjectDrawer();
    }
  }
  markLocalSyncing({ drive: true });
  rerenderBoardAndTimeline();

  try {
    const res = await apiPost("/api/tasks/complete", { list_id: item.list_id, task_id: item.id });
    for (const up of res.updated_projects || []) {
      upsertLocalProject(up);
    }
    rerenderBoardAndTimeline();
    startSyncStatusPolling();
    showToast(`已完成：${item.summary}`, "success");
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
    STATE.overview.tasks.items = (STATE.overview.tasks?.items || []).filter((t) => t.id !== tid);
  }
  if (isCompleting && STATE.selectedProjectId === pid) {
    closeProjectDrawer();
  }
  markLocalSyncing({ drive: true, source: Boolean(target.linked_source) });
  rerenderBoardAndTimeline();

  return withButtonBusy(triggerBtn, "更新中…", async () => {
    try {
      const res = await apiPost("/api/projects/upsert", { action: "update", id: pid, status: newStatus });
      if (res.project) upsertLocalProject(res.project);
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
    chk.title = "勾选完成该 Google Task";
    chk.addEventListener("click", (ev) => {
      ev.stopPropagation();
      chk.disabled = true;
      completeTaskOptimistic(item, row);
    });
    row.appendChild(chk);
  } else {
    const dot = document.createElement("span");
    dot.className = "tl-dot";
    dot.style.background = item.color;
    row.appendChild(dot);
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
      <span class="tl-src-dot" style="background:${item.color}"></span>
      <span>${escapeHtml(timeTag)} · ${escapeHtml(srcTag)}</span>
    </div>
  `;
  row.appendChild(body);

  const act = document.createElement("div");
  act.className = "tl-action";
  if (item.bound_project_id) {
    act.innerHTML = `<span class="tl-bound-tag">已上板</span>`;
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
      const cardEl = document.querySelector(`[data-pid="${item.bound_project_id}"]`);
      if (cardEl) cardEl.scrollIntoView({ behavior: "smooth", block: "center" });
    } else {
      openSourceDetailModal(item);
    }
  });

  // 键盘也能选中，回车等同点击
  row.addEventListener("keydown", (ev) => {
    if (ev.key === "Enter" || ev.key === " ") {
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
  for (const e of events) groups[bucketForDate(e.date)].push(e);
  for (const t of tasks) groups[t.bucket || "no_due"].push(t);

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
      sum.textContent = `无截止日期 Tasks (${items.length})`;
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
  banner.innerHTML = `<div class="group-title" style="padding:0;margin-bottom:4px;"><span>AI 发现的无日程候选（${proposed.length}）</span></div>`;
  for (const p of proposed) {
    const row = document.createElement("div");
    row.className = "proposed-row";
    row.innerHTML = `
      <div>
        <strong>${escapeHtml(p.name)}</strong>
        <span class="meta-text"> · ${escapeHtml(p.provenance || "")}</span>
      </div>
      <div style="display:flex;gap:6px;">
        <button class="btn btn-primary btn-sm" data-accept="${p.id}">纳管</button>
        <button class="btn btn-ghost btn-sm" data-dismiss="${p.id}">忽略</button>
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
    btn.innerHTML = `${WB_ICON(WB_CAT_ICON[id] || "layers", "icon-sm")}<span>${escapeHtml(label)}</span>${countHtml}`;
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
  $("new-category").innerHTML = catOptions;
}

function formatDueBadge(dueAt) {
  if (!dueAt) return null;
  const datePart = dueAt.slice(0, 10);
  const timePart = dueAt.length > 10 && dueAt.includes("T") ? dueAt.slice(11, 16) : "";
  const label = timePart && timePart !== "00:00" ? `${datePart.slice(5)} ${timePart}` : datePart.slice(5);
  const today = getTodayStr();
  const diff = (new Date(datePart + "T00:00:00") - new Date(today + "T00:00:00")) / 86400000;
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
  const dueHtml = ls
    ? `<div class="card-due-row">
         ${badge ? `<span class="due-badge ${badge.cls}">${escapeHtml(badge.label)}</span>` : ""}
         <span class="meta-text">${escapeHtml(ls.source_name || "")}</span>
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
    ? `<div><button class="remote-missing-badge" type="button" data-archive-orphan>远端已完成/已删 · 点此标记完成</button></div>`
    : "";
  const isArchivedView = p.status === "archived" || p.status === "done";
  const doneOrRestoreBtn = isArchivedView
    ? `<button class="card-hover-btn" data-restore type="button">恢复进行中</button>`
    : `<button class="card-hover-btn done-btn" data-done type="button">${WB_ICON("check", "icon-sm")}完成</button>
       <button class="card-hover-btn" data-disp type="button">${WB_ICON("send", "icon-sm")}派单</button>`;

  card.innerHTML = `
    <div class="card-top">
      <h3 class="card-title">${escapeHtml(p.name)}</h3>
      <span class="pill pill-${p.status}">${STATUS_LABEL[p.status] || p.status}</span>
    </div>
    ${dueHtml}
    ${orphanHtml}
    <div class="card-next" title="起点步骤：没有任何其他步骤指向它">${nextHtml}</div>
    ${blockerHtml}
    <div class="card-footer">
      <span class="card-cat">${WB_ICON(WB_CAT_ICON[p.category] || "layers", "icon-sm")}${escapeHtml(catLabel)}</span>
      <div class="card-footer-actions">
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
    emptyEl.textContent = "当前筛选下暂无卡片，可从左栏拖入日程/待办或点击右上角「+ 新建事务」。";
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

async function deleteProjectCard(pid, name) {
  if (!confirm(`确认从工作台删除卡片「${name}」？（不会删除 Google 日历或 Tasks 原日程）`)) return;
  const prevProjects = cloneJson(STATE.overview?.projects || []);
  if (STATE.selectedProjectId === pid) {
    closeProjectDrawer();
  }
  removeLocalProject(pid);
  markLocalSyncing({ drive: true });
  rerenderBoardAndTimeline();
  try {
    await apiPost("/api/projects/upsert", { action: "delete", id: pid });
    startSyncStatusPolling();
    showToast(`已删除卡片：${name}`, "success");
  } catch (err) {
    if (STATE.overview) STATE.overview.projects = prevProjects;
    rerenderBoardAndTimeline();
    showToast(`删除失败：${err.message}`, "error");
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

function renderDrawerBoundChip(p) {
  const chip = $("drawer-bound-chip");
  if (!p.linked_source) {
    chip.classList.add("hidden");
    chip.innerHTML = "";
    return;
  }
  const ls = p.linked_source;
  const kindName = ls.kind === "event" ? "Google 日历" : "Google Tasks";
  const badge = formatDueBadge(ls.due_at);
  const icon = ls.kind === "event"
    ? WB_ICON("calendar", "icon-sm")
    : WB_ICON("check", "icon-sm");
  chip.innerHTML = [
    `<span class="bound-chip-icon">${icon}</span>`,
    `<span class="bound-kind">${escapeHtml(kindName)}</span>`,
    `<span class="bound-name" title="${escapeHtml(ls.source_name || "")}">${escapeHtml(ls.source_name || "未命名条目")}</span>`,
    badge ? `<span class="bound-due ${badge.cls}">${escapeHtml(badge.label)}</span>` : "",
    ls.location ? `<span class="bound-loc" title="${escapeHtml(ls.location)}">${escapeHtml(ls.location)}</span>` : "",
    `<span class="bound-sync">${WB_ICON("refresh", "icon-sm")}双向同步</span>`,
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
    const toLocalInput = (val) => {
      if (!val) return "";
      if (val.length === 10) return `${val}T09:00`;
      const m = val.match(/^(\d{4}-\d{2}-\d{2}T\d{2}:\d{2})/);
      return m ? m[1] : "";
    };
    $("edit-start-time").value = toLocalInput(rawS);
    $("edit-end-time").value = toLocalInput(rawE);
    $("edit-event-location").value = p.linked_source?.location || "";
  } else {
    $("edit-time-event-row").classList.add("hidden");
    $("edit-event-loc-wrap").classList.add("hidden");
    $("edit-time-task-row").classList.remove("hidden");
    $("edit-task-due-wrap").classList.toggle("hidden", lsKind !== "task");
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
  $("att-count").textContent = `${selectedCount}/${allAtts.length}`;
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
        $("att-count").textContent = `${checkedList.length}/${allAtts.length}`;
        p.attachments = checkedList;
        saveLocalOverviewCache(STATE.overview);
        try {
          const res = await apiPost("/api/projects/upsert", {
            action: "update",
            id: pid,
            attachments: checkedList,
          });
          if (res.project) upsertLocalProject(res.project);
          markLocalSyncing({ drive: true, source: Boolean(p.linked_source) });
          renderSyncBadge();
          startSyncStatusPolling();
          showToast(`已保存参考原件（${checkedList.length} 份）`, "success");
        } catch (err) {
          showToast(`附件保存失败：${err.message}`, "error");
        }
      });
      attWrap.appendChild(box);
    }
  }

  const draft = STATE.dispatchDrafts[pid] || {};
  STATE.selectedAgents = Array.isArray(draft.agents) ? [...draft.agents] : ["ChatGPT"];
  $("dispatch-channel").value = draft.channel || "pachat";
  $("dispatch-objective").value = draft.objective || "";
  if ($("dispatch-plan-mode")) $("dispatch-plan-mode").checked = Boolean(draft.planMode);
  $("dispatch-prompt-text").value = draft.promptText || "";
  $("gen-prompt-meta").textContent = draft.meta || "";

  STATE.dispatchLead = draft.lead || "";
  STATE.dispatchAgentSettings = (draft.orcaAgentSettings && typeof draft.orcaAgentSettings === "object")
    ? JSON.parse(JSON.stringify(draft.orcaAgentSettings))
    : {};
  renderDispatchTab();
  if (draft.pachatGroup && Array.from($("dispatch-pachat-group").options).some((o) => o.value === draft.pachatGroup)) {
    $("dispatch-pachat-group").value = draft.pachatGroup;
  }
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
    });
  }
});

["dispatch-channel", "dispatch-pachat-group", "dispatch-lead", "dispatch-plan-mode"].forEach((id) => {
  const el = $(id);
  if (el) {
    el.addEventListener("change", () => {
      if (id === "dispatch-channel") {
        if (el.value === "orca") {
          const orcaAgents = STATE.overview?.orca_agents || ["Codex"];
          const hasOrcaAgent = STATE.selectedAgents.some((a) => orcaAgents.includes(a));
          if (!hasOrcaAgent) {
            const leadPref = ($("dispatch-lead").value || "").trim();
            const pick = orcaAgents.includes(leadPref) ? leadPref : (orcaAgents[0] || "Codex");
            STATE.selectedAgents = [pick];
            renderDispatchTab();
          } else {
            updateDispatchChannelUI();
          }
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


$("orca-model-rows")?.addEventListener("change", (ev) => {
  const row = ev.target.closest(".orca-agent-row");
  const role = ev.target.dataset.role;
  if (!row || !role) return;
  if (role === "model") {
    updateAgentSetting(row.dataset.agent, { model: ev.target.value });
    renderOrcaModelRows();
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

function renderDispatchTab() {
  const agents = STATE.overview?.agents || [];
  const wrap = $("dispatch-agents");
  wrap.innerHTML = "";
  for (const a of agents) {
    const chip = document.createElement("button");
    chip.type = "button";
    const active = STATE.selectedAgents.includes(a);
    chip.className = `agent-chip ${active ? "selected" : ""}`;
    chip.textContent = `${active ? "✓ " : ""}${a}`;
    chip.addEventListener("click", () => {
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
    leadSel.innerHTML = STATE.selectedAgents.map((a) => `<option value="${a}">${a}（主导并回写 Google Drive）</option>`).join("");
    const chosen = STATE.selectedAgents.includes(prev) ? prev : STATE.selectedAgents[0];
    leadSel.value = chosen;
    STATE.dispatchLead = chosen;
  } else {
    leadWrap.classList.add("hidden");
    STATE.dispatchLead = STATE.selectedAgents[0] || "";
  }

  const grpSel = $("dispatch-pachat-group");
  grpSel.innerHTML = (STATE.overview?.pachat_groups || [])
    .map((g) => `<option value="${g.id}">${escapeHtml(g.name)}</option>`)
    .join("");

  updateDispatchChannelUI();
}

function resolveOrcaTarget() {
  // Orca 直发目标以「主导 Agent」为准，绝不静默改拉其他已勾选 Agent。
  const orcaAgents = STATE.overview?.orca_agents || ["Codex"];
  const lead = (STATE.selectedAgents.length > 1
    ? (STATE.dispatchLead || "")
    : (STATE.selectedAgents[0] || "")).trim();
  const supported = STATE.selectedAgents.filter((a) => orcaAgents.includes(a));
  if (lead && orcaAgents.includes(lead)) {
    return { target: lead, lead, orcaAgents, supported, reason: "" };
  }
  if (lead) {
    return {
      target: "",
      lead,
      orcaAgents,
      supported,
      reason: `主导 Agent「${lead}」不在 Orca 支持列表（${orcaAgents.join(" / ")}），请改选主导 Agent 或改用其他通道`,
    };
  }
  if (supported.length) {
    return { target: supported[0], lead, orcaAgents, supported, reason: "" };
  }
  return {
    target: "",
    lead,
    orcaAgents,
    supported,
    reason: `请先勾选 Orca 支持的 Agent：${orcaAgents.join(" / ")}`,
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
    if (meta) meta.textContent = warn ? `目录已加载（${total} 个模型）；${warn}` : `目录已加载：${total} 个模型`;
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
  const orcaAgents = STATE.overview?.orca_agents || ["Codex"];
  const targets = STATE.selectedAgents.filter((a) => orcaAgents.includes(a));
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
    const modelOpts = [`<option value="">默认（不指定）</option>`]
      .concat(models.map((m) => `<option value="${escapeHtml(m.id)}"${s.model === m.id ? " selected" : ""}>${escapeHtml(m.label || m.id)}</option>`))
      .concat([`<option value="__custom__"${isCustom ? " selected" : ""}>自定义模型 ID…</option>`])
      .join("");
    const effOpts = [`<option value="">默认（不指定）</option>`]
      .concat(effList.map((e) => `<option value="${escapeHtml(e)}"${s.effort === e ? " selected" : ""}>${escapeHtml(e)}</option>`))
      .join("");
    const badge = agent === lead ? `<span class="orca-model-lead">将直发</span>` : "";
    const effortCell = effortMode === "separate"
      ? `<label class="orca-field"><span>思考强度</span><select data-role="effort"${s.model ? "" : " disabled"}>${effOpts}</select></label>`
      : `<span class="orca-effort-note">思考强度随模型切换</span>`;
    return `<div class="orca-agent-row${effortMode === "model" ? " no-effort" : ""}" data-agent="${escapeHtml(agent)}">`
      + `<span class="orca-agent-name">${escapeHtml(agent)}${badge}</span>`
      + `<label class="orca-field"><span>模型</span><select data-role="model">${modelOpts}</select></label>`
      + effortCell
      + `<input data-role="custom" class="${isCustom ? "" : "hidden"}" type="text" value="${escapeHtml(s.custom || "")}" placeholder="自定义模型 ID" />`
      + `</div>`;
  }).join("");
}

function updateDispatchChannelUI() {
  const ch = $("dispatch-channel").value;
  $("pachat-group-wrap").classList.toggle("hidden", ch !== "pachat");
  $("btn-send-pachat").classList.toggle("hidden", ch !== "pachat");
  $("btn-send-orca").classList.toggle("hidden", ch !== "orca");
  $("web-warning").classList.toggle("hidden", ch !== "web");
  if (ch === "orca") {
    renderOrcaModelRows();
    if (!STATE.orcaModelsAt) loadOrcaModels(false);
  } else {
    renderOrcaModelRows();
  }
  $("btn-copy-prompt").textContent = (ch === "pachat" || ch === "orca") ? "复制任务包" : "复制并记入派单历史";
}

function renderSimpleMarkdown(mdText) {
  const escaped = escapeHtml(mdText || "");
  const lines = escaped.split(/\r?\n/);
  const out = [];
  let inList = false;

  const inlineFmt = (s) =>
    s
      .replace(/\*\*(.+?)\*\*/g, "<strong>$1</strong>")
      .replace(/`([^`]+)`/g, "<code>$1</code>");

  for (const line of lines) {
    const t = line.trim();
    if (!t) {
      if (inList) { out.push("</ul>"); inList = false; }
      continue;
    }
    if (t === "---" || t === "***") {
      if (inList) { out.push("</ul>"); inList = false; }
      out.push("<hr />");
    } else if (t.startsWith("### ")) {
      if (inList) { out.push("</ul>"); inList = false; }
      out.push(`<h3>${inlineFmt(t.slice(4))}</h3>`);
    } else if (t.startsWith("## ") || t.startsWith("# ")) {
      if (inList) { out.push("</ul>"); inList = false; }
      out.push(`<h2>${inlineFmt(t.replace(/^#+\s+/, ""))}</h2>`);
    } else if (t.startsWith("- ") || t.startsWith("* ")) {
      if (!inList) { out.push("<ul>"); inList = true; }
      out.push(`<li>${inlineFmt(t.slice(2))}</li>`);
    } else {
      if (inList) { out.push("</ul>"); inList = false; }
      out.push(`<p>${inlineFmt(t)}</p>`);
    }
  }
  if (inList) out.push("</ul>");
  return out.join("");
}

function renderBrief() {
  const brief = STATE.briefMode === "human" ? STATE.overview?.human_brief : STATE.overview?.agent_brief;
  $("brief-filename").textContent = brief?.filename || "暂无简报";
  $("brief-content").innerHTML = brief?.content
    ? renderSimpleMarkdown(brief.content)
    : `<p class="meta-text">今日尚未生成简报。</p>`;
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
  const pill = $("btn-sync-pill");
  const dot = $("sync-dot");
  const label = $("sync-label");

  const isRemoteRefreshing = Boolean(meta.remote_refreshing);
  const isDriveSyncing = drive.state === "syncing";
  const isSourceSyncing = Number(src.pending || 0) > 0 || src.state === "syncing";
  const hasError = drive.state === "error" || src.state === "error" || warnings.length > 0;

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
    label.textContent = drive.state === "disabled" ? `测试模式 ${tLabel}` : `已同步 ${tLabel}`;
  }

  const tipParts = [
    drive.last_message || "Drive 就绪",
    src.last_message && src.last_message !== "就绪" ? src.last_message : "",
    ov.updated_at ? `更新于 ${ov.updated_at}` : "",
  ].filter(Boolean);
  pill.title = `${tipParts.join(" · ")}（点击立即强制刷新）`;

  const bar = $("warnings-bar");
  if (warnings.length && !STATE.warningsDismissed) {
    const briefWarn = warnings.map((w) => w.split(":")[0]).join(" · ");
    $("warnings-text").textContent = `部分数据源拉取异常：${briefWarn}`;
    bar.title = warnings.join("\n");
    bar.classList.remove("hidden");
  } else {
    bar.classList.add("hidden");
  }
}

function shouldPollSyncStatus(ov) {
  if (!ov) return false;
  const drive = ov.drive_sync || {};
  const meta = ov.sync_meta || {};
  const src = meta.source_sync || {};
  if (drive.state === "disabled") return false;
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
          showToast(`已同步最新数据（日程 ${evCnt} 条 · 待办 ${tkCnt} 条）`, "success");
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
    if (sVal) payload.start_at = sVal.length === 16 ? `${sVal}:00+08:00` : sVal;
    if (eVal) payload.end_at = eVal.length === 16 ? `${eVal}:00+08:00` : eVal;
    payload.location = $("edit-event-location").value.trim();
  } else {
    if (lsKind === "task") {
      payload.due_at = $("edit-task-due").value.trim();
    }
    payload.deadline_at = $("edit-deadline-date").value.trim();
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
    STATE.overview.tasks.items = (STATE.overview.tasks?.items || []).filter((t) => t.id !== tid);
  }
  if (wasActive && nowCompleted) {
    closeProjectDrawer();
  }
  markLocalSyncing({ drive: true, source: Boolean(p.linked_source) });
  rerenderBoardAndTimeline();

  return withButtonBusy(triggerBtn, "保存中…", async () => {
    try {
      const res = await apiPost("/api/projects/upsert", payload);
      if (res.project) {
        upsertLocalProject(res.project);
      }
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
      showToast("已保存并同步 Drive（含绑定日程与时间）", "success");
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
    ["brief-drawer", "chat-drawer", "new-modal", "cat-modal", "wechat-proposals-modal", "import-modal", "source-detail-modal"].forEach((id) => {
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
  markLocalSyncing({ drive: true, source: Boolean(card?.linked_source) });
  rerenderBoardAndTimeline();

  try {
    const res = await apiPost("/api/projects/upsert", { action: "update", id: pid, name: newName });
    if (res.project) upsertLocalProject(res.project);
    rerenderBoardAndTimeline();
    startSyncStatusPolling();
    showToast("已重命名并同步 Drive（含绑定日程）", "success");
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
        showToast(`已关联 ${res.added.length} 份原路径参考文件（零拷贝）`, "success");
      }
      await loadOverview(false, { localOnly: true });
      openProjectDrawer(pid, "progress");
    } catch (err) {
      showToast(`关联失败：${err.message}`, "error");
    }
  });
});

// Smart Import modal (unified Paste + WeChat)
function setWechatCollectStatus(msg, type = "info") {
  const box = $("wechat-collect-status");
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

async function loadWechatLogsIntoImportModal() {
  const listEl = $("wechat-logs-list");
  listEl.innerHTML = `<div class="meta-text">正在读取最近增量微信记录…</div>`;
  try {
    const res = await apiGet("/api/wechat/recent-logs");
    const logs = res.logs || [];
    if (!logs.length) {
      listEl.innerHTML = `<div class="meta-text">暂无增量微信记录，请点击上方按钮采集微信。</div>`;
      return;
    }
    listEl.innerHTML = "";
    for (const lg of logs) {
      const row = document.createElement("div");
      row.className = "cat-manage-row";
      row.innerHTML = `
        <div style="min-width:0;flex:1;">
          <strong>${escapeHtml(lg.filename)}</strong>
          <div class="meta-text">${escapeHtml(lg.mtime)} · ${Math.max(1, Math.round((lg.size_bytes || 0) / 1024))} KB</div>
        </div>
        <button class="btn btn-subtle btn-sm" type="button">AI 识别</button>
      `;
      row.querySelector("button").addEventListener("click", async (ev) => {
        const b = ev.currentTarget;
        await withButtonBusy(b, "分析中…", async () => {
          setWechatCollectStatus(`正在 AI 分析 ${lg.filename}…`, "info");
          try {
            const aiRes = await apiPost("/api/wechat/analyze-proposals", { md_path: lg.md_path });
            if (aiRes.ok && Array.isArray(aiRes.proposals) && aiRes.proposals.length > 0) {
              $("import-modal").classList.add("hidden");
              setWechatCollectStatus("");
              STATE.wechatProposals = aiRes.proposals;
              $("wechat-proposals-sub").textContent = `已从 ${lg.filename} 识别出 ${aiRes.proposals.length} 张候选卡片，可修改/删除并补充「本地文件路径：」后采纳。`;
              renderWechatProposals();
              $("wechat-proposals-modal").classList.remove("hidden");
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
  } catch (err) {
    listEl.innerHTML = `<div class="meta-text">读取失败：${escapeHtml(err.message)}</div>`;
  }
}

function switchImportTab(tabName) {
  document.querySelectorAll(".itab").forEach((b) => {
    b.classList.toggle("active", b.dataset.itab === tabName);
  });
  $("itab-paste").classList.toggle("hidden", tabName !== "paste");
  $("itab-wechat").classList.toggle("hidden", tabName !== "wechat");
  if (tabName === "paste") {
    $("paste-source-text").focus();
  } else {
    loadWechatLogsIntoImportModal();
  }
}

document.querySelectorAll(".itab").forEach((btn) => {
  btn.addEventListener("click", () => switchImportTab(btn.dataset.itab));
});

$("btn-smart-import").addEventListener("click", () => {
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
  if (!ACTION_CANVAS) return;
  const g = ACTION_CANVAS.graph;
  const incoming = new Map(g.nodes.map(n => [n.id, 0]));
  const outgoing = new Map(g.nodes.map(n => [n.id, []]));
  for (const edge of g.edges) if (["arrow", "dashed"].includes(edge.style) && incoming.has(edge.from) && incoming.has(edge.to)) {
    incoming.set(edge.to, incoming.get(edge.to) + 1);
    outgoing.get(edge.from).push(edge.to);
  }
  const depth = new Map(g.nodes.map(n => [n.id, 0]));
  const queue = g.nodes.filter(n => incoming.get(n.id) === 0).map(n => n.id);
  let visited = 0;
  while (queue.length) {
    const id = queue.shift(); visited++;
    for (const next of outgoing.get(id)) {
      depth.set(next, Math.max(depth.get(next), depth.get(id) + 1));
      incoming.set(next, incoming.get(next) - 1);
      if (incoming.get(next) === 0) queue.push(next);
    }
  }
  if (visited !== g.nodes.length) g.nodes.forEach((n, i) => depth.set(n.id, i % 3));
  const rowAtDepth = new Map();
  g.nodes.forEach(n => { const col = depth.get(n.id) || 0, row = rowAtDepth.get(col) || 0; n.x = 28 + col * 256; n.y = 28 + row * 128; rowAtDepth.set(col, row + 1); });
  ACTION_CANVAS.changed();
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
});

document.querySelectorAll(".btab").forEach((btn) => {
  btn.addEventListener("click", () => {
    document.querySelectorAll(".btab").forEach((b) => b.classList.remove("active"));
    btn.classList.add("active");
    STATE.briefMode = btn.dataset.btab;
    renderBrief();
  });
});

$("btn-sync-pill").addEventListener("click", () => triggerManualRefresh($("btn-sync-pill")));
$("btn-retry-warnings").addEventListener("click", () => triggerManualRefresh($("btn-retry-warnings")));
$("btn-dismiss-warnings").addEventListener("click", () => {
  STATE.warningsDismissed = true;
  $("warnings-bar").classList.add("hidden");
});

const PROPOSAL_CONTAINERS = [
  "党支部工作",
  "科研工作",
  "学习备忘",
  "兼职辅导员工作",
  "新生辅导员工作",
  "实习工作",
  "个人安排",
  "我的任务",
];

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
    p.start_at = localDatetimeInputToIso(cardEl.querySelector(".prop-start").value.trim());
    p.end_at = localDatetimeInputToIso(cardEl.querySelector(".prop-end").value.trim());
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
  if (!STATE.wechatProposals.length) {
    listEl.innerHTML = `<div class="empty-box">暂无待采纳的候选卡片</div>`;
    $("btn-adopt-all-proposals").disabled = true;
    return;
  }
  $("btn-adopt-all-proposals").disabled = false;
  const activeProjects = (STATE.overview?.projects || []).filter((x) => x.status !== "done" && x.status !== "archived" && x.status !== "deprecated");
  listEl.innerHTML = STATE.wechatProposals.map((p, idx) => {
    const containerOpts = PROPOSAL_CONTAINERS.map(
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
          <strong>候选 #${idx + 1}</strong>
          <div class="proposal-card-actions">
            <button type="button" class="btn btn-subtle btn-sm prop-adopt-one">采纳此卡</button>
            <button type="button" class="btn btn-ghost btn-sm prop-delete-one">删除</button>
          </div>
        </div>
        <div class="proposal-grid-2">
          <label class="proposal-field">
            <span>处理方式</span>
            <select class="prop-mode">
              <option value="create" ${!isAppend ? "selected" : ""}>新建活动/Task 并上板</option>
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
            <span>归属日历 / 清单</span>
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
            <span>开始时间（北京时间）</span>
            <input type="datetime-local" class="prop-start" value="${escapeHtml(isoToLocalDatetimeInput(p.start_at || ""))}" />
          </label>
          <label class="proposal-field ${isEvent ? "" : "hidden"}">
            <span>结束时间（北京时间）</span>
            <input type="datetime-local" class="prop-end" value="${escapeHtml(isoToLocalDatetimeInput(p.end_at || ""))}" />
          </label>
        </div>
        <div class="proposal-grid-2 prop-create-only ${isAppend ? "hidden" : ""}">
          <label class="proposal-field">
            <span>背景</span>
            <input type="text" class="prop-bg" value="${escapeHtml(p.background || "")}" />
          </label>
          <label class="proposal-field">
            <span>地点（日历可选）</span>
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
          <span>本地文件路径：（可手填或粘贴本机原件路径，将同步写入备注）</span>
          <input type="text" class="prop-local-path" value="${escapeHtml(p.local_file_path || "")}" placeholder="例如：E:\\资料\\xxx.docx（留空则保留“本地文件路径：”字段待补）" />
        </label>
      </div>
    `;
  }).join("");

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
          item.start_at = `${isoToDateInput(item.due_at)}T09:00:00+08:00`;
          item.end_at = `${isoToDateInput(item.due_at)}T10:00:00+08:00`;
        } else if (item.kind === "task" && !item.due_at && item.start_at) {
          item.due_at = isoToDateInput(item.start_at);
        }
      }
      renderWechatProposals();
    });
  });

  listEl.querySelectorAll(".prop-delete-one").forEach((btn) => {
    btn.addEventListener("click", () => {
      syncProposalInputsToState();
      const idx = Number(btn.closest(".proposal-card").dataset.idx);
      STATE.wechatProposals.splice(idx, 1);
      renderWechatProposals();
    });
  });

  listEl.querySelectorAll(".prop-adopt-one").forEach((btn) => {
    btn.addEventListener("click", async () => {
      syncProposalInputsToState();
      const idx = Number(btn.closest(".proposal-card").dataset.idx);
      const item = STATE.wechatProposals[idx];
      if (!item) return;
      await withButtonBusy(btn, "同步中…", async () => {
        try {
          const res = await apiPost("/api/wechat/adopt-proposals", { proposals: [item] });
          if (res.adopted && res.adopted.length) {
            STATE.wechatProposals.splice(idx, 1);
            renderWechatProposals();
            for (const c of res.created_projects || []) upsertLocalProject(c, { prepend: true });
            for (const u of res.updated_projects || []) upsertLocalProject(u);
            await loadOverview(false, { localOnly: true });
            showToast(`已采纳「${item.summary}」并同步至左栏与 Google`, "success");
            if (!STATE.wechatProposals.length) {
              $("wechat-proposals-modal").classList.add("hidden");
            }
          } else {
            showToast(`采纳失败：${(res.errors || []).join("；") || "未知错误"}`, "error");
          }
        } catch (err) {
          showToast(`采纳失败：${err.message}`, "error");
        }
      });
    });
  });
}

$("btn-adopt-all-proposals").addEventListener("click", async () => {
  syncProposalInputsToState();
  if (!STATE.wechatProposals.length) return;
  const btn = $("btn-adopt-all-proposals");
  const totalCount = STATE.wechatProposals.length;
  await withButtonBusy(btn, `同步 ${totalCount} 张到 Google 中…`, async () => {
    try {
      const res = await apiPost("/api/wechat/adopt-proposals", { proposals: STATE.wechatProposals });
      const okCount = (res.adopted || []).length;
      const errList = res.errors || [];
      if (okCount > 0) {
        for (const c of res.created_projects || []) upsertLocalProject(c, { prepend: true });
        for (const u of res.updated_projects || []) upsertLocalProject(u);
        await loadOverview(false, { localOnly: true });
      }
      if (!errList.length) {
        STATE.wechatProposals = [];
        $("wechat-proposals-modal").classList.add("hidden");
        showToast(`已全部采纳 ${okCount} 张卡片，并同步至左栏与 Google 日历/Tasks`, "success");
      } else {
        const adoptedSummaries = new Set((res.adopted || []).map((a) => a.summary));
        STATE.wechatProposals = STATE.wechatProposals.filter((p) => !adoptedSummaries.has(p.summary));
        renderWechatProposals();
        showToast(`成功 ${okCount} 张，失败 ${errList.length} 张：${errList[0]}`, "warn");
      }
    } catch (err) {
      showToast(`批量采纳失败：${err.message}`, "error");
    }
  });
});

$("btn-collect").addEventListener("click", async () => {
  const btn = $("btn-collect");
  await withButtonBusy(btn, "采集中…", async () => {
    setWechatCollectStatus("1/2 正在增量采集微信消息与附件…", "info");
    try {
      const res = await apiPost("/api/collect/wechat", {});
      showToast(`采集完成：主归档 ${res.total_messages} 条，附件 ${res.attachments_summary?.eligible_extracted || 0} 份`, "success");
      await loadOverview(false, { localOnly: true });
      await loadWechatLogsIntoImportModal();
      if (res.total_messages > 0 && res.md_path) {
        setWechatCollectStatus(`2/2 已采集 ${res.total_messages} 条消息，正在 AI 识别候选卡…`, "info");
        btn.innerHTML = `<span class="btn-spinner" aria-hidden="true"></span>AI 分析中…`;
        const aiRes = await apiPost("/api/wechat/analyze-proposals", { md_path: res.md_path });
        if (aiRes.ok && Array.isArray(aiRes.proposals) && aiRes.proposals.length > 0) {
          $("import-modal").classList.add("hidden");
          setWechatCollectStatus("");
          STATE.wechatProposals = aiRes.proposals;
          $("wechat-proposals-sub").textContent = `本次从增量微信记录识别出 ${aiRes.proposals.length} 张候选卡片，可修改/删除并补充「本地文件路径：」后采纳。`;
          renderWechatProposals();
          $("wechat-proposals-modal").classList.remove("hidden");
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

$("btn-rollback-bindings").addEventListener("click", async () => {
  const btn = $("btn-rollback-bindings");
  await withButtonBusy(btn, "回退中…", async () => {
    try {
      const prev = await apiPost("/api/attachments/bindings/rollback", { preview: true });
      if (!prev.ok) throw new Error(prev.error || "没有可回退的采集记录");
      if (prev.already) {
        showToast("本期自动绑定已经回退过（或本期没有自动绑定）", "info");
        return;
      }
      if (!prev.files) {
        showToast("本期没有自动绑定的文件，无需回退", "info");
        return;
      }
      const keepNote = prev.kept ? `，其中 ${prev.kept} 条因人工/其他批次仍引用而保留` : "";
      if (!window.confirm(`将回退 ${prev.run_id} 这批采集：${prev.files} 份文件、从 ${prev.cards} 张卡上移除 ${prev.bindings} 条自动绑定${keepNote}。人工绑定不受影响，确定继续？`)) {
        return;
      }
      const res = await apiPost("/api/attachments/bindings/rollback", {});
      if (!res.ok) throw new Error(res.error || "回退失败");
      showToast(`已回退 ${res.files} 份文件、${res.bindings} 条自动绑定（涉及 ${res.cards} 张卡）`, "success");
      setWechatCollectStatus(`已回退本期自动绑定：${res.files} 份文件恢复为待审状态`, "success");
      await loadOverview(false, { localOnly: true });
    } catch (err) {
      showToast(`回退失败：${err.message}`, "error");
    }
  });
});

$("btn-brief").addEventListener("click", () => $("brief-drawer").classList.remove("hidden"));
$("btn-ai-chat").addEventListener("click", () => $("chat-drawer").classList.remove("hidden"));
$("btn-new-project").addEventListener("click", () => $("new-modal").classList.remove("hidden"));
$("btn-manage-cats").addEventListener("click", () => {
  renderCategoryModalList();
  $("cat-modal").classList.remove("hidden");
});

$("btn-add-cat").addEventListener("click", async () => {
  const name = $("new-cat-name").value.trim();
  if (!name) return showToast("请输入分类名称", "warn");
  await withButtonBusy($("btn-add-cat"), "创建中…", async () => {
    try {
      const res = await apiPost("/api/categories/upsert", { action: "create", name });
      $("new-cat-name").value = "";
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
  markLocalSyncing({ drive: true, source: Boolean(p.linked_source) });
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
      showToast("已记录进展并同步", "success");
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

$("btn-create-project").addEventListener("click", async () => {
  const name = $("new-name").value.trim();
  if (!name) return showToast("请输入事务名称", "warn");
  await withButtonBusy($("btn-create-project"), "创建中…", async () => {
    try {
      const res = await apiPost("/api/projects/upsert", {
        action: "create",
        name,
        category: $("new-category").value,
        status: $("new-status").value,
        background: $("new-background").value.trim(),
        goal: $("new-goal").value.trim(),
        next_actions: $("new-next").value.split(/\r?\n/),
      });
      if (res.project) upsertLocalProject(res.project, { prepend: true });
      $("new-modal").classList.add("hidden");
      $("new-name").value = "";
      $("new-background").value = "";
      $("new-goal").value = "";
      $("new-next").value = "";
      markLocalSyncing({ drive: true });
      rerenderBoardAndTimeline();
      startSyncStatusPolling();
      showToast("已创建新事务并同步 Drive", "success");
    } catch (err) {
      showToast(`创建失败：${err.message}`, "error");
    }
  });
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
        attachments: checkedAtts,
        selected_node_ids: [...(STATE.dispatchSelectedNodeIds || [])],
        plan_mode: Boolean($("dispatch-plan-mode")?.checked),
      });
      $("dispatch-prompt-text").value = res.prompt || "";
      autoResizeTextarea($("dispatch-prompt-text"));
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
          · ${escapeHtml(it.channel || "")}${it.group_name ? ` (${escapeHtml(it.group_name)})` : ""}
          · ${escapeHtml((it.agents || []).join(", "))}
          ${it.user_edited ? `<span class="code-tag" style="margin-left:4px;">已微调</span>` : ""}
        </div>
        <details style="margin-top:4px;">
          <summary class="meta-text" style="cursor:pointer;">查看发出终稿</summary>
          <pre>${escapeHtml(it.final_prompt || "")}</pre>
        </details>
        ${it.channel === "orca" && it.group_id ? `
          <button class="btn" type="button" data-orca-dispatch="${escapeHtml(it.id)}">读取 Orca 会话</button>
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
  const query = new URLSearchParams({ project_id: pid, dispatch_id: btn.dataset.orcaDispatch });
  await withButtonBusy(btn, "读取中…", async () => {
    try {
      const res = await apiGet(`/api/orca/dispatch-status?${query}`);
      const states = { working: "运行中", blocked: "受阻", waiting: "等待输入", done: "本轮结束", unknown: "未知" };
      const terminals = { running: "终端运行中", exited: "终端已退出", unknown: "终端状态未知" };
      const info = [states[res.state] || res.state, terminals[res.terminal_status], res.warning].filter(Boolean);
      box.innerHTML = `
        <p class="meta-text">${escapeHtml(info.join(" · "))}</p>
        ${res.output ? `<pre tabindex="0" aria-label="Orca 会话输出">${escapeHtml(res.output)}</pre>` : ""}
        <form>
          <label>回填进展<textarea rows="3" placeholder="核对会话输出后填写本次进展" required></textarea></label>
          <button class="btn" type="submit">追加到卡片</button>
        </form>`;
      const form = box.querySelector("form");
      form.addEventListener("submit", async (event) => {
        event.preventDefault();
        const field = form.querySelector("textarea");
        const progress = field.value.trim();
        if (!progress) return;
        const submit = form.querySelector("button");
        await withButtonBusy(submit, "追加中…", async () => {
          try {
            const up = await apiPost("/api/projects/upsert", {
              action: "update",
              actor: "agent",
              id: pid,
              add_progress: `Orca ${btn.dataset.orcaDispatch}：${progress}`,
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
      box.textContent = `读取 Orca 会话失败：${err.message}`;
    }
  });
}

$("btn-send-pachat").addEventListener("click", async () => {
  const prompt = $("dispatch-prompt-text").value.trim();
  if (!prompt) return showToast("请先生成或填写提示词", "warn");
  if (!STATE.selectedAgents.length) return showToast("请至少勾选 1 个目标 Agent", "warn");
  const pid = STATE.selectedProjectId;
  const draft = STATE.dispatchDrafts[pid] || {};
  const checkedAtts = Array.from(document.querySelectorAll("#detail-attachments input[type='checkbox']:checked"))
    .map((el) => el.dataset.attRef)
    .filter(Boolean);
  const btn = $("btn-send-pachat");
  await withButtonBusy(btn, "发送中…", async () => {
    try {
      const res = await apiPost("/api/dispatch/pachat", {
        project_id: pid,
        group_id: $("dispatch-pachat-group").value,
        agents: STATE.selectedAgents,
        lead_agent: STATE.selectedAgents.length > 1 ? $("dispatch-lead").value : STATE.selectedAgents[0],
        selected_skills: draft.lastSelectedSkills || [],
        attachments: checkedAtts,
        generated_prompt: draft.lastGeneratedPrompt || "",
        prompt,
        selected_node_ids: [...(STATE.dispatchSelectedNodeIds || [])],
        selected_node_texts: ACTION_CANVAS?.getGraph().nodes.filter(n => STATE.dispatchSelectedNodeIds.includes(n.id)).map(n => n.text) || [],
      });
      showToast(`已发送到 Pachat (seq ${res.seq})，已 @ ${(res.mentioned || []).join(", ")} 并沉淀历史`, "success");
      loadProjectDispatchHistory(pid);
    } catch (err) {
      showToast(`发送失败：${err.message}`, "error");
    }
  });
});

$("btn-send-orca").addEventListener("click", async () => {
  const prompt = $("dispatch-prompt-text").value.trim();
  if (!prompt) return showToast("请先生成或填写提示词", "warn");
  const resolved = resolveOrcaTarget();
  if (!resolved.target) return showToast(resolved.reason || "无法确定 Orca 直发目标 Agent", "warn");
  const pid = STATE.selectedProjectId;
  const draft = STATE.dispatchDrafts[pid] || {};
  const checkedAtts = Array.from(document.querySelectorAll("#detail-attachments input[type='checkbox']:checked"))
    .map((el) => el.dataset.attRef)
    .filter(Boolean);
  const wsDir = ($("edit-workspace-dir")?.value || "").trim();
  const btn = $("btn-send-orca");
  await withButtonBusy(btn, "正在拉起 Orca…", async () => {
    try {
      const res = await apiPost("/api/dispatch/orca", {
        project_id: pid,
        workspace_dir: wsDir,
        agents: [resolved.target],
        lead_agent: resolved.target,
        model: selectedOrcaModelFor(resolved.target),
        effort: selectedOrcaEffortFor(resolved.target),
        selected_skills: draft.lastSelectedSkills || [],
        attachments: checkedAtts,
        generated_prompt: draft.lastGeneratedPrompt || "",
        prompt,
        selected_node_ids: [...(STATE.dispatchSelectedNodeIds || [])],
        selected_node_texts: ACTION_CANVAS?.getGraph().nodes.filter(n => STATE.dispatchSelectedNodeIds.includes(n.id)).map(n => n.text) || [],
      });
      const modeLabel = res.workspace_mode === "git" ? "Git 仓库" : "原生普通目录";
      const modelLabel = res.model ? ` · ${res.model}${res.effort ? " / " + res.effort : ""}` : "";
      showToast(`已通过 Orca 拉起 ${res.agent}（${modeLabel}${modelLabel} · ${res.dispatch_id}）`, "success");
      loadProjectDispatchHistory(pid);
    } catch (err) {
      showToast(`Orca 派单失败：${err.message}`, "error");
    }
  });
});

$("btn-copy-prompt").addEventListener("click", async () => {
  const text = $("dispatch-prompt-text").value;
  if (!text) return showToast("提示词为空", "warn");
  await navigator.clipboard.writeText(text);
  const pid = STATE.selectedProjectId;
  const draft = STATE.dispatchDrafts[pid] || {};
  const ch = $("dispatch-channel").value;
  const checkedAtts = Array.from(document.querySelectorAll("#detail-attachments input[type='checkbox']:checked"))
    .map((el) => el.dataset.attRef)
    .filter(Boolean);
  try {
    await apiPost("/api/dispatch/log", {
      project_id: pid,
      channel: ch,
      agents: STATE.selectedAgents,
      lead_agent: STATE.selectedAgents.length > 1 ? $("dispatch-lead").value : (STATE.selectedAgents[0] || ""),
      selected_skills: draft.lastSelectedSkills || [],
      attachments: checkedAtts,
      generated_prompt: draft.lastGeneratedPrompt || "",
      final_prompt: text,
      source: "copy_pack",
      selected_node_ids: [...(STATE.dispatchSelectedNodeIds || [])],
      selected_node_texts: ACTION_CANVAS?.getGraph().nodes.filter(n => STATE.dispatchSelectedNodeIds.includes(n.id)).map(n => n.text) || [],
    });
    loadProjectDispatchHistory(pid);
    showToast("已复制到剪贴板并沉淀派单历史（同步 Drive）", "success");
  } catch {
    showToast("已复制到剪贴板", "success");
  }
});

// Left timeline source detail modal (for unbound items)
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

function openSourceDetailModal(item) {
  STATE.selectedSourceItem = item;
  const isEvent = item.kind === "event";
  $("src-detail-kind").textContent = isEvent ? `Google 日历 · ${item.cal_name || ""}` : `Google Tasks · ${item.list_title || ""}`;
  $("src-detail-heading").textContent = item.summary || "";
  $("src-edit-title").value = item.summary || "";
  $("src-task-time-wrap").classList.toggle("hidden", isEvent);
  $("src-event-time-wrap").classList.toggle("hidden", !isEvent);
  $("src-loc-wrap").classList.toggle("hidden", !isEvent);

  if (isEvent) {
    const rawStart = item.raw_start || item.date || "";
    const rawEnd = item.raw_end || "";
    const isAllDay = /^\d{4}-\d{2}-\d{2}$/.test(rawStart.trim());
    $("src-edit-allday").checked = isAllDay;
    updateSourceTimeRows(isAllDay);
    if (isAllDay) {
      $("src-edit-allday-date").value = rawStart.trim();
      $("src-edit-start-dt").value = `${rawStart.trim()}T09:00`;
      $("src-edit-end-dt").value = `${rawStart.trim()}T10:00`;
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
    $("src-edit-due-date").value = isoToDateInput(item.due_date || "");
  }

  $("src-edit-location").value = item.location || "";
  $("src-edit-notes").value = (isEvent ? item.description : item.notes) || "";
  $("btn-src-complete").classList.toggle("hidden", isEvent);
  $("btn-src-board").textContent = item.bound_project_id ? "打开已绑定卡片" : "上板";
  $("source-detail-modal").classList.remove("hidden");
}

$("btn-src-save").addEventListener("click", async () => {
  const item = STATE.selectedSourceItem;
  if (!item) return;
  const btn = $("btn-src-save");
  await withButtonBusy(btn, "保存中…", async () => {
    try {
      const payload = {
        kind: item.kind,
        item_id: item.id,
        container_id: item.kind === "event" ? item.cal_id : item.list_id,
        title: $("src-edit-title").value.trim(),
        notes: $("src-edit-notes").value,
      };
      if (item.kind === "event") {
        if ($("src-edit-allday").checked) {
          const dayStr = $("src-edit-allday-date").value.trim();
          if (dayStr) {
            payload.start_at = dayStr;
            payload.end_at = nextDateStr(dayStr);
          }
        } else {
          const startLocal = $("src-edit-start-dt").value.trim();
          let endLocal = $("src-edit-end-dt").value.trim();
          if (startLocal) {
            payload.start_at = localDatetimeInputToIso(startLocal);
            if (!endLocal || endLocal <= startLocal) {
              endLocal = addHoursToLocalDatetimeInput(startLocal, 1);
            }
            payload.end_at = localDatetimeInputToIso(endLocal);
          }
        }
        payload.location = $("src-edit-location").value.trim();
      } else {
        const dueStr = $("src-edit-due-date").value.trim();
        if (dueStr) payload.due_at = dueStr;
      }
      const res = await apiPost("/api/source/update", payload);
      for (const up of res.updated_projects || []) upsertLocalProject(up);
      $("source-detail-modal").classList.add("hidden");
      showToast("已同步修改到 Google 与绑定卡片", "success");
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
    try {
      const res = await apiPost("/api/llm/parse-text-proposals", { text });
      if (res.ok && Array.isArray(res.proposals) && res.proposals.length > 0) {
        $("import-modal").classList.add("hidden");
        STATE.wechatProposals = res.proposals;
        $("wechat-proposals-sub").textContent = `从粘贴文本识别出 ${res.proposals.length} 张候选卡片，可修改/追加或删除后采纳。`;
        renderWechatProposals();
        $("wechat-proposals-modal").classList.remove("hidden");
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

// Brief manual refresh
$("btn-refresh-brief").addEventListener("click", async () => {
  const btn = $("btn-refresh-brief");
  await withButtonBusy(btn, "刷新简报中…", async () => {
    try {
      const res = await apiPost("/api/brief/refresh", {});
      if (STATE.overview && res.human_brief) {
        STATE.overview.human_brief = res.human_brief;
      }
      STATE.briefMode = "human";
      document.querySelectorAll(".btab").forEach((b) => b.classList.toggle("active", b.dataset.btab === "human"));
      renderBrief();
      saveLocalOverviewCache(STATE.overview);
      showToast(res.mode === "gemini" ? "已基于最新数据刷新实时简报" : "已生成本地实时快照简报", "success");
    } catch (err) {
      showToast(`刷新简报失败：${err.message}`, "error");
    }
  });
});

async function sendChatMessage() {
  const input = $("chat-input");
  const msg = input.value.trim();
  if (!msg) return;
  input.value = "";
  const hist = $("chat-history");
  hist.innerHTML += `<div class="chat-msg chat-user">${escapeHtml(msg)}</div>`;
  const thinking = document.createElement("div");
  thinking.className = "chat-msg chat-ai";
  thinking.textContent = "思考中…";
  hist.appendChild(thinking);
  hist.scrollTop = hist.scrollHeight;
  await withButtonBusy($("btn-send-chat"), "发送中…", async () => {
    try {
      const res = await apiPost("/api/llm/chat", { message: msg });
      thinking.textContent = res.reply || "无响应";
    } catch (err) {
      thinking.textContent = `出错：${err.message}`;
    }
  });
  hist.scrollTop = hist.scrollHeight;
}

$("btn-send-chat").addEventListener("click", sendChatMessage);
$("chat-input").addEventListener("keydown", (ev) => {
  if ((ev.ctrlKey || ev.metaKey) && ev.key === "Enter") {
    ev.preventDefault();
    sendChatMessage();
  }
});

// Boot: instant local cache paint -> background-safe server hydration
if (!hydrateFromLocalCache()) {
  renderInitialSkeletons();
}
loadOverview(false);
