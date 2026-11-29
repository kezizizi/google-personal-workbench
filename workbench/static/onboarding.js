const byId = (id) => document.getElementById(id);
const dialog = byId("installation-dialog");
const screen = byId("setup-screen");
const steps = ["欢迎", "1 消息来源", "2 AI 与分工", "3 日程与云盘", "4 首次体验"];
const meeting = "周三项目复盘会准备";
const notice = "周三下午两点开项目复盘会，请提前整理上周数据对比，会后把结论发到群里。";
const milestones = [
  "已生成事务卡：周三项目复盘会准备",
  "已按你的分工生成结构化派单提示词",
  "已模拟回收执行结果并写入卡片进展",
];
const providers = ["DeepSeek", "Gemini", "OpenAI 兼容", "Coding Plan"];
const roles = {
  code: ["写代码与改工程", {Codex: "Codex CLI", "Claude Code": "Claude Code", Cursor: "Cursor"}],
  writing: ["写文案与做策划", {Gemini: "Gemini", Claude: "Claude", DeepSeek: "DeepSeek"}],
  research: ["查资料与整理汇总", {DeepSeek: "DeepSeek", Gemini: "Gemini", Kimi: "Kimi"}],
};
const frequencies = {manual: "仅手动", two_hours: "每两小时", morning_evening: "早晚各一次"};
const services = {calendar: "授权谷歌日历", tasks: "授权 Tasks", drive: "授权云盘"};
const sample = "ONBOARDING-MEETING";
let state;
let drafts = {};
let progress = 0;

function escape(text) {
  return String(text ?? "").replace(/[&<>"']/g, (c) => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
  })[c]);
}

async function request(path, body) {
  const response = await fetch(path, body === undefined ? {} : {
    method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify(body),
  });
  const payload = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(payload.error || response.statusText);
  return payload;
}

function action(id, callback, status = "setup-status") {
  const control = byId(id);
  control.onclick = async () => {
    control.disabled = true;
    try {
      await callback();
    } catch (error) {
      const target = byId(status);
      if (target) target.textContent = error.message;
    } finally {
      control.disabled = false;
    }
  };
}

function chips(name, options, chosen) {
  return Object.entries(options).map(([value, label]) =>
    `<label class="paper-chip"><input type="radio" name="${name}" value="${escape(value)}"
      ${value === chosen ? "checked" : ""}><span>${escape(label)}</span></label>`).join("");
}

function option(name, value, current, title, description, disabled = false) {
  return `<label class="paper-option"><input type="radio" name="${name}" value="${value}"
    ${current === value ? "checked" : ""} ${disabled ? "disabled" : ""}>
    <span><strong>${title}</strong>${description ? `<span class="paper-option-copy">${description}</span>` : ""}</span></label>`;
}

function value(name) {
  return screen.querySelector(`[name="${name}"]:checked`)?.value || "";
}

function paperCard(title, blocks) {
  return `<article class="paper-card"><h2>${title}</h2><dl>${blocks.map(([label, detail, active]) =>
    `<div${active ? ' class="paper-progress"' : ""}><dt>${label}</dt><dd>${detail}</dd></div>`).join("")}</dl></article>`;
}

function sampleCard(done = false) {
  return paperCard(meeting, [
    ["背景", "周三下午两点开项目复盘会"],
    ["目标", "请提前整理上周数据对比，会后把结论发到群里。"],
    ["进展", done ? milestones[2] : '<span class="paper-rule"></span>', done],
    ["卡点", '<span class="paper-rule"></span>'],
  ]);
}

