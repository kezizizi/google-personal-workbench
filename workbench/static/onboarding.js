const byId = (id) => document.getElementById(id);
const dialog = byId("installation-dialog");
const screen = byId("setup-screen");
const steps = ["欢迎", "1 消息来源", "2 AI 与分工", "3 日程与云盘", "4 首次体验"];
const meeting = "周三项目复盘会准备";
const notice = "周三下午两点开项目复盘会，请提前整理上周数据对比，会后把结论发到群里。";
const milestones = [
  "已生成事务卡：周三项目复盘会准备",
  "已按你的分工生成结构化派单提示词",
  "已回收执行结果并写入卡片进展",
];
const providers = ["DeepSeek", "Gemini", "OpenAI 兼容"];
const assistants = {
  "Codex CLI": "Codex",
  "Claude Code": "Claude Code",
  "Gemini CLI": "Gemini CLI",
  "Antigravity": "Antigravity",
  "Cursor": "Cursor",
  "DeepSeek": "DeepSeek",
  "Kimi": "Kimi",
  "Claude": "Claude",
};
const tasks = {
  code: "写代码与改工程",
  writing: "写文案与做策划",
  research: "查资料与整理汇总",
};
const agentAlias = {"Codex CLI": "Codex", "Claude Code": "Claude", "Gemini CLI": "Gemini"};
const frequencies = {manual: "仅手动", two_hours: "每两小时", morning_evening: "早晚各一次"};
const googleServices = {calendar: "日历", tasks: "Tasks", drive: "云盘"};
const googlePrompt = "请帮我创建一个谷歌桌面应用 OAuth 凭据：打开 https://console.cloud.google.com/apis/credentials，新建 OAuth 客户端 ID，应用类型选择桌面应用，启用 Google Calendar API、Tasks API 与 Drive API，然后下载 JSON 凭据文件发给我。";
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

function checkChip(name, value, label, checked) {
  return `<label class="paper-chip"><input type="checkbox" name="${name}" value="${escape(value)}"
    ${checked ? "checked" : ""}><span>${escape(label)}</span></label>`;
}

function option(name, value, current, title, description, disabled = false) {
  return `<label class="paper-option"><input type="radio" name="${name}" value="${value}"
    ${current === value ? "checked" : ""} ${disabled ? "disabled" : ""}>
    <span><strong>${title}</strong>${description ? `<span class="paper-option-copy">${description}</span>` : ""}</span></label>`;
}

function value(name) {
  return screen.querySelector(`[name="${name}"]:checked`)?.value || "";
}

function checkedValues(name) {
  return [...screen.querySelectorAll(`[name="${name}"]:checked`)].map((element) => element.value);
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
    const input = drafts.ai;
    const rows = input.assistants.length
      ? input.assistants.map((key) => {
        const assigned = Object.entries(input.assignments)
          .filter(([, agents]) => agents.includes(key))
          .map(([id]) => tasks[id] || input.custom.find((item) => item.id === id)?.name || "");
        return [assistants[key], assigned.filter(Boolean).join("、") || "—"];
      })
      : [["助手", "—"]];
    content = paperCard("一键派单效果预览", rows);
  } else if (step === 3) {
    content = value("schedule") === "google"
      ? paperCard("连接谷歌日历与云盘", [["日程", "与谷歌日历双向同步"], ["Tasks", "待办双向同步"], ["云盘", "备份到云端"]])
      : paperCard("本机日程", [["周三 14:00", "周三项目复盘会准备"], ["周三 18:00", "把复盘结论发到群里"]]);
  } else if (step === 4) {
    if (!progress) {
      content = `<blockquote class="paper-inset">${notice}</blockquote>`;
    } else {
      content = `<div class="paper-preview-flow">${sampleCard(progress === 3)}
        ${drafts.prompt ? `<pre class="paper-prompt">${escape(drafts.prompt)}</pre>` : ""}</div>`;
    }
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
  const status = state.wechat_available
    ? '<span class="paper-success">微信采集工具已就绪</span>'
    : '<span id="wechat-status"><span class="paper-status-text">尚未安装微信采集工具</span><button class="paper-button" id="install-wechat" type="button">一键安装并配置采集工具</button><span id="install-wechat-status" role="status"></span></span>';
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
  const install = byId("install-wechat");
  if (install) {
    install.onclick = async () => {
      const note = byId("install-wechat-status");
      install.disabled = true;
      install.textContent = "正在安装";
      note.textContent = "";
      try {
        const result = await request("/api/setup/install-wechat-collector", {});
        if (result.state === "ready") {
          state.wechat_available = true;
          byId("wechat-status").innerHTML = '<span class="paper-success">微信采集工具已就绪</span>';
        } else {
          byId("install-wechat").textContent = "一键安装并配置采集工具";
          byId("install-wechat-status").textContent = result.message || "";
        }
      } catch (error) {
        install.textContent = "一键安装并配置采集工具";
        note.textContent = error.message;
      } finally {
        install.disabled = false;
      }
    };
  }
  action("setup-next", async () => {
    await request("/api/setup/messages", {wechat: drafts.source === "wechat", frequency: drafts.frequency, automation: true});
    render(2);
  });
}

