const STATUS_LABEL = {
  proposed: "待纳管候选",
  in_progress: "进行中",
  needs_decision: "待拍板",
  needs_verification: "待核验",
  blocked: "卡住",
  pending: "待启动",
  done: "已完成",
  archived: "已归档",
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
  archiveFilter: "all",
  selectedSourceItem: null,
};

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
    lead: $("dispatch-lead").value || "",
    channel: $("dispatch-channel").value || "pachat",
    pachatGroup: $("dispatch-pachat-group").value || "",
    objective: $("dispatch-objective").value || "",
    promptText: $("dispatch-prompt-text").value || "",
    meta: $("gen-prompt-meta").textContent || "",
    lastGeneratedPrompt: extra.lastGeneratedPrompt !== undefined ? extra.lastGeneratedPrompt : (prev.lastGeneratedPrompt || ""),
    lastSelectedSkills: extra.lastSelectedSkills !== undefined ? extra.lastSelectedSkills : (prev.lastSelectedSkills || []),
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

function showToast(msg) {
  const el = $("toast");
  el.textContent = msg;
  el.classList.remove("hidden");
  clearTimeout(window.__toastTimer);
  window.__toastTimer = setTimeout(() => el.classList.add("hidden"), 3000);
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
  const p = (n) => String(n).padStart(2, "0");
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())}`;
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

async function sendSourceToBoard(item) {
  try {
    const res = await apiPost("/api/projects/upsert", buildSourcePayload(item));
    if (res.already_exists) {
      showToast("该事项已在工作台，已为你高亮定位");
    } else {
      showToast(`已生成卡片：${item.summary}`);
    }
    STATE.selectedProjectId = res.id;
    await loadOverview(false);
    const cardEl = document.querySelector(`[data-pid="${res.id}"]`);
    if (cardEl) cardEl.scrollIntoView({ behavior: "smooth", block: "center" });
  } catch (err) {
    showToast(`上板失败：${err.message}`);
  }
}

function buildTimelineRow(item) {
  const row = document.createElement("div");
  row.className = "tl-item";
  row.draggable = true;
  if (STATE.selectedProjectId && item.bound_project_id === STATE.selectedProjectId) {
    row.classList.add("linked-active");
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
    chk.addEventListener("click", async (ev) => {
      ev.stopPropagation();
      chk.disabled = true;
      try {
        await apiPost("/api/tasks/complete", { list_id: item.list_id, task_id: item.id });
        showToast(`已完成：${item.summary}`);
        await loadOverview(true);
      } catch (err) {
        chk.checked = false;
        chk.disabled = false;
        showToast(`完成失败：${err.message}`);
      }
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
      sendSourceToBoard(item);
    });
    act.appendChild(btn);
  }
  row.appendChild(act);

  row.addEventListener("click", () => {
    if (item.bound_project_id) {
      STATE.selectedProjectId = item.bound_project_id;
      renderTimeline();
      renderProjects();
      const cardEl = document.querySelector(`[data-pid="${item.bound_project_id}"]`);
      if (cardEl) cardEl.scrollIntoView({ behavior: "smooth", block: "center" });
    }
    openSourceDetailModal(item);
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
  $("btn-clear-filter").classList.toggle("hidden", !STATE.selectedProjectId);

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
    container.innerHTML = `<p class="meta-text" style="padding:8px 6px;">未来 14 天暂无日程或待办。</p>`;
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
    row.querySelector(`[data-accept]`).addEventListener("click", async () => {
      await apiPost("/api/projects/upsert", { action: "update", id: p.id, status: "in_progress" });
      showToast(`已纳管：${p.name}`);
      await loadOverview(false);
    });
    row.querySelector(`[data-dismiss]`).addEventListener("click", async () => {
      await apiPost("/api/projects/upsert", { action: "delete", id: p.id });
      showToast(`已忽略：${p.name}`);
      await loadOverview(false);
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
    btn.textContent = counts[id] ? `${label} ${counts[id]}` : label;
    btn.addEventListener("click", () => {
      STATE.activeCat = id;
      renderCategoryTabs();
      renderProjects();
    });
    wrap.appendChild(btn);
  };

  makeTab("all", "全部");
  for (const c of categories) makeTab(c.id, c.name);
  makeTab("archived", "已归档");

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

  const nextText = (p.next_actions || [])[0] || p.goal || "暂无待办";
  const blockerHtml = (p.blockers || []).length
    ? `<div class="card-blocker" title="${escapeHtml(p.blockers[0])}">! ${escapeHtml(p.blockers[0])}</div>`
    : "";

  const catObj = (STATE.overview?.categories || []).find((c) => c.id === p.category);
  const catLabel = catObj ? catObj.name : (p.category || "");
  const orphanHtml = p.remote_missing
    ? `<div><button class="remote-missing-badge" type="button" data-archive-orphan>远端已完成/已删 · 点此归档</button></div>`
    : "";
  const isArchivedView = p.status === "archived" || p.status === "done";
  const rightActionBtn = isArchivedView
    ? `<button class="card-hover-btn" data-restore type="button">恢复进行中</button>`
    : `<button class="card-hover-btn" data-disp type="button">派单 →</button>`;

  card.innerHTML = `
    <div class="card-top">
      <h3 class="card-title">${escapeHtml(p.name)}</h3>
      <span class="pill pill-${p.status}">${STATUS_LABEL[p.status] || p.status}</span>
    </div>
    ${dueHtml}
    ${orphanHtml}
    <div class="card-next">→ ${escapeHtml(nextText)}</div>
    ${blockerHtml}
    <div class="card-footer">
      <span>${escapeHtml(catLabel)}</span>
      <div class="card-footer-actions">
        <button class="card-hover-btn danger" data-del type="button">删除</button>
        ${rightActionBtn}
      </div>
    </div>
  `;

  if (p.remote_missing) {
    card.querySelector("[data-archive-orphan]").addEventListener("click", async (ev) => {
      ev.stopPropagation();
      await apiPost("/api/projects/upsert", { action: "update", id: p.id, status: "archived" });
      showToast(`已归档「${p.name}」`);
      await loadOverview(false);
    });
  }
  card.querySelector("[data-del]").addEventListener("click", async (ev) => {
    ev.stopPropagation();
    await deleteProjectCard(p.id, p.name);
  });
  const restoreBtn = card.querySelector("[data-restore]");
  if (restoreBtn) {
    restoreBtn.addEventListener("click", async (ev) => {
      ev.stopPropagation();
      await apiPost("/api/projects/upsert", { action: "update", id: p.id, status: "in_progress" });
      showToast(`已恢复「${p.name}」为进行中`);
      await loadOverview(false);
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
    if (STATE.archiveFilter === "done") filtered = filtered.filter((p) => p.status === "done");
    else if (STATE.archiveFilter === "archived") filtered = filtered.filter((p) => p.status === "archived");
  } else {
    filtered = filtered.filter((p) => p.status !== "archived" && p.status !== "done");
    if (STATE.activeCat !== "all") {
      filtered = filtered.filter((p) => p.category === STATE.activeCat);
    }
  }

  const q = STATE.searchQuery.trim().toLowerCase();
  if (q) {
    filtered = filtered.filter((p) =>
      `${p.name} ${p.background || ""} ${p.goal || ""} ${(p.next_actions || []).join(" ")}`.toLowerCase().includes(q)
    );
  }

  grid.innerHTML = "";
  if (STATE.activeCat === "archived") {
    const subBar = document.createElement("div");
    subBar.className = "archive-subbar";
    subBar.innerHTML = [
      { id: "all", label: "全部归档" },
      { id: "done", label: "已完成" },
      { id: "archived", label: "已手动归档" },
    ].map((f) => `<button type="button" class="tab-btn ${STATE.archiveFilter === f.id ? "active" : ""}" data-af="${f.id}">${f.label}</button>`).join("");
    subBar.querySelectorAll("[data-af]").forEach((b) => {
      b.addEventListener("click", () => {
        STATE.archiveFilter = b.dataset.af;
        renderProjects();
      });
    });
    grid.appendChild(subBar);
  }

  if (!filtered.length) {
    const emptyEl = document.createElement("p");
    emptyEl.className = "meta-text";
    emptyEl.style.padding = "8px 4px";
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
  try {
    await apiPost("/api/projects/upsert", { action: "delete", id: pid });
    if (STATE.selectedProjectId === pid) {
      STATE.selectedProjectId = null;
      $("project-drawer").classList.add("hidden");
    }
    showToast(`已删除卡片：${name}`);
    await loadOverview(false);
  } catch (err) {
    showToast(`删除失败：${err.message}`);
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
  ["edit-background", "edit-goal", "edit-next", "edit-blockers", "dispatch-objective", "dispatch-prompt-text"].forEach((id) => {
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

  $("drawer-pid").textContent = p.id;
  $("drawer-title").textContent = p.name;
  $("drawer-title").classList.remove("hidden");
  $("drawer-title-input").classList.add("hidden");
  $("drawer-title-input").value = p.name || "";

  const chip = $("drawer-bound-chip");
  if (p.linked_source) {
    const ls = p.linked_source;
    const kindName = ls.kind === "event" ? "Google 日历" : "Google Tasks";
    const badge = formatDueBadge(ls.due_at);
    chip.textContent = `已绑定 ${kindName}（${ls.source_name || ""}）${badge ? " · " + badge.label : ""}${ls.location ? " · " + ls.location : ""} ｜ 进展双向同步`;
    chip.classList.remove("hidden");
  } else {
    chip.classList.add("hidden");
  }

  $("edit-status").value = p.status || "in_progress";
  $("edit-category").value = p.category || (STATE.overview?.categories?.[0]?.id || "workbench");
  const lsKind = p.linked_source?.kind || "";
  if (lsKind === "event") {
    $("edit-time-event-row").classList.remove("hidden");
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
  } else {
    $("edit-time-event-row").classList.add("hidden");
    $("edit-time-task-row").classList.remove("hidden");
    $("edit-task-due-wrap").classList.toggle("hidden", lsKind !== "task");
    $("edit-task-due").value = lsKind === "task" ? String(p.linked_source?.due_at || "").slice(0, 10) : "";
    $("edit-deadline-date").value = String(p.deadline_at || p.linked_source?.deadline_at || "").slice(0, 10);
  }
  $("edit-background").value = p.background || "";
  $("edit-goal").value = p.goal || "";
  $("edit-workspace-dir").value = p.workspace_dir || p.local_file_path || "";
  $("quick-progress-input").value = "";
  $("edit-next").value = (p.next_actions || []).join("\n");
  $("edit-blockers").value = (p.blockers || []).join("\n");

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
        try {
          await apiPost("/api/projects/upsert", {
            action: "update",
            id: pid,
            attachments: checkedList,
          });
          showToast(`已保存参考原件（${checkedList.length} 份）`);
        } catch (err) {
          showToast(`附件保存失败：${err.message}`);
        }
      });
      attWrap.appendChild(box);
    }
  }

  const draft = STATE.dispatchDrafts[pid] || {};
  STATE.selectedAgents = Array.isArray(draft.agents) ? [...draft.agents] : ["ChatGPT"];
  $("dispatch-channel").value = draft.channel || "pachat";
  $("dispatch-objective").value = draft.objective || "";
  $("dispatch-prompt-text").value = draft.promptText || "";
  $("gen-prompt-meta").textContent = draft.meta || "";

  renderDispatchTab();
  if (draft.pachatGroup && Array.from($("dispatch-pachat-group").options).some((o) => o.value === draft.pachatGroup)) {
    $("dispatch-pachat-group").value = draft.pachatGroup;
  }
  if (draft.lead && Array.from($("dispatch-lead").options).some((o) => o.value === draft.lead)) {
    $("dispatch-lead").value = draft.lead;
  }
  switchDrawerTab(defaultTab);
  $("project-drawer").classList.remove("hidden");
  requestAnimationFrame(resizeDrawerTextareas);
  loadProjectDispatchHistory(pid);
}

["edit-background", "edit-goal", "edit-next", "edit-blockers", "dispatch-objective", "dispatch-prompt-text"].forEach((id) => {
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

["dispatch-channel", "dispatch-pachat-group", "dispatch-lead"].forEach((id) => {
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
      saveCurrentDispatchDraft();
    });
  }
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
      renderDispatchTab();
      saveCurrentDispatchDraft();
    });
    wrap.appendChild(chip);
  }

  const leadWrap = $("lead-agent-wrap");
  const leadSel = $("dispatch-lead");
  if (STATE.selectedAgents.length > 1) {
    leadWrap.classList.remove("hidden");
    const prev = leadSel.value;
    leadSel.innerHTML = STATE.selectedAgents.map((a) => `<option value="${a}">${a}（主导并回写 Google Drive）</option>`).join("");
    if (STATE.selectedAgents.includes(prev)) leadSel.value = prev;
  } else {
    leadWrap.classList.add("hidden");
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
    ? ($("dispatch-lead").value || "")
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

function updateDispatchChannelUI() {
  const ch = $("dispatch-channel").value;
  $("pachat-group-wrap").classList.toggle("hidden", ch !== "pachat");
  $("btn-send-pachat").classList.toggle("hidden", ch !== "pachat");
  $("btn-send-orca").classList.toggle("hidden", ch !== "orca");
  $("web-warning").classList.toggle("hidden", ch !== "web");
  const orcaBox = $("orca-info-box");
  orcaBox.classList.toggle("hidden", ch !== "orca");
  if (ch === "orca") {
    const st = STATE.overview?.orca_status || {};
    const resolved = resolveOrcaTarget();
    const orcaAgents = resolved.orcaAgents;
    const wsDir = ($("edit-workspace-dir")?.value || "").trim() || "默认工作台根目录";
    const statusText = st.installed
      ? `Orca v${escapeHtml(st.version || "?")}（${st.runtime_running ? "运行时已就绪" : "点击发送将自动唤醒桌面端"}）`
      : "未检测到 Orca CLI，请先安装 StablyAI.Orca";
    const targetLine = resolved.target
      ? `<div style="margin-top:4px;">直发目标（主导 Agent）：<strong>${escapeHtml(resolved.target)}</strong>；Orca 支持：${escapeHtml(orcaAgents.join(" / "))}</div>`
      : `<div style="margin-top:4px;">${escapeHtml(resolved.reason)}</div>`;
    orcaBox.innerHTML =
      `<strong>Orca 本地直发：</strong>${statusText} · <strong>原路径工作区：</strong><code>${escapeHtml(wsDir)}</code>（自动识别 Git / 普通目录，绝不执行 git init）${targetLine}`;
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

function renderSyncBadge() {
  const sync = STATE.overview?.drive_sync || {};
  const dot = $("sync-dot");
  dot.className = "sync-dot" + (sync.state === "syncing" ? " syncing" : sync.state === "error" ? " error" : "");
  const updated = STATE.overview?.updated_at || "";
  const shortTime = updated.length >= 16 ? updated.slice(11, 16) : (updated || "--:--");
  $("last-updated").textContent = shortTime;
  $("sync-status").title = `${sync.last_message || "就绪"} · 更新于 ${updated || "-"}`;

  const warnings = STATE.overview?.warnings || [];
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
    row.querySelector("[data-rename]").addEventListener("click", async () => {
      const nn = prompt(`重命名分类「${c.name}」为：`, c.name);
      if (!nn || !nn.trim()) return;
      await apiPost("/api/categories/upsert", { action: "rename", id: c.id, name: nn.trim() });
      showToast(`已重命名为：${nn.trim()}`);
      await loadOverview(false);
      renderCategoryModalList();
    });
    row.querySelector("[data-delcat]").addEventListener("click", async () => {
      if (!confirm(`删除分类「${c.name}」？其下卡片将保留并移至默认分类。`)) return;
      try {
        await apiPost("/api/categories/upsert", { action: "delete", id: c.id });
        if (STATE.activeCat === c.id) STATE.activeCat = "all";
        showToast(`已删除分类：${c.name}`);
        await loadOverview(false);
        renderCategoryModalList();
      } catch (err) {
        showToast(err.message);
      }
    });
    listEl.appendChild(row);
  }
}

async function loadOverview(force = false) {
  $("sync-dot").className = "sync-dot syncing";
  try {
    STATE.overview = await apiGet(`/api/overview?refresh=${force ? "1" : "0"}`);
    if (force) STATE.warningsDismissed = false;
    renderSyncBadge();
    renderTimeline();
    renderProposed();
    renderProjects();
    renderBrief();
  } catch (err) {
    $("sync-dot").className = "sync-dot error";
    showToast(`加载失败：${err.message}`);
  }
}

async function saveProjectEdits(extraProgress = "") {
  const pid = STATE.selectedProjectId;
  if (!pid) return;
  const p = (STATE.overview?.projects || []).find((x) => x.id === pid);
  const lsKind = p?.linked_source?.kind || "";
  const checkedAtts = Array.from(document.querySelectorAll("#detail-attachments input[type='checkbox']:checked"))
    .map((el) => el.dataset.attRef)
    .filter(Boolean);
  const wsDir = $("edit-workspace-dir").value.trim();

  const payload = {
    action: "update",
    id: pid,
    name: $("drawer-title").textContent.trim(),
    status: $("edit-status").value,
    category: $("edit-category").value,
    background: $("edit-background").value.trim(),
    goal: $("edit-goal").value.trim(),
    workspace_dir: wsDir,
    add_progress: extraProgress,
    next_actions: $("edit-next").value.split(/\r?\n/),
    blockers: $("edit-blockers").value.split(/\r?\n/),
    attachments: checkedAtts,
  };
  if (lsKind === "event") {
    const sVal = $("edit-start-time").value.trim();
    const eVal = $("edit-end-time").value.trim();
    if (sVal) payload.start_at = sVal.length === 16 ? `${sVal}:00+08:00` : sVal;
    if (eVal) payload.end_at = eVal.length === 16 ? `${eVal}:00+08:00` : eVal;
  } else {
    if (lsKind === "task") {
      payload.due_at = $("edit-task-due").value.trim();
    }
    payload.deadline_at = $("edit-deadline-date").value.trim();
  }

  await apiPost("/api/projects/upsert", payload);
  showToast("已保存并同步 Drive（含绑定日程与时间）");
  await loadOverview(false);
  openProjectDrawer(pid, "progress");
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
  el.addEventListener("click", () => $(el.dataset.close).classList.add("hidden"));
});

document.addEventListener("keydown", (ev) => {
  if (ev.key === "Escape") {
    ["project-drawer", "brief-drawer", "chat-drawer", "new-modal", "cat-modal", "wechat-proposals-modal", "wechat-logs-modal", "source-detail-modal", "paste-text-modal"].forEach((id) => {
      const el = $(id);
      if (el) el.classList.add("hidden");
    });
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
  if (!pid) return;
  titleEl.textContent = newName;
  try {
    await apiPost("/api/projects/upsert", { action: "update", id: pid, name: newName });
    showToast("已重命名并同步 Drive（含绑定日程）");
    await loadOverview(false);
    openProjectDrawer(pid, "progress");
  } catch (err) {
    titleEl.textContent = oldName;
    showToast(`重命名失败：${err.message}`);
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
  btn.disabled = true;
  btn.textContent = "选择中…";
  try {
    const res = await apiPost("/api/system/pick-folder", {});
    if (res.ok && res.path) {
      $("edit-workspace-dir").value = res.path;
      await saveProjectEdits("");
    } else if (res.error) {
      showToast(res.error);
    }
  } catch (err) {
    showToast(`选文件夹失败：${err.message}`);
  } finally {
    btn.disabled = false;
    btn.textContent = "选文件夹";
  }
});

$("btn-copy-workspace").addEventListener("click", async () => {
  const path = $("edit-workspace-dir").value.trim();
  if (!path) return showToast("工作区目录为空");
  await navigator.clipboard.writeText(path);
  showToast("已复制工作区路径");
});

$("btn-open-workspace").addEventListener("click", async () => {
  const path = $("edit-workspace-dir").value.trim();
  if (!path) return showToast("请先填写或选择工作区目录");
  try {
    await apiPost("/api/system/open-path", { path });
  } catch (err) {
    showToast(`打开失败：${err.message}`);
  }
});

// Link local reference attachments (zero-copy original path)
$("btn-link-local-att").addEventListener("click", async () => {
  const pid = STATE.selectedProjectId;
  if (!pid) return;
  const btn = $("btn-link-local-att");
  btn.disabled = true;
  btn.textContent = "选择中…";
  try {
    const pick = await apiPost("/api/system/pick-files", {});
    if (!pick.ok) {
      if (pick.error) showToast(pick.error);
      return;
    }
    if (!pick.files?.length) return;
    const res = await apiPost("/api/attachments/link-local", {
      project_id: pid,
      files: pick.files,
    });
    if (res.suggested_workspace_dir) {
      showToast(`已关联 ${res.added.length} 份原路径文件，并自动设置工作区为母文件夹`);
    } else {
      showToast(`已关联 ${res.added.length} 份原路径参考文件（零拷贝）`);
    }
    await loadOverview(false);
    openProjectDrawer(pid, "progress");
  } catch (err) {
    showToast(`关联失败：${err.message}`);
  } finally {
    btn.disabled = false;
    btn.textContent = "+ 添加本机文件（原路径）";
  }
});

$("btn-reanalyze-wechat").addEventListener("click", async () => {
  const listEl = $("wechat-logs-list");
  listEl.innerHTML = `<div class="meta-text">正在读取最近增量微信记录…</div>`;
  $("wechat-logs-modal").classList.remove("hidden");
  try {
    const res = await apiGet("/api/wechat/recent-logs");
    const logs = res.logs || [];
    if (!logs.length) {
      listEl.innerHTML = `<div class="meta-text">暂无增量微信记录，请先点击「采集微信」。</div>`;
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
        <button class="btn btn-primary btn-sm">AI 识别</button>
      `;
      row.querySelector("button").addEventListener("click", async (ev) => {
        const b = ev.currentTarget;
        b.disabled = true;
        b.textContent = "分析中…";
        try {
          const aiRes = await apiPost("/api/wechat/analyze-proposals", { md_path: lg.md_path });
          $("wechat-logs-modal").classList.add("hidden");
          if (aiRes.ok && Array.isArray(aiRes.proposals) && aiRes.proposals.length > 0) {
            STATE.wechatProposals = aiRes.proposals;
            $("wechat-proposals-sub").textContent = `已从 ${lg.filename} 识别出 ${aiRes.proposals.length} 张候选卡片，可修改/删除并补充「本地文件路径：」后采纳。`;
            renderWechatProposals();
            $("wechat-proposals-modal").classList.remove("hidden");
          } else if (aiRes.ok) {
            showToast(`${lg.filename} 中无新增待办或日程`);
          } else {
            showToast(`AI 识别失败：${aiRes.error || "LLM 暂不可用"}`);
          }
        } catch (err) {
          showToast(`AI 识别出错：${err.message}`);
        } finally {
          b.disabled = false;
          b.textContent = "AI 识别";
        }
      });
      listEl.appendChild(row);
    }
  } catch (err) {
    listEl.innerHTML = `<div class="meta-text">读取失败：${escapeHtml(err.message)}</div>`;
  }
});