function preview(step) {
  let content = sampleCard();
  if (step === 1) {
    const automated = value("source") === "wechat";
    content = `<div class="paper-preview-flow"><div class="paper-inset">
      ${automated ? "微信消息自动变成候选卡片" : "粘贴一段话变成事务卡"}
      <blockquote>${notice}</blockquote></div><span class="paper-arrow" aria-hidden="true">↓</span>${sampleCard()}</div>`;
  } else if (step === 2) {
    const blocks = Object.entries(roles).map(([id, [title, agents]]) => {
      const chosen = value(id);
      const label = Object.keys(agents).find(name => agents[name] === chosen);
      return [title, label || "手动复制"];
    });
    content = paperCard("一键派单效果预览", blocks);
  } else if (step === 3) {
    content = value("schedule") === "google"
      ? paperCard("连接谷歌日历与云盘", [["日程", "与谷歌日历双向同步"], ["Tasks", "待办双向同步"], ["云盘", "备份到云端"]])
      : paperCard("本机日程", [["周三 14:00", "周三项目复盘会准备"], ["周三 18:00", "把复盘结论发到群里"]]);
  } else if (step === 4) {
    content = progress ? sampleCard(progress === 3) : `<blockquote class="paper-inset">${notice}</blockquote>`;
  }
  byId("setup-preview").innerHTML = content;
}

function setBackgroundInert(inert) {
  for (const element of document.body.children) {
    if (element !== screen && element.tagName !== "SCRIPT") element.inert = inert;
  }
}

function frame(step, title, subtitle, body, next, secondary = "") {
  screen.innerHTML = `<header class="setup-header">
    <ol class="setup-steps">${steps.map((name, index) =>
      `<li${index === step ? ' aria-current="step"' : ""}>${name}</li>`).join("")}</ol>
    <button class="paper-link" id="setup-geek" type="button" aria-expanded="false">极客自定义</button>
  </header><div class="setup-layout">
    <main class="setup-form"><h1 id="setup-title" tabindex="-1">${title}</h1>
      <p class="setup-subtitle">${subtitle}</p>${body}
      <p id="setup-status" role="status"></p>
      <footer class="paper-actions">
        ${secondary ? `<button class="paper-button" id="setup-back" type="button">${secondary}</button>` : ""}
        <button class="paper-button primary" id="setup-next" type="button">${next}</button>
      </footer>
    </main><aside id="setup-preview"></aside>
  </div>`;
  dialog.close();
  screen.hidden = false;
  setBackgroundInert(true);
  screen.scrollTop = 0;
  byId("setup-title").focus({preventScroll: true});
  byId("setup-geek").onclick = () => {
    if (step !== 2) {
      render(2, step);
      byId("setup-geek").click();
      return;
    }
    const advanced = byId("setup-advanced");
    advanced.open = !advanced.open;
    if (advanced.open) advanced.scrollIntoView({block: "nearest"});
  };
  preview(step);
}

function welcome() {
  const benefits = [
    ["收进微信与日常待办", "零散消息自动整理成结构化事务卡"],
    ["一键派给顺手的 AI", "写代码、写文案、查资料各有专属助手"],
    ["定时产出每日简报", "每天自动汇总进度与截止提醒"],
  ];
  frame(0, "把散落的消息理成秩序，让 AI 替你跑完第一步", "专为多线事务打造，2 分钟完成本机配置",
    `<ul class="setup-benefits">${benefits.map(([title, desc]) =>
      `<li><strong>${title}</strong><span>${desc}</span></li>`).join("")}</ul>`,
    "开始 2 分钟配置", "先直接看工作台");
  action("setup-next", () => render(1));
  action("setup-back", finish);
}

function messages() {
  const settings = state.settings;
  const current = drafts.source || settings.message_source || (settings.step && !settings.wechat ? "manual" : "wechat");
  const status = state.wechat_available ? '<span class="paper-success">微信采集工具已就绪</span>'
    : '<a href="https://github.com/chaunsin/wechat-cli" target="_blank" rel="noopener noreferrer">尚未安装采集工具，可先用下方手动模式，或点此查看安装指南</a>';
  frame(1, "平时工作消息主要来自哪里", "选一种方式开始，之后随时可改", `
    <div class="setup-options">
      <div class="paper-message-option">${option("source", "wechat", current, "自动整理微信待办", "定时扫描微信消息，自动生成候选卡片与日报")}
        <div class="paper-option-settings" id="wechat-settings">
          <div class="paper-chips">${chips("frequency", frequencies, drafts.frequency || settings.frequency || "morning_evening")}</div>
          <p class="paper-option-status">${status}</p>
        </div>
      </div>
      ${option("source", "manual", current, "先用手动建卡与粘贴", "不连微信，直接粘贴聊天记录让 AI 提取待办")}
    </div>`, "下一步，连接 AI");
  const update = () => {
    drafts.source = value("source");
    drafts.frequency = value("frequency");
    byId("wechat-settings").hidden = drafts.source !== "wechat";
    preview(1);
  };
  update();
  screen.querySelector(".setup-options").onchange = update;
  action("setup-next", async () => {
    await request("/api/setup/messages", {wechat: drafts.source === "wechat", frequency: drafts.frequency, automation: true});
    render(2);
  });
}