function assignmentChips(id) {
  const chosen = drafts.ai.assignments[id] || [];
  return drafts.ai.assistants.map((key) =>
    checkChip("task-" + id, key, assistants[key], chosen.includes(key))).join("");
}

function taskRow(id, title) {
  return `<fieldset id="task-row-${id}"><legend>${escape(title)}</legend>
    <div class="paper-chips" id="task-chips-${id}">${assignmentChips(id)}</div></fieldset>`;
}

function ai(returnStep) {
  const settings = state.settings;
  const routing = state.routing || {};
  const customRoles = routing._roles || {};
  const input = drafts.ai || {
    provider: providers.includes(settings.provider) ? settings.provider : "DeepSeek",
    endpoint: settings.custom_api || "",
    assistants: (settings.tools || []).filter((key) => assistants[key]),
    assignments: Object.fromEntries(Object.keys(tasks).map((id) => {
      const row = routing[id] || {};
      const saved = row.agents || (row.agent && row.agent !== "手动选择" ? [row.agent] : []);
      return [id, saved.filter((agent) => assistants[agent])];
    })),
    custom: Object.entries(customRoles).map(([id, name]) => ({id, name})),
    delivery: settings.orca && state.orca_available ? "orca" : "local",
  };
  for (const item of input.custom) {
    input.assignments[item.id] = (routing[item.id]?.agents || []).filter((agent) => assistants[agent]);
  }
  drafts.ai = input;
  const orcaDesc = state.orca_available
    ? "已检测到 Orca，可直接自动派单"
    : "尚未检测到 Orca，可一键检测本机助手或下载 Orca";
  const orcaAction = state.orca_available ? ""
    : `<div class="paper-inline-actions"><button class="paper-button" id="detect-agents" type="button">检测本机助手</button>
      <a class="paper-button" href="https://github.com/stablyai/orca/releases" target="_blank" rel="noopener noreferrer">下载 Orca</a></div>`;
  frame(2, "连接你的 AI 助手", "配置内置主力模型，并按习惯指定顺手的助手", `
    <section class="paper-section">
      <h2>填入主力模型密钥</h2>
      <p class="paper-note">内置主力模型用于把粘贴的聊天或邮件整理成事务卡、定时分析微信消息，并生成每日简报。</p>
      <div class="paper-chips" id="provider-chips">${chips("provider", Object.fromEntries(providers.map((key) => [key, key])), input.provider)}</div>
      <label class="paper-field" id="endpoint-field" ${input.provider === "OpenAI 兼容" ? "" : "hidden"}>接口地址
        <input id="setup-endpoint" type="url" maxlength="300" placeholder="https://api.openai.com/v1" value="${escape(input.endpoint)}"></label>
      <form id="setup-key-form" class="paper-key-form">
        <label>API 密钥<input type="password" id="setup-key" autocomplete="off" maxlength="4096"></label>
        <button class="paper-button" id="setup-test" type="submit">测试并保存</button>
      </form>
      <button class="paper-link" id="setup-skip-key" type="button">先跳过，稍后再填</button>
    </section>
    <section class="paper-section" id="setup-roles">
      <h3>选择常用 AI 助手与任务分工</h3>
      <fieldset>
        <legend>先选你常用的 AI 助手</legend>
        <div class="paper-chips" id="setup-assistants">
          ${Object.entries(assistants).map(([key, label]) =>
            checkChip("assistants", key, label, input.assistants.includes(key))).join("")}
        </div>
      </fieldset>
      <fieldset>
        <legend>为常见任务指定助手</legend>
        <div id="task-rows">
          ${Object.entries(tasks).map(([id, title]) => taskRow(id, title)).join("")}
          ${input.custom.map((item) => taskRow(item.id, item.name)).join("")}
        </div>
        <form id="custom-task-form" class="paper-inline-form">
          <input id="custom-task-name" maxlength="40" placeholder="任务名称">
          <button class="paper-button" type="submit">添加自定义任务</button>
        </form>
      </fieldset>
      <p class="paper-hint" id="single-hint" ${input.assistants.length === 1 ? "" : "hidden"}>只用单个助手时，工作台会自动生成结构化派单提示词</p>
    </section>
    <section class="paper-section">
      <h2>任务派发方式</h2>
      <div class="paper-two">
        ${option("delivery", "local", input.delivery, "仅生成派单提示词", "默认直接生成结构化提示词，复制即可使用")}
        <div class="paper-orca-option">
          ${option("delivery", "orca", input.delivery, "连接 Orca 自动派单", orcaDesc, !state.orca_available)}
          ${orcaAction}
        </div>
      </div>
    </section>`, "下一步，设置日程", "上一步");
  const collectAssistants = () => {
    input.assistants = checkedValues("assistants");
    for (const id of Object.keys(input.assignments)) {
      input.assignments[id] = (input.assignments[id] || []).filter((agent) => input.assistants.includes(agent));
    }
  };
  const collectAssignments = () => {
    input.assignments = Object.fromEntries(Object.keys(input.assignments).map((id) =>
      [id, checkedValues("task-" + id).filter((agent) => input.assistants.includes(agent))]));
  };
  const refreshTasks = () => {
    for (const id of Object.keys(input.assignments)) {
      const box = byId("task-chips-" + id);
      if (box) box.innerHTML = assignmentChips(id);
    }
    byId("single-hint").hidden = input.assistants.length !== 1;
    preview(2);
  };
  byId("setup-assistants").onchange = () => {
    collectAssistants();
    refreshTasks();
  };
  byId("task-rows").onchange = () => {
    collectAssignments();
    preview(2);
  };
  byId("provider-chips").onchange = () => {
    input.provider = value("provider") || input.provider;
    byId("endpoint-field").hidden = input.provider !== "OpenAI 兼容";
  };
  byId("custom-task-form").onsubmit = (event) => {
    event.preventDefault();
    const field = byId("custom-task-name");
    const name = field.value.trim();
    if (!name) { field.focus(); return; }
    const id = "custom_" + Date.now().toString(36);
    input.custom.push({id, name});
    input.assignments[id] = [];
    const row = document.createElement("fieldset");
    row.id = "task-row-" + id;
    row.innerHTML = `<legend>${escape(name)}</legend><div class="paper-chips" id="task-chips-${id}"></div>`;
    byId("task-rows").appendChild(row);
    byId("task-chips-" + id).innerHTML = assignmentChips(id);
    field.value = "";
    collectAssignments();
    preview(2);
  };
  const detect = byId("detect-agents");
  if (detect) {
    action("detect-agents", async () => {
      const result = await request("/api/setup/detect-agents", {});
      const found = result.installed || [];
      byId("setup-status").textContent = found.length ? `检测到 ${found.length} 个本机助手` : "未检测到本机助手";
      if (result.orca_available) byId("setup-status").textContent = "已检测到 Orca，可直接自动派单";
    });
  }
  byId("setup-key-form").onsubmit = async (event) => {
    event.preventDefault();
    collectAssignments();
    input.provider = value("provider") || input.provider;
    input.endpoint = byId("setup-endpoint").value.trim();
    input.delivery = value("delivery") || input.delivery;
    if (input.provider === "OpenAI 兼容" && !byId("setup-endpoint").reportValidity()) return;
    const key = byId("setup-key");
    const button = byId("setup-test");
    button.disabled = true;
    try {
      const result = await request("/api/setup/credential", {
        provider: input.provider, key: key.value.trim(), custom_api: input.endpoint,
      });
      key.value = "";
      byId("setup-status").textContent = result.saved ? "已就绪" : "";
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
    screen.querySelector('[name="assistants"]')?.focus();
  };
  action("setup-back", () => { collectAssignments(); render(returnStep ?? 1); });
  action("setup-next", async () => {
    collectAssignments();
    input.provider = value("provider") || input.provider;
    input.endpoint = byId("setup-endpoint").value.trim();
    input.delivery = value("delivery") || input.delivery;
    while (input.endpoint.endsWith("/")) input.endpoint = input.endpoint.slice(0, -1);
    const routing = Object.fromEntries(Object.keys(input.assignments).map((id) => [id, {
      agent: input.assignments[id][0] || "",
      agents: input.assignments[id],
      model: "",
    }]));
    await request("/api/setup/ai", {
      provider: input.provider,
      selected: [...new Set([input.provider, ...input.assistants])],
      routing, roles: Object.fromEntries(input.custom.map((item) => [item.id, item.name])),
      preserve_routes: true, custom_api: input.endpoint, orca: input.delivery === "orca",
    });
    render(returnStep ?? 3);
  });
}

function scheduleStep() {
  const current = drafts.schedule || state.settings.schedule_mode ||
    (Object.values(state.settings.google || {}).some(Boolean) ? "google" : "local");
  const ready = (id) => state.settings.google?.[id] ? '<span class="paper-success">已就绪</span>' : "";
  frame(3, "选择日程与文件存放方式", "没有外部网络也能用本地日程直接跑通", `
    <div class="paper-two">
      ${option("schedule", "local", current, "先用本地日程", "数据全留在本机，开箱即用，随时可再接谷歌账号 <span class='paper-success'>已就绪</span>")}
      ${option("schedule", "google", current, "连接谷歌日历与云盘", "双向同步日程、Tasks 待办与云端备份")}
    </div>
    <div id="google-settings" class="paper-section">
      <div class="paper-file-row">
        <label>上传谷歌桌面应用凭据文件<input type="file" id="setup-oauth" accept=".json,application/json" required></label>
        <button class="paper-button" id="copy-google-prompt" type="button">复制获取凭据提示词</button>
      </div>
      <div class="paper-check-row">
        ${Object.entries(googleServices).map(([id, label]) => checkChip("google-service", id, label, true)).join("")}
        ${Object.keys(googleServices).map((id) => ready(id)).join("")}
      </div>
      <button class="paper-button primary" id="google-authorize" type="button">一键授权谷歌服务</button>
      <p>需要可访问谷歌的网络环境，并在谷歌控制台开启对应服务</p>
    </div>`, "下一步，体验首张卡片", "上一步");
  const update = () => {
    drafts.schedule = value("schedule");
    byId("google-settings").hidden = drafts.schedule !== "google";
    preview(3);
  };
  update();
  screen.querySelector(".paper-two").onchange = update;
  byId("copy-google-prompt").onclick = async () => {
    try {
      await navigator.clipboard.writeText(googlePrompt);
      byId("setup-status").textContent = "已复制获取凭据提示词";
    } catch (error) {
      byId("setup-status").textContent = "复制失败";
    }
  };
  action("google-authorize", async () => {
    const input = byId("setup-oauth");
    if (!input.files.length) { input.reportValidity(); return; }
    const services = checkedValues("google-service");
    if (!services.length) { byId("setup-status").textContent = "请选择要授权的服务"; return; }
    const client = JSON.parse(await input.files[0].text());
    const result = await request("/api/setup/google", {services, enabled: true, client});
    if (result.url) location.assign(result.url);
  });
  action("setup-back", () => render(2));
  action("setup-next", async () => {
    await request("/api/setup/schedule", {mode: drafts.schedule});
    render(4);
  });
}

function experience() {
  frame(4, "30 秒体验一次完整调度", "看看一段零散通知如何变成卡片并完成派单", `
    <div class="paper-chat">
      <span class="paper-avatar" aria-hidden="true">林</span>
      <div class="paper-chat-body">
        <span class="paper-chat-name">项目组小林</span>
        <div class="paper-bubble">${notice}</div>
      </div>
    </div>
    <button class="paper-button primary" id="sample-generate" type="button">一键转为事务卡并生成 AI 派单</button>
    <ol class="paper-milestones" id="sample-milestones" aria-live="polite">
      ${milestones.map((item, index) => `<li ${index < progress ? 'class="reached"' : ""}>${item}</li>`).join("")}
    </ol>`, "进入我的工作台");
  const show = (number) => {
    progress = number;
    byId("sample-milestones").querySelectorAll("li").forEach((element, index) =>
      element.classList.toggle("reached", index < progress));
    preview(4);
  };
  const routeAgents = () => {
    const row = state.routing?.research || {};
    const saved = (row.agents || (row.agent && row.agent !== "手动选择" ? [row.agent] : [])).slice(0, 3);
    return (saved.length ? saved : ["Codex"]).map((agent) => agentAlias[agent] || agent);
  };
  action("sample-generate", async () => {
    if (progress === 3) return;
    const channel = drafts.ai?.delivery === "orca" || (!drafts.ai && state.orca_enabled) ? "orca" : "direct_chat";
    const {project} = await request("/api/projects/upsert", {
      action: "create", id: sample, name: meeting, category: "work", background: notice,
      goal: "请提前整理上周数据对比，会后把结论发到群里。", owners: ["用户"],
    });
    show(1);
    const agents = routeAgents();
    if (!project.completed.includes(milestones[2])) {
      const {prompt} = await request("/api/llm/generate-prompt", {
        project_id: sample, agents, channel, local: true, task_type: "research",
      });
      drafts.prompt = prompt;
      await request("/api/dispatch/log", {
        project_id: sample, agents, channel, final_prompt: prompt, sync_drive: false, source: "onboarding_simulation",
      });
      show(2);
      await request("/api/projects/upsert", {
        action: "update", id: sample, completed: [...project.completed, milestones[2]],
      });
    } else if (!drafts.prompt) {
      const {prompt} = await request("/api/llm/generate-prompt", {
        project_id: sample, agents, channel, local: true, task_type: "research",
      });
      drafts.prompt = prompt;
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
    progress = 0;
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