$("btn-clear-filter").addEventListener("click", () => {
  STATE.selectedProjectId = null;
  renderTimeline();
  renderProjects();
});

document.querySelectorAll(".dtab").forEach((btn) => {
  btn.addEventListener("click", () => switchDrawerTab(btn.dataset.dtab));
});

document.querySelectorAll(".btab").forEach((btn) => {
  btn.addEventListener("click", () => {
    document.querySelectorAll(".btab").forEach((b) => b.classList.remove("active"));
    btn.classList.add("active");
    STATE.briefMode = btn.dataset.btab;
    renderBrief();
  });
});

$("dispatch-channel").addEventListener("change", updateDispatchChannelUI);
$("btn-refresh").addEventListener("click", () => loadOverview(true));
$("btn-retry-warnings").addEventListener("click", () => loadOverview(true));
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
            <span>[背景]</span>
            <input type="text" class="prop-bg" value="${escapeHtml(p.background || "")}" />
          </label>
          <label class="proposal-field">
            <span>地点（日历可选）</span>
            <input type="text" class="prop-location" value="${escapeHtml(p.location || "")}" />
          </label>
        </div>
        <label class="proposal-field">
          <span>${isAppend ? "要追加的进展内容" : "[目标]"}</span>
          <input type="text" class="prop-goal" value="${escapeHtml(p.goal || "")}" />
        </label>
        <div class="proposal-grid-2">
          <label class="proposal-field">
            <span>[进展]（每行一条）</span>
            <textarea class="prop-progress" rows="2">${escapeHtml((p.progress || []).join("\n"))}</textarea>
          </label>
          <label class="proposal-field">
            <span>[卡点]</span>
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
      btn.disabled = true;
      btn.textContent = "同步中…";
      try {
        const res = await apiPost("/api/wechat/adopt-proposals", { proposals: [item] });
        if (res.adopted && res.adopted.length) {
          STATE.wechatProposals.splice(idx, 1);
          renderWechatProposals();
          await loadOverview(true);
          showToast(`已采纳「${item.summary}」并同步至左栏与 Google`);
          if (!STATE.wechatProposals.length) {
            $("wechat-proposals-modal").classList.add("hidden");
          }
        } else {
          showToast(`采纳失败：${(res.errors || []).join("；") || "未知错误"}`);
        }
      } catch (err) {
        showToast(`采纳失败：${err.message}`);
      } finally {
        btn.disabled = false;
        btn.textContent = "采纳此卡";
      }
    });
  });
}