function ai(returnStep) {
  const settings = state.settings;
  const input = drafts.ai || {
    provider: settings.provider || (settings.builtin_provider === "ChatGPT" ? "OpenAI 兼容" : settings.builtin_provider) || "DeepSeek",
    routes: Object.fromEntries(Object.entries(roles).map(([id, [, agents]]) => {
      const saved = state.routing[id]?.agent || state.preset[id];
      return [id, Object.values(agents).includes(saved) ? saved : ""];
    })),
    models: Object.fromEntries(Object.keys(roles).map(id => [id, state.routing[id]?.model || ""])),
    delivery: settings.orca && state.orca_available ? "orca" : "local",
    builtin: settings.builtin_provider || "",
    model: settings.builtin_model || "",
    endpoint: settings.custom_api || "",
  };
  const orcaHint = state.orca_available ? "已检测到 Orca，可直接自动派单"
    : '<a class="paper-download" href="https://github.com/stablyai/orca/releases/latest/download/orca-windows-setup.exe" target="_blank" rel="noopener noreferrer">尚未安装 Orca，点此一键下载并按引导登录模型</a>';
  const orcaOption = option("delivery", "orca", input.delivery, "连接 Orca 自动派单", orcaHint, !state.orca_available);
  const available = Object.keys(state.catalog).filter(key => state.catalog[key]);
  frame(2, "连接你的 AI 助手", "填入常用模型密钥，并为不同任务指定顺手的助手", `
    <section class="paper-section">
      <h2>填入主力模型密钥</h2>
      <div class="paper-chips">${chips("provider", Object.fromEntries(providers.map(key => [key, key])), input.provider)}</div>
      <form id="setup-key-form" class="paper-key-form">
        <label>API 密钥<input type="password" id="setup-key" autocomplete="off" maxlength="4096"></label>
        <button class="paper-button" id="setup-test" type="submit">测试并保存</button>
      </form>
      <button class="paper-link" id="setup-skip-key" type="button">先跳过，稍后再填</button>
    </section>
    <section class="paper-section" id="setup-roles">
      ${Object.entries(roles).map(([id, [title, agents]]) => `<fieldset><legend>${title}</legend>
        <div class="paper-chips">${chips(id, {...Object.fromEntries(Object.entries(agents).map(([label, key]) => [key, label])), "": "手动复制"}, input.routes[id])}</div></fieldset>`).join("")}
    </section>
    <section class="paper-section">
      <h2>任务派发方式</h2>
      <div class="paper-two">
        ${option("delivery", "local", input.delivery, "仅本机辅助", "一键生成提示词，复制给任意 AI")}
        <div class="paper-orca-option">${orcaOption}</div>
      </div>
    </section>
    <details id="setup-advanced" class="paper-section"><summary>极客自定义</summary>
      ${Object.entries(roles).map(([id, [title]]) => `<label>${title} · 具体模型 ID
        <input id="model-${id}" maxlength="100" value="${escape(input.models[id])}"></label>`).join("")}
      <label>自定义接口地址<input id="setup-endpoint" type="url" value="${escape(input.endpoint)}"></label>
      <label>内置简报模型<select id="setup-builtin"><option value=""></option>
        ${available.map(key => `<option ${key === input.builtin ? "selected" : ""}>${escape(key)}</option>`).join("")}</select></label>
      <label>具体模型 ID<input id="setup-builtin-model" maxlength="100" value="${escape(input.model)}"></label>
    </details>`, "下一步，设置日程", "上一步");
  const update = () => {
    const routes = Object.fromEntries(Object.keys(roles).map(id => [id, value(id)]));
    const models = Object.fromEntries(Object.keys(roles).map(id => [
      id, routes[id] === input.routes[id] ? byId("model-" + id).value : "",
    ]));
    for (const [id, model] of Object.entries(models)) byId("model-" + id).value = model;
    Object.assign(input, {
      routes, models, provider: value("provider") || input.provider, delivery: value("delivery"),
      builtin: byId("setup-builtin").value, model: byId("setup-builtin-model").value.trim(),
      endpoint: byId("setup-endpoint").value.trim(),
    });
    drafts.ai = input;
    preview(2);
  };
  screen.querySelector(".setup-form").onchange = update;
  const advanced = byId("setup-advanced");
  advanced.ontoggle = () => byId("setup-geek").setAttribute("aria-expanded", String(advanced.open));
  byId("setup-key-form").onsubmit = async event => {
    event.preventDefault();
    update();
    const key = byId("setup-key");
    const button = byId("setup-test");
    button.disabled = true;
    try {
      const result = await request("/api/setup/credential", {
        provider: input.provider, key: key.value.trim(),
        ...(["OpenAI 兼容", "Coding Plan"].includes(input.provider) ? {custom_api: input.endpoint} : {}),
      });
      key.value = "";
      byId("setup-status").textContent = result.saved ? "已就绪" : "";
      if (result.saved && !input.builtin) {
        byId("setup-builtin").value = input.provider;
        update();
      }
    } catch (error) {
      byId("setup-status").textContent = error.message;
    } finally {
      button.disabled = false;
    }
  };
  byId("setup-skip-key").onclick = () => {
    byId("setup-key").value = "";
    byId("setup-status").textContent = "";
    byId("setup-roles").scrollIntoView({block: "nearest"});
    screen.querySelector('[name="code"]:checked')?.focus();
  };
  action("setup-back", () => { update(); render(returnStep ?? 1); });
  action("setup-next", async () => {
    update();
    if (!byId("setup-endpoint").reportValidity()) { advanced.open = true; return; }
    const routing = Object.fromEntries(Object.keys(roles).map(id => [id, {agent: input.routes[id], model: input.models[id]}]));
    await request("/api/setup/ai", {
      provider: input.provider, selected: [input.provider, input.builtin, ...Object.values(input.routes)],
      routing, preserve_routes: true, builtin_provider: input.builtin, builtin_model: input.model,
      custom_api: input.endpoint, orca: input.delivery === "orca",
    });
    render(returnStep ?? 3);
  });
}