$("btn-adopt-all-proposals").addEventListener("click", async () => {
  syncProposalInputsToState();
  if (!STATE.wechatProposals.length) return;
  const btn = $("btn-adopt-all-proposals");
  btn.disabled = true;
  btn.textContent = "同步到 Google 中…";
  try {
    const res = await apiPost("/api/wechat/adopt-proposals", { proposals: STATE.wechatProposals });
    const okCount = (res.adopted || []).length;
    const errList = res.errors || [];
    if (okCount > 0) {
      await loadOverview(true);
    }
    if (!errList.length) {
      STATE.wechatProposals = [];
      $("wechat-proposals-modal").classList.add("hidden");
      showToast(`已全部采纳 ${okCount} 张卡片，并同步至左栏与 Google 日历/Tasks`);
    } else {
      const adoptedSummaries = new Set((res.adopted || []).map((a) => a.summary));
      STATE.wechatProposals = STATE.wechatProposals.filter((p) => !adoptedSummaries.has(p.summary));
      renderWechatProposals();
      showToast(`成功 ${okCount} 张，失败 ${errList.length} 张：${errList[0]}`);
    }
  } catch (err) {
    showToast(`批量采纳失败：${err.message}`);
  } finally {
    btn.disabled = false;
    btn.textContent = "全部采纳并同步 Google";
  }
});