function scheduleStep() {
  const current = drafts.schedule || state.settings.schedule_mode ||
    (Object.values(state.settings.google || {}).some(Boolean) ? "google" : "local");
  frame(3, "选择日程与文件存放方式", "没有外部网络也能用本地日程直接跑通", `
    <div class="paper-two">
      ${option("schedule", "local", current, "先用本地日程", "数据全留在本机，开箱即用，随时可再接谷歌账号 <span class='paper-success'>已就绪</span>")}
      ${option("schedule", "google", current, "连接谷歌日历与云盘", "双向同步日程、Tasks 待办与云端备份")}
    </div>
    <div id="google-settings" class="paper-section">
      <label>上传谷歌桌面应用凭据文件<input type="file" id="setup-oauth" accept=".json,application/json" required></label>
      <div class="paper-chips">${Object.entries(services).map(([id, title]) =>
        `<button class="paper-button" id="google-${id}" type="button">${title}</button>${state.settings.google?.[id] ? '<span class="paper-success">已就绪</span>' : ""}`).join("")}</div>
      <p>需要可访问谷歌的网络环境，并在谷歌控制台开启对应服务</p>
    </div>`, "下一步，体验首张卡片", "上一步");
  const update = () => {
    drafts.schedule = value("schedule");
    byId("google-settings").hidden = drafts.schedule !== "google";
    preview(3);
  };
  update();
  screen.querySelector(".paper-two").onchange = update;
  for (const service of Object.keys(services)) {
    action("google-" + service, async () => {
      const input = byId("setup-oauth");
      if (!input.reportValidity()) return;
      const client = JSON.parse(await input.files[0].text());
      const result = await request("/api/setup/google", {service, enabled: true, client});
      if (result.url) location.assign(result.url);
    });
  }
  action("setup-back", () => render(2));
  action("setup-next", async () => {
    await request("/api/setup/schedule", {mode: drafts.schedule});
    render(4);
  });
}

function experience() {
  frame(4, "30 秒体验一次完整调度", "看看一段零散通知如何变成卡片并完成派单", `
    <blockquote class="paper-inset">${notice}</blockquote>
    <button class="paper-button primary" id="sample-generate" type="button">一键转为事务卡并生成 AI 派单</button>
    <ol class="paper-milestones" id="sample-milestones" aria-live="polite">
      ${milestones.map((item, index) => `<li ${index < progress ? 'class="reached"' : ""}>${item}</li>`).join("")}
    </ol>`, "进入我的工作台");
  const show = (number) => {
    progress = number;
    byId("sample-milestones").querySelectorAll("li").forEach((el, index) =>
      el.classList.toggle("reached", index < progress));
    preview(4);
  };
  action("sample-generate", async () => {
    if (progress === 3) return;
    const channel = drafts.ai?.delivery === "orca" || (!drafts.ai && state.orca_enabled) ? "orca" : "direct_chat";
    const {project} = await request("/api/projects/upsert", {
      action: "create", id: sample, name: meeting, background: notice,
      goal: "请提前整理上周数据对比，会后把结论发到群里。", owners: ["用户"],
    });
    show(1);
    if (!project.completed.includes(milestones[2])) {
      const agent = drafts.ai?.routes.research ?? state.routing.research?.agent;
      const agents = [agent === "DeepSeek" ? "DeepSeek" : "Codex"];
      const {prompt} = await request("/api/llm/generate-prompt", {
        project_id: sample, agents, channel, local: true, task_type: "research",
      });
      if (progress < 2) {
        await request("/api/dispatch/log", {
          project_id: sample, agents, channel, final_prompt: prompt, sync_drive: false, source: "onboarding_simulation",
        });
      }
      show(2);
      await request("/api/projects/upsert", {
        action: "update", id: sample, completed: [...project.completed, milestones[2]],
      });
    }
    show(3);
    byId("sample-generate").disabled = true;
  });
  action("setup-next", finish);
}

function render(step, returnStep) {
  [welcome, messages, () => ai(returnStep), scheduleStep, experience][step]();
}

async function finish() {
  await request("/api/setup/complete", {});
  screen.hidden = true;
  setBackgroundInert(false);
  byId("installation-settings").focus();
  document.dispatchEvent(new Event("workbench:installation-changed"));
}

function dialogFrame(title, body) {
  dialog.innerHTML = `<h2 id="installation-title">${title}</h2>${body}
    <p id="installation-status" role="status"></p>`;
  if (!dialog.open) dialog.showModal();
}

function dateLabel(value) {
  const date = new Date(value + "T00:00:00");
  return Number.isNaN(date.getTime()) ? value
    : new Intl.DateTimeFormat("zh-CN", {dateStyle: "full"}).format(date).replace(/日(星期)/, "日 $1");
}