$("btn-collect").addEventListener("click", async () => {
  const btn = $("btn-collect");
  btn.disabled = true;
  btn.textContent = "采集中…";
  try {
    const res = await apiPost("/api/collect/wechat", {});
    showToast(`采集完成：主归档 ${res.total_messages} 条，附件 ${res.attachments_summary?.eligible_extracted || 0} 份`);
    await loadOverview(false);
    if (res.total_messages > 0 && res.md_path) {
      btn.textContent = "AI 分析中…";
      const aiRes = await apiPost("/api/wechat/analyze-proposals", { md_path: res.md_path });
      if (aiRes.ok && Array.isArray(aiRes.proposals) && aiRes.proposals.length > 0) {
        STATE.wechatProposals = aiRes.proposals;
        $("wechat-proposals-sub").textContent = `本次从增量微信记录识别出 ${aiRes.proposals.length} 张候选卡片，可修改/删除并补充「本地文件路径：」后采纳。`;
        renderWechatProposals();
        $("wechat-proposals-modal").classList.remove("hidden");
      } else if (aiRes.ok) {
        showToast("AI 分析完成：本次增量记录无新增待办或日程");
      } else {
        showToast(`AI 识别跳过：${aiRes.error || "LLM 暂不可用"}`);
      }
    }
  } catch (err) {
    showToast(`采集出错：${err.message}`);
  } finally {
    btn.disabled = false;
    btn.textContent = "采集微信";
  }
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
  if (!name) return showToast("请输入分类名称");
  try {
    await apiPost("/api/categories/upsert", { action: "create", name });
    $("new-cat-name").value = "";
    showToast(`已新增分类：${name}`);
    await loadOverview(false);
    renderCategoryModalList();
  } catch (err) {
    showToast(err.message);
  }
});