async function showSchedule() {
  const {projects, categories} = await request("/api/overview?local_only=1");
  const groups = new Map();
  const rows = projects.filter(row => row.deadline_at).sort((a, b) =>
    a.deadline_at.localeCompare(b.deadline_at) ||
    (a.local_schedule?.start_at || "").localeCompare(b.local_schedule?.start_at || ""));
  for (const row of rows) {
    if (!groups.has(row.deadline_at)) groups.set(row.deadline_at, []);
    groups.get(row.deadline_at).push(row);
  }
  const options = Object.fromEntries(categories.map(category => [category.id, category.name]));
  dialogFrame("新建日程卡", `
    <div class="paper-inset schedule-recommendation">
      <strong>推荐用法：直接粘贴聊天或邮件，让内置 AI 一键识别时间与事项</strong>
      <button id="schedule-import" type="button" class="paper-button">用 AI 粘贴建卡</button>
    </div>
    <form id="schedule-form">
      <label>事项名称<input id="local-title" required maxlength="200"></label>
      <fieldset><legend>日期与时间</legend><div class="paper-two">
        <input id="local-date" type="date" required aria-label="日期">
        <input id="local-time" type="time" aria-label="开始时间">
      </div></fieldset>
      <fieldset><legend>所属分类</legend><div class="paper-chips">
        ${chips("category", options, categories[0]?.id)}</div></fieldset>
      <label>背景与备注<textarea id="local-background" rows="3"></textarea></label>
      <footer class="paper-actions">
        <button class="paper-button" type="button" id="installation-close">关闭</button>
        <button class="paper-button primary" type="submit" id="local-add">保存到日程</button>
      </footer>
    </form>
    <div class="schedule-groups">${[...groups].map(([date, items]) => `<section>
      <h3><time datetime="${escape(date)}">${escape(dateLabel(date))}</time></h3>
      ${items.map(row => {
        const done = ["done", "archived"].includes(row.status);
        const time = row.local_schedule?.start_at?.match(/T(\d\d:\d\d)/)?.[1];
        return `<article class="schedule-card">${time ? `<time>${escape(time)}</time>` : ""}
          <strong>${escape(row.name)}</strong><span class="schedule-badge ${done ? "done" : ""}">${done ? "已完成" : "进行中"}</span></article>`;
      }).join("")}</section>`).join("")}</div>`);
  byId("installation-close").onclick = () => dialog.close();
  byId("schedule-import").onclick = () => {
    dialog.close();
    byId("btn-smart-import").click();
    byId("paste-source-text")?.focus();
  };
  byId("schedule-form").onsubmit = async event => {
    event.preventDefault();
    const title = byId("local-title");
    if (!title.value.trim()) { title.value = ""; title.reportValidity(); return; }
    const button = byId("local-add");
    const deadline_at = byId("local-date").value;
    const time = byId("local-time").value;
    button.disabled = true;
    try {
      await request("/api/projects/upsert", {
        action: "create", name: title.value.trim(), local_schedule: true, deadline_at,
        start_at: time ? deadline_at + "T" + time : deadline_at,
        category: dialog.querySelector('[name="category"]:checked')?.value,
        background: byId("local-background").value, owners: ["用户"],
      });
      document.dispatchEvent(new Event("workbench:installation-changed"));
      await showSchedule();
      dialog.querySelector(".schedule-groups").scrollIntoView({block: "nearest"});
    } catch (error) {
      byId("installation-status").textContent = error.message;
    } finally {
      button.disabled = false;
    }
  };
}

function showUpdate(update) {
  const text = update.available ? `当前版本 ${escape(update.current)}，可更新到 ${escape(update.latest)}。`
    : `当前版本 ${escape(update.current || "")}。暂无可用更新。`;
  dialogFrame("检查更新", `<p>${text}</p><footer class="paper-actions">
    <button class="paper-button" id="installation-close">关闭</button>
    ${update.available ? '<button class="paper-button primary" id="installation-next">下载并校验</button>' : ""}</footer>`);
  byId("installation-close").onclick = () => dialog.close();
  if (update.available) action("installation-next", async () => {
    const result = await request("/api/update", {stage: true});
    byId("installation-status").textContent = result.staged ? "下载和校验完成。关闭工作台并重新启动以备份并应用更新。" : "暂无可用更新。";
  }, "installation-status");
}

if (document.body.dataset.commercial === "true") {
  state = await request("/api/setup");
  for (const id of ["installation-settings", "installation-update", "installation-schedule", "dispatch-task-type", "dispatch-online"]) {
    byId(id)?.classList.remove("hidden");
  }
  byId("installation-settings").onclick = async () => {
    state = await request("/api/setup");
    drafts = {};
    render(0);
  };
  byId("installation-schedule").onclick = showSchedule;
  byId("installation-update").onclick = async () => {
    try { showUpdate(await request("/api/update", {})); }
    catch (error) { dialogFrame("检查更新", `<p>${escape(error.message)}</p><form method="dialog"><button class="paper-button">关闭</button></form>`); }
  };
  const google = new URLSearchParams(location.search).get("google");
  if (google) {
    history.replaceState(null, "", "/");
    drafts.schedule = "google";
    render(3);
    if (google === "connected") byId("setup-status").textContent = "已就绪";
  } else if (!state.settings.complete) {
    render(state.settings.step || 0);
  } else {
    request("/api/update", {daily: true}).then(update => {
      if (update.available && !dialog.open && screen.hidden) showUpdate(update);
    }).catch(() => {});
  }
}