$("btn-quick-progress").addEventListener("click", async () => {
  const text = $("quick-progress-input").value.trim();
  if (!text) return showToast("请输入进展内容");
  try {
    await saveProjectEdits(text);
  } catch (err) {
    showToast(`记录失败：${err.message}`);
  }
});

$("quick-progress-input").addEventListener("keydown", async (ev) => {
  if (ev.key === "Enter") {
    ev.preventDefault();
    $("btn-quick-progress").click();
  }
});

$("btn-save-project").addEventListener("click", async () => {
  try {
    await saveProjectEdits($("quick-progress-input").value.trim());
  } catch (err) {
    showToast(`保存失败：${err.message}`);
  }
});

$("btn-archive-project").addEventListener("click", async () => {
  const pid = STATE.selectedProjectId;
  if (!pid) return;
  await apiPost("/api/projects/upsert", { action: "update", id: pid, status: "archived" });
  $("project-drawer").classList.add("hidden");
  showToast("已归档结项并同步 Drive");
  await loadOverview(false);
});

$("btn-delete-project").addEventListener("click", async () => {
  const pid = STATE.selectedProjectId;
  if (!pid) return;
  const p = (STATE.overview?.projects || []).find((x) => x.id === pid);
  await deleteProjectCard(pid, p?.name || pid);
});

$("btn-create-project").addEventListener("click", async () => {
  const name = $("new-name").value.trim();
  if (!name) return showToast("请输入事务名称");
  await apiPost("/api/projects/upsert", {
    action: "create",
    name,
    category: $("new-category").value,
    status: $("new-status").value,
    background: $("new-background").value.trim(),
    goal: $("new-goal").value.trim(),
    next_actions: $("new-next").value.split(/\r?\n/),
  });
  $("new-modal").classList.add("hidden");
  $("new-name").value = "";
  $("new-background").value = "";
  $("new-goal").value = "";
  $("new-next").value = "";
  showToast("已创建新事务并同步 Drive");
  await loadOverview(false);
});

$("btn-gen-prompt").addEventListener("click", async () => {
  if (!STATE.selectedAgents.length) return showToast("请先勾选至少 1 个 Agent");
  const btn = $("btn-gen-prompt");
  btn.disabled = true;
  btn.textContent = "生成中…";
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
    });
    $("dispatch-prompt-text").value = res.prompt || "";
    autoResizeTextarea($("dispatch-prompt-text"));
    const modelLabel = res.model_used || (res.mode === "gemini_cli" ? "Gemini" : "本地标准模板");
    const meta = res.mode === "gemini_cli"
      ? `${modelLabel} 生成 · 匹配技能: ${(res.matched_skills || []).join(", ") || "无"}`
      : "已按事务画像与选定附件拼装提示词";
    $("gen-prompt-meta").textContent = meta;
    saveCurrentDispatchDraft(STATE.selectedProjectId, {
      lastGeneratedPrompt: res.prompt || "",
      lastSelectedSkills: res.matched_skills || [],
    });
  } catch (err) {
    showToast(`生成失败：${err.message}`);
  } finally {
    btn.disabled = false;
    btn.textContent = "生成派单提示词";
  }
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
  const query = new URLSearchParams({project_id: pid, dispatch_id: btn.dataset.orcaDispatch});
  btn.disabled = true;
  try {
    const res = await apiGet(`/api/orca/dispatch-status?${query}`);
    const states = {working: "运行中", blocked: "受阻", waiting: "等待输入", done: "本轮结束", unknown: "未知"};
    const terminals = {running: "终端运行中", exited: "终端已退出", unknown: "终端状态未知"};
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
      submit.disabled = true;
      try {
        await apiPost("/api/projects/upsert", {
          action: "update", actor: "agent", id: pid,
          add_progress: `Orca ${btn.dataset.orcaDispatch}：${progress}`,
        });
        field.value = "";
        showToast("已追加到卡片进展");
        await loadOverview(false);
        if (STATE.selectedProjectId === pid) {
          const items = STATE.overview?.projects.find((project) => project.id === pid)?.completed || [];
          $("completed-count").textContent = items.length;
          $("detail-completed").innerHTML = items.map((item) => `<li>${escapeHtml(item)}</li>`).join("") || "<li>暂无记录</li>";
        }
      } catch (err) {
        showToast(`回填失败：${err.message}`);
      } finally {
        submit.disabled = false;
      }
    });
  } catch (err) {
    box.textContent = `读取 Orca 会话失败：${err.message}`;
  } finally {
    btn.disabled = false;
  }
}

$("btn-send-pachat").addEventListener("click", async () => {
  const prompt = $("dispatch-prompt-text").value.trim();
  if (!prompt) return showToast("请先生成或填写提示词");
  if (!STATE.selectedAgents.length) return showToast("请至少勾选 1 个目标 Agent");
  const pid = STATE.selectedProjectId;
  const draft = STATE.dispatchDrafts[pid] || {};
  const checkedAtts = Array.from(document.querySelectorAll("#detail-attachments input[type='checkbox']:checked"))
    .map((el) => el.dataset.attRef)
    .filter(Boolean);
  const btn = $("btn-send-pachat");
  btn.disabled = true;
  btn.textContent = "发送中…";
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
    });
    showToast(`已发送到 Pachat (seq ${res.seq})，已 @ ${(res.mentioned || []).join(", ")} 并沉淀历史`);
    loadProjectDispatchHistory(pid);
  } catch (err) {
    showToast(`发送失败：${err.message}`);
  } finally {
    btn.disabled = false;
    btn.textContent = "发送到 Pachat";
  }
});

$("btn-send-orca").addEventListener("click", async () => {
  const prompt = $("dispatch-prompt-text").value.trim();
  if (!prompt) return showToast("请先生成或填写提示词");
  const resolved = resolveOrcaTarget();
  if (!resolved.target) return showToast(resolved.reason || "无法确定 Orca 直发目标 Agent");
  const pid = STATE.selectedProjectId;
  const draft = STATE.dispatchDrafts[pid] || {};
  const checkedAtts = Array.from(document.querySelectorAll("#detail-attachments input[type='checkbox']:checked"))
    .map((el) => el.dataset.attRef)
    .filter(Boolean);
  const wsDir = ($("edit-workspace-dir")?.value || "").trim();
  const btn = $("btn-send-orca");
  btn.disabled = true;
  btn.textContent = "正在拉起 Orca…";
  try {
    const res = await apiPost("/api/dispatch/orca", {
      project_id: pid,
      workspace_dir: wsDir,
      agents: [resolved.target],
      lead_agent: resolved.target,
      selected_skills: draft.lastSelectedSkills || [],
      attachments: checkedAtts,
      generated_prompt: draft.lastGeneratedPrompt || "",
      prompt,
    });
    const modeLabel = res.workspace_mode === "git" ? "Git 仓库" : "原生普通目录";
    showToast(`已通过 Orca 拉起 ${res.agent}（${modeLabel} · ${res.dispatch_id}）`);
    loadProjectDispatchHistory(pid);
    await loadOverview(false);
  } catch (err) {
    showToast(`Orca 派单失败：${err.message}`);
  } finally {
    btn.disabled = false;
    btn.textContent = "发送到 Orca";
  }
});

$("btn-copy-prompt").addEventListener("click", async () => {
  const text = $("dispatch-prompt-text").value;
  if (!text) return showToast("提示词为空");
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
    });
    loadProjectDispatchHistory(pid);
    showToast("已复制到剪贴板并沉淀派单历史（同步 Drive）");
  } catch {
    showToast("已复制到剪贴板");
  }
});

// Left timeline source detail modal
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
  $("btn-src-board").textContent = item.bound_project_id ? "打开已绑定卡片" : "上板生成卡片";
  $("source-detail-modal").classList.remove("hidden");
}

$("btn-src-save").addEventListener("click", async () => {
  const item = STATE.selectedSourceItem;
  if (!item) return;
  const btn = $("btn-src-save");
  btn.disabled = true;
  btn.textContent = "保存中…";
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
    await apiPost("/api/source/update", payload);
    $("source-detail-modal").classList.add("hidden");
    showToast("已同步修改到 Google 与绑定卡片");
    await loadOverview(true);
  } catch (err) {
    showToast(`保存失败：${err.message}`);
  } finally {
    btn.disabled = false;
    btn.textContent = "保存修改到 Google";
  }
});

$("btn-src-complete").addEventListener("click", async () => {
  const item = STATE.selectedSourceItem;
  if (!item || item.kind !== "task") return;
  try {
    await apiPost("/api/tasks/complete", { list_id: item.list_id, task_id: item.id });
    $("source-detail-modal").classList.add("hidden");
    showToast(`已完成：${item.summary}`);
    await loadOverview(true);
  } catch (err) {
    showToast(`完成失败：${err.message}`);
  }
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

// Paste text AI card creation
$("btn-paste-create").addEventListener("click", () => {
  $("paste-source-text").value = "";
  const errBox = $("paste-error-msg");
  if (errBox) {
    errBox.textContent = "";
    errBox.classList.add("hidden");
  }
  $("paste-text-modal").classList.remove("hidden");
  $("paste-source-text").focus();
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
    showToast(msg);
  };
  if (errBox) {
    errBox.textContent = "";
    errBox.classList.add("hidden");
  }
  if (!text) return showPasteErr("请先粘贴或输入文字内容");
  const btn = $("btn-run-paste-parse");
  btn.disabled = true;
  btn.textContent = "AI 识别中…";
  try {
    const res = await apiPost("/api/llm/parse-text-proposals", { text });
    if (res.ok && Array.isArray(res.proposals) && res.proposals.length > 0) {
      $("paste-text-modal").classList.add("hidden");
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
  } finally {
    btn.disabled = false;
    btn.textContent = "AI 识别候选卡";
  }
});

// Brief manual refresh
$("btn-refresh-brief").addEventListener("click", async () => {
  const btn = $("btn-refresh-brief");
  btn.disabled = true;
  btn.textContent = "刷新简报中…";
  try {
    const res = await apiPost("/api/brief/refresh", {});
    if (STATE.overview && res.human_brief) {
      STATE.overview.human_brief = res.human_brief;
    }
    STATE.briefMode = "human";
    document.querySelectorAll(".btab").forEach((b) => b.classList.toggle("active", b.dataset.btab === "human"));
    renderBrief();
    showToast(res.mode === "gemini" ? "已基于最新数据刷新实时简报" : "已生成本地实时快照简报");
  } catch (err) {
    showToast(`刷新简报失败：${err.message}`);
  } finally {
    btn.disabled = false;
    btn.textContent = "立即刷新简报";
  }
});

$("btn-save-handoff").addEventListener("click", async () => {
  const content = $("handoff-content").value.trim();
  if (!content) return showToast("请先粘贴外部 Agent 的产出内容");
  try {
    await apiPost("/api/handoff/save", {
      project_id: STATE.selectedProjectId,
      agent: $("handoff-agent").value,
      content,
      append_progress: $("handoff-append").checked,
    });
    $("handoff-content").value = "";
    showToast("外部结果已归档并同步 Drive");
    await loadOverview(false);
    openProjectDrawer(STATE.selectedProjectId, "dispatch");
  } catch (err) {
    showToast(`归档失败：${err.message}`);
  }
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
  try {
    const res = await apiPost("/api/llm/chat", { message: msg });
    thinking.textContent = res.reply || "无响应";
  } catch (err) {
    thinking.textContent = `出错：${err.message}`;
  }
  hist.scrollTop = hist.scrollHeight;
}

$("btn-send-chat").addEventListener("click", sendChatMessage);
$("chat-input").addEventListener("keydown", (ev) => {
  if ((ev.ctrlKey || ev.metaKey) && ev.key === "Enter") {
    ev.preventDefault();
    sendChatMessage();
  }
});

loadOverview(false);
