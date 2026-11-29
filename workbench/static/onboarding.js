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
const frequencies = {manual: "仅手动", two_hours: "每两小时", morning_evening: "早晚各一次", custom: "自定义"};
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
    if (element !== screen && element !== byId("settings-screen") && element.tagName !== "SCRIPT") element.inert = inert;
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
          <div id="custom-frequency" class="paper-section" hidden>
            <div class="paper-chips">${chips("custom-mode", {hours: "每 X 小时", times: "每日固定时点"}, settings.custom_mode || "hours")}</div>
            <label class="paper-field" id="custom-hours-field">小时数<input id="custom-hours" type="number" min="1" max="23" value="${settings.custom_hours || 4}"></label>
            <label class="paper-field" id="custom-times-field" hidden>每天整点<input id="custom-times" maxlength="80" placeholder="09, 18" value="${(settings.custom_times || []).join(", ")}"></label>
          </div>
          <p class="paper-option-status">${status}</p>
        </div>
      </div>
      ${option("source", "manual", current, "先用手动建卡与粘贴", "不连微信，直接粘贴聊天记录让 AI 提取待办")}
    </div>`, "下一步，连接 AI");
  const updateFrequency = () => {
    const mode = value("custom-mode") || "hours";
    byId("custom-hours-field").hidden = mode !== "hours";
    byId("custom-times-field").hidden = mode !== "times";
  };
  const update = () => {
    drafts.source = value("source");
    drafts.frequency = value("frequency");
    byId("wechat-settings").hidden = drafts.source !== "wechat";
    byId("custom-frequency").hidden = drafts.frequency !== "custom";
    updateFrequency();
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
    const times = byId("custom-times").value.split(",").map((item) => item.trim()).filter(Boolean);
    await request("/api/setup/messages", {
      wechat: drafts.source === "wechat", frequency: drafts.frequency, automation: true,
      custom_mode: value("custom-mode") || "hours",
      custom_hours: Number(byId("custom-hours").value || 0),
      custom_times: times,
    });
    render(2);
  });
}

function assignmentChips(id) {
  const chosen = drafts.ai.assignments[id] || [];
  return drafts.ai.assistants.map((key) =>
    checkChip("task-" + id, key, assistants[key], chosen.includes(key))).join("");
}

function activeTaskEntries(input) {
  const defaults = Object.entries(tasks).filter(([id]) => !input.disabled.includes(id));
  return [...defaults, ...input.custom.map((item) => [item.id, item.name])];
}

function taskRow(id, title) {
  return `<fieldset id="task-row-${id}"><legend><span>${escape(title)}</span>
    <button class="paper-remove" type="button" data-remove-task="${id}" aria-label="删除任务">×</button></legend>
    <div class="paper-chips" id="task-chips-${id}">${assignmentChips(id)}</div></fieldset>`;
}

function ai(returnStep) {
  const settings = state.settings;
  const routing = state.routing || {};
  const customRoles = routing._roles || {};
  const input = drafts.ai || {
    url: settings.custom_api || "",
    model: settings.builtin_model || "",
    disabled: routing._disabled_tasks || [],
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
      <label class="paper-field">接口地址
        <input id="setup-endpoint" type="url" maxlength="300" placeholder="https://api.openai.com/v1" value="${escape(input.url)}"></label>
      <label class="paper-field">模型名称
        <input id="setup-model" maxlength="120" placeholder="例如 deepseek-chat" value="${escape(input.model)}"></label>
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
          ${activeTaskEntries(input).map(([id, title]) => taskRow(id, title)).join("")}
        </div>
        <form id="custom-task-form" class="paper-inline-form">
          <input id="custom-task-name" maxlength="40" placeholder="任务名称">
          <button class="paper-button" type="submit">添加自定义任务</button>
        </form>
      </fieldset>
      <div class="paper-inline-actions">
        <button class="paper-button" id="install-skill" type="button">一键安装工作台技能到本机助手</button>
        <button class="paper-help" id="skill-help-toggle" type="button" aria-expanded="false" aria-controls="skill-help">?</button>
      </div>
      <p class="paper-help-text" id="skill-help" hidden>工作台技能用于安装到本机助手技能目录，让你的本地助手直接学会操作工作台卡片与日程，不会安装到内置主力大模型。</p>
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
    row.innerHTML = `<legend><span>${escape(name)}</span><button class="paper-remove" type="button" data-remove-task="${id}" aria-label="删除任务">×</button></legend><div class="paper-chips" id="task-chips-${id}"></div>`;
    byId("task-rows").appendChild(row);
    byId("task-chips-" + id).innerHTML = assignmentChips(id);
    field.value = "";
    collectAssignments();
    preview(2);
  };
  byId("task-rows").addEventListener("click", (event) => {
    const button = event.target.closest("[data-remove-task]");
    if (!button) return;
    const id = button.dataset.removeTask;
    delete input.assignments[id];
    if (tasks[id]) {
      if (!input.disabled.includes(id)) input.disabled.push(id);
    } else {
      input.custom = input.custom.filter((item) => item.id !== id);
    }
    button.closest("fieldset")?.remove();
    preview(2);
  });
  byId("skill-help-toggle").onclick = () => {
    const help = byId("skill-help");
    help.hidden = !help.hidden;
    byId("skill-help-toggle").setAttribute("aria-expanded", String(!help.hidden));
  };
  const skillButton = byId("install-skill");
  if (skillButton) action("install-skill", async () => {
    const result = await request("/api/setup/install-skill", {});
    byId("setup-status").textContent = result.message || "";
  });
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
    input.url = byId("setup-endpoint").value.trim();
    input.model = byId("setup-model").value.trim();
    input.delivery = value("delivery") || input.delivery;
    if (!byId("setup-endpoint").reportValidity()) return;
    const key = byId("setup-key");
    const button = byId("setup-test");
    button.disabled = true;
    try {
      const result = await request("/api/setup/credential", {
        provider: "OpenAI 兼容", key: key.value.trim(), custom_api: input.url,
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
    input.url = byId("setup-endpoint").value.trim();
    input.model = byId("setup-model").value.trim();
    input.delivery = value("delivery") || input.delivery;
    while (input.url.endsWith("/")) input.url = input.url.slice(0, -1);
    const routing = Object.fromEntries(Object.keys(input.assignments).map((id) => [id, {
      agent: input.assignments[id][0] || "",
      agents: input.assignments[id],
      model: "",
    }]));
    await request("/api/setup/ai", {
      provider: "OpenAI 兼容",
      selected: [...new Set(["OpenAI 兼容", ...input.assistants])],
      routing, roles: Object.fromEntries(input.custom.map((item) => [item.id, item.name])),
      disabled_tasks: input.disabled, builtin_provider: "OpenAI 兼容", builtin_model: input.model,
      preserve_routes: true, custom_api: input.url, orca: input.delivery === "orca",
    });
    render(returnStep ?? 3);
  });
}

function scheduleStep() {
  const current = drafts.schedule || state.settings.schedule_mode ||
    (Object.values(state.settings.google || {}).some(Boolean) ? "google" : "local");
  const ready = (id) => state.settings.google?.[id] ? '<span class="paper-success">已就绪</span>' : "";
  const chosenAssistants = (drafts.ai?.assistants || (state.settings.tools || []).filter((key) => assistants[key]))
    .map((key) => assistants[key]);
  const copyMessage = () => {
    if (!chosenAssistants.length) return "已复制提示词，请直接发给你的常用助手代为获取";
    if (chosenAssistants.length === 1) return `已复制，可直接发给 ${chosenAssistants[0]} 代为获取`;
    return `已复制，可直接发给 ${chosenAssistants[0]} 或 ${chosenAssistants[1]} 代为获取`;
  };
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
      byId("setup-status").textContent = copyMessage();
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
  const assignedKeys = () => {
    const assigned = [...new Set(Object.values(drafts.ai?.assignments || {}).flat())]
      .filter((key) => assistants[key]);
    const saved = (state.routing?.research?.agents || []).filter((key) => assistants[key]);
    return assigned.length ? assigned : (saved.length ? saved : ["Codex CLI"]);
  };
  const routeAgents = () => {
    const names = assignedKeys().map((key) => agentAlias[key] || assistants[key] || key);
    return [...new Set(names)].slice(0, 3);
  };
  const recommendation = () => assignedKeys().map((key) => assistants[key] || key).join("、");
  action("sample-generate", async () => {
    if (progress === 3) return;
    const channel = drafts.ai?.delivery === "orca" || (!drafts.ai && state.orca_enabled) ? "orca" : "direct_chat";
    const target = new Date();
    const delta = ((3 - target.getDay() + 7) % 7) || 7;
    target.setDate(target.getDate() + delta);
    const date = [target.getFullYear(), String(target.getMonth() + 1).padStart(2, "0"),
      String(target.getDate()).padStart(2, "0")].join("-");
    const {project} = await request("/api/projects/upsert", {
      action: "create", id: sample, name: meeting, category: "work", background: notice,
      goal: "请提前整理上周数据对比，会后把结论发到群里。", owners: ["用户"],
      deadline_at: date, local_schedule: true, start_at: date + "T14:00",
      action_graph: {version: 1, nodes: [
        {id: "N1", text: "整理上周数据对比", owner: "human", status: "done", blocker: "", x: 40, y: 60},
        {id: "N2", text: "召开项目复盘会", owner: "human", status: "in_progress", blocker: "", x: 300, y: 60},
        {id: "N3", text: "整理会议纪要", owner: "agent", status: "todo", blocker: "", x: 560, y: 60},
        {id: "N4", text: "同步结论到群里", owner: "human", status: "todo", blocker: "", x: 820, y: 60},
      ], edges: [
        {id: "E1", from: "N1", to: "N2", style: "arrow", label: ""},
        {id: "E2", from: "N2", to: "N3", style: "arrow", label: ""},
        {id: "E3", from: "N3", to: "N4", style: "arrow", label: ""},
      ]},
    });
    show(1);
    const agents = routeAgents();
    if (!project.completed.includes(milestones[2])) {
      const {prompt} = await request("/api/llm/generate-prompt", {
        project_id: sample, agents, channel, local: true,
      });
      drafts.prompt = `推荐执行助手：${recommendation()}\n\n` + prompt;
      await request("/api/dispatch/log", {
        project_id: sample, agents, channel, final_prompt: drafts.prompt, sync_drive: false, source: "onboarding_simulation",
      });
      show(2);
      await request("/api/projects/upsert", {
        action: "update", id: sample, completed: [...project.completed, milestones[2]],
      });
    } else if (!drafts.prompt) {
      const {prompt} = await request("/api/llm/generate-prompt", {
        project_id: sample, agents, channel, local: true,
      });
      drafts.prompt = `推荐执行助手：${recommendation()}\n\n` + prompt;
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
  try {
    await request("/api/projects/upsert", {action: "delete", id: sample});
  } catch (error) {
    // 示例卡不存在时忽略
  }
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

function timeSelect(id, options, selected) {
  return `<select id="${id}" aria-label="${id}">${options.map((value) =>
    `<option value="${value}" ${value === selected ? "selected" : ""}>${value}</option>`).join("")}</select>`;
}

async function showSchedule() {
  const {categories} = await request("/api/overview?local_only=1");
  const options = Object.fromEntries(categories.map(category => [category.id, category.name]));
  const hours = Array.from({length: 24}, (_, index) => String(index).padStart(2, "0"));
  const minutes = ["00", "15", "30", "45"];
  dialogFrame("新建日程卡", `
    <div class="paper-inset schedule-recommendation">
      <strong>推荐用法：直接粘贴聊天或邮件，让内置 AI 一键识别时间与事项</strong>
      <button id="schedule-import" type="button" class="paper-button">用 AI 粘贴建卡</button>
    </div>
    <form id="schedule-form">
      <div class="paper-chips" id="schedule-kind">${chips("schedule-kind", {activity: "活动", task: "Tasks"}, "activity")}</div>
      <label>事项名称<input id="local-title" required maxlength="200"></label>
      <fieldset><legend>日期与时间</legend>
        <div class="paper-two">
          <label class="paper-field" id="local-date-label">日期<input id="local-date" type="date" required></label>
          <div class="paper-time" id="local-time-fields">
            <label>开始 ${timeSelect("local-start-hour", hours, "09")} ${timeSelect("local-start-minute", minutes, "00")}</label>
            <label>结束 ${timeSelect("local-end-hour", hours, "10")} ${timeSelect("local-end-minute", minutes, "00")}</label>
          </div>
        </div>
      </fieldset>
      <fieldset><legend>所属分类</legend><div class="paper-chips">
        ${chips("category", options, categories[0]?.id)}</div></fieldset>
      <fieldset><legend>初始状态</legend><div class="paper-chips">
        ${chips("schedule-status", {in_progress: "进行中", needs_decision: "待拍板", pending: "待启动"}, "in_progress")}</div></fieldset>
      <label>背景<textarea id="local-background" rows="2"></textarea></label>
      <label>目标<input id="local-goal" maxlength="300"></label>
      <label>进展<textarea id="local-progress" rows="2" placeholder="每行一条"></textarea></label>
      <label>卡点<textarea id="local-blockers" rows="2" placeholder="每行一条"></textarea></label>
      <footer class="paper-actions">
        <button class="paper-button" type="button" id="installation-close">关闭</button>
        <button class="paper-button primary" type="submit" id="local-add">保存到日程</button>
      </footer>
    </form>`);
  const selectedKind = () => dialog.querySelector('[name="schedule-kind"]:checked')?.value || "activity";
  const syncKind = () => {
    const isTask = selectedKind() === "task";
    byId("local-time-fields").hidden = isTask;
    byId("local-date-label").firstChild.textContent = isTask ? "截止日期" : "日期";
  };
  syncKind();
  byId("schedule-kind").onchange = syncKind;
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
    const date = byId("local-date").value;
    const isTask = selectedKind() === "task";
    const start = isTask ? date : date + "T" + byId("local-start-hour").value + ":" + byId("local-start-minute").value;
    const end = isTask ? "" : date + "T" + byId("local-end-hour").value + ":" + byId("local-end-minute").value;
    const lines = (id) => byId(id).value.split("\n").map((item) => item.trim()).filter(Boolean);
    button.disabled = true;
    try {
      await request("/api/projects/upsert", {
        action: "create", name: title.value.trim(), local_schedule: true, deadline_at: date,
        schedule_kind: isTask ? "task" : "event", start_at: start, end_at: end,
        status: dialog.querySelector('[name="schedule-status"]:checked')?.value || "in_progress",
        category: dialog.querySelector('[name="category"]:checked')?.value,
        background: byId("local-background").value, goal: byId("local-goal").value,
        completed: lines("local-progress"), blockers: lines("local-blockers"), owners: ["用户"],
      });
      dialog.close();
      document.dispatchEvent(new Event("workbench:installation-changed"));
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


let settingsDraft = null;

function settingsChecked(name) {
  return byId("settings-screen").querySelector(`[name="${name}"]:checked`)?.value || "";
}

function settingsCheckedValues(name) {
  return [...byId("settings-screen").querySelectorAll(`[name="${name}"]:checked`)].map((element) => element.value);
}

function settingsStatus(text, ok = false) {
  const element = byId("settings-status");
  if (!element) return;
  element.textContent = text || "";
  element.className = "settings-status" + (ok ? " success" : "");
}

function settingsTaskRow(id, title) {
  const chosen = settingsDraft.assignments[id] || [];
  const chipsHtml = settingsDraft.assistants.map((key) =>
    checkChip("settings-task-" + id, key, assistants[key], chosen.includes(key))).join("");
  return `<fieldset><legend><span>${escape(title)}</span>
    <button class="paper-remove" type="button" data-remove-settings-task="${id}" aria-label="删除任务">×</button></legend>
    <div class="paper-chips">${chipsHtml}</div></fieldset>`;
}

function settingsTaskRows() {
  const defaults = Object.entries(tasks).filter(([id]) => !settingsDraft.disabled.includes(id));
  return [...defaults, ...settingsDraft.custom.map((item) => [item.id, item.name])]
    .map(([id, title]) => settingsTaskRow(id, title)).join("");
}

async function openSettings() {
  state = await request("/api/setup");
  const settings = state.settings || {};
  const routing = state.routing || {};
  const custom = Object.entries(routing._roles || {}).map(([id, name]) => ({id, name}));
  const assignments = {};
  for (const id of [...Object.keys(tasks), ...custom.map((item) => item.id)]) {
    const row = routing[id] || {};
    const saved = row.agents || (row.agent && row.agent !== "手动选择" ? [row.agent] : []);
    assignments[id] = saved.filter((agent) => assistants[agent]);
  }
  settingsDraft = {
    assistants: (settings.tools || []).filter((key) => assistants[key]),
    assignments, custom,
    disabled: routing._disabled_tasks || [],
    url: settings.custom_api || "",
    model: settings.builtin_model || "",
    source: settings.message_source || (settings.wechat ? "wechat" : "manual"),
    frequency: settings.frequency || "morning_evening",
    customMode: settings.custom_mode || "hours",
    customHours: settings.custom_hours || 4,
    customTimes: (settings.custom_times || []).join(", "),
    schedule: settings.schedule_mode || "local",
  };
  const box = byId("settings-screen");
  box.innerHTML = `<div class="settings-header"><h2>设置</h2>
      <button class="btn-icon settings-close" id="settings-close" type="button" title="关闭设置">✕</button></div>
    <div class="settings-body">
      <section class="paper-section">
        <h2>消息来源</h2>
        <div class="paper-two">
          ${option("settings-source", "wechat", settingsDraft.source, "自动整理微信待办", "定时扫描微信消息，自动生成候选卡片与日报")}
          ${option("settings-source", "manual", settingsDraft.source, "先用手动建卡与粘贴", "不连微信，直接粘贴聊天记录让 AI 提取待办")}
        </div>
        <div class="paper-chips" style="margin-top:10px">${chips("settings-frequency", frequencies, settingsDraft.frequency)}</div>
        <div id="settings-custom-frequency" ${settingsDraft.frequency === "custom" ? "" : "hidden"}>
          <div class="paper-chips">${chips("settings-custom-mode", {hours: "每 X 小时", times: "每日固定时点"}, settingsDraft.customMode)}</div>
          <label class="paper-field" id="settings-custom-hours-field" ${settingsDraft.customMode === "hours" ? "" : "hidden"}>小时数
            <input id="settings-custom-hours" type="number" min="1" max="23" value="${settingsDraft.customHours}"></label>
          <label class="paper-field" id="settings-custom-times-field" ${settingsDraft.customMode === "times" ? "" : "hidden"}>每天整点
            <input id="settings-custom-times" maxlength="80" placeholder="09, 18" value="${escape(settingsDraft.customTimes)}"></label>
        </div>
        <div class="settings-actions">
          ${state.wechat_available
            ? '<span class="paper-success">微信采集工具已就绪</span>'
            : '<button class="paper-button" id="settings-install-wechat" type="button">一键安装并配置采集工具</button>'}
          <button class="paper-button primary" id="settings-save-messages" type="button">保存消息来源</button>
        </div>
      </section>
      <section class="paper-section">
        <h2>主力模型</h2>
        <p class="paper-note">内置主力模型用于把粘贴的聊天或邮件整理成事务卡、定时分析微信消息，并生成每日简报。</p>
        <label class="paper-field">接口地址
          <input id="settings-endpoint" type="url" maxlength="300" placeholder="https://api.openai.com/v1" value="${escape(settingsDraft.url)}"></label>
        <label class="paper-field">模型名称
          <input id="settings-model" maxlength="120" placeholder="例如 deepseek-chat" value="${escape(settingsDraft.model)}"></label>
        <form id="settings-key-form" class="paper-key-form">
          <label>API 密钥<input type="password" id="settings-key" autocomplete="off" maxlength="4096"></label>
          <button class="paper-button" type="submit">测试并保存</button>
        </form>
      </section>
      <section class="paper-section">
        <h2>常用助手与任务分工</h2>
        <div class="paper-chips" id="settings-assistants">
          ${Object.entries(assistants).map(([key, label]) =>
            checkChip("settings-assistants", key, label, settingsDraft.assistants.includes(key))).join("")}
        </div>
        <div id="settings-task-rows" style="margin-top:10px">${settingsTaskRows()}</div>
        <form id="settings-custom-form" class="paper-inline-form">
          <input id="settings-custom-name" maxlength="40" placeholder="任务名称">
          <button class="paper-button" type="submit">添加自定义任务</button>
        </form>
        <div class="settings-actions">
          <button class="paper-button primary" id="settings-save-ai" type="button">保存助手与分工</button>
          <button class="paper-button" id="settings-install-skill" type="button">一键安装工作台技能到本机助手</button>
          <button class="paper-help" id="settings-skill-help-toggle" type="button" aria-expanded="false" aria-controls="settings-skill-help">?</button>
        </div>
        <p class="paper-help-text" id="settings-skill-help" hidden>工作台技能用于安装到本机助手技能目录，让你的本地助手直接学会操作工作台卡片与日程，不会安装到内置主力大模型。</p>
      </section>
      <section class="paper-section">
        <h2>日程与云盘</h2>
        <div class="paper-two">
          ${option("settings-schedule", "local", settingsDraft.schedule, "先用本地日程", "数据全留在本机，开箱即用，随时可再接谷歌账号")}
          ${option("settings-schedule", "google", settingsDraft.schedule, "连接谷歌日历与云盘", "双向同步日程、Tasks 待办与云端备份")}
        </div>
        <div id="settings-google" ${settingsDraft.schedule === "google" ? "" : "hidden"}>
          <div class="paper-file-row">
            <label>上传谷歌桌面应用凭据文件<input type="file" id="settings-oauth" accept=".json,application/json"></label>
            <button class="paper-button" id="settings-copy-prompt" type="button">复制获取凭据提示词</button>
          </div>
          <div class="paper-check-row">
            ${Object.entries(googleServices).map(([id, label]) => checkChip("settings-google-service", id, label, true)).join("")}
          </div>
          <button class="paper-button primary" id="settings-authorize" type="button">一键授权谷歌服务</button>
          <p>需要可访问谷歌的网络环境，并在谷歌控制台开启对应服务</p>
        </div>
        <div class="settings-actions">
          <button class="paper-button primary" id="settings-save-schedule" type="button">保存日程方式</button>
        </div>
      </section>
      <section class="paper-section">
        <h2>检查更新</h2>
        <div class="settings-actions">
          <button class="paper-button" id="settings-check-update" type="button">检查更新</button>
        </div>
      </section>
      <div id="settings-status" class="settings-status" role="status"></div>
    </div>`;
  box.classList.remove("hidden");
  box.hidden = false;
  box.setAttribute("aria-hidden", "false");
  setBackgroundInert(true);
  byId("settings-close").onclick = closeSettings;
  byId("settings-save-messages").onclick = async () => {
    const source = settingsChecked("settings-source");
    const frequency = settingsChecked("settings-frequency");
    try {
      const times = byId("settings-custom-times").value.split(",").map((item) => item.trim()).filter(Boolean);
      await request("/api/setup/messages", {
        wechat: source === "wechat", frequency, automation: true,
        custom_mode: settingsChecked("settings-custom-mode") || "hours",
        custom_hours: Number(byId("settings-custom-hours").value || 0),
        custom_times: times,
      });
      settingsStatus("已保存", true);
      const refreshed = await request("/api/setup");
      state = refreshed;
      document.dispatchEvent(new Event("workbench:installation-changed"));
    } catch (error) {
      settingsStatus(error.message);
    }
  };
  const installWechat = byId("settings-install-wechat");
  if (installWechat) installWechat.onclick = async () => {
    installWechat.disabled = true;
    installWechat.textContent = "正在安装";
    try {
      const result = await request("/api/setup/install-wechat-collector", {});
      settingsStatus(result.message || "", result.state === "ready");
      if (result.state === "ready") {
        state.wechat_available = true;
        installWechat.remove();
      }
    } catch (error) {
      settingsStatus(error.message);
    } finally {
      installWechat.disabled = false;
    }
  };
  byId("settings-key-form").onsubmit = async (event) => {
    event.preventDefault();
    settingsDraft.url = byId("settings-endpoint").value.trim();
    settingsDraft.model = byId("settings-model").value.trim();
    if (!byId("settings-endpoint").reportValidity()) return;
    const button = event.target.querySelector("button");
    button.disabled = true;
    try {
      const result = await request("/api/setup/credential", {
        provider: "OpenAI 兼容", key: byId("settings-key").value.trim(),
        custom_api: settingsDraft.url,
      });
      byId("settings-key").value = "";
      settingsStatus(result.saved ? "已就绪" : "", result.saved);
      document.dispatchEvent(new Event("workbench:installation-changed"));
    } catch (error) {
      settingsStatus(error.message);
    } finally {
      button.disabled = false;
    }
  };
  byId("settings-assistants").onchange = () => {
    settingsDraft.assistants = settingsCheckedValues("settings-assistants");
    for (const id of Object.keys(settingsDraft.assignments)) {
      settingsDraft.assignments[id] = settingsDraft.assignments[id].filter((agent) => settingsDraft.assistants.includes(agent));
    }
    byId("settings-task-rows").innerHTML = settingsTaskRows();
  };
  byId("settings-task-rows").onchange = () => {
    for (const id of Object.keys(settingsDraft.assignments)) {
      settingsDraft.assignments[id] = settingsCheckedValues("settings-task-" + id)
        .filter((agent) => settingsDraft.assistants.includes(agent));
    }
  };
  byId("settings-task-rows").addEventListener("click", (event) => {
    const button = event.target.closest("[data-remove-settings-task]");
    if (!button) return;
    const id = button.dataset.removeSettingsTask;
    delete settingsDraft.assignments[id];
    if (tasks[id]) {
      if (!settingsDraft.disabled.includes(id)) settingsDraft.disabled.push(id);
    } else {
      settingsDraft.custom = settingsDraft.custom.filter((item) => item.id !== id);
    }
    byId("settings-task-rows").innerHTML = settingsTaskRows();
  });
  byId("settings-skill-help-toggle").onclick = () => {
    const help = byId("settings-skill-help");
    help.hidden = !help.hidden;
    byId("settings-skill-help-toggle").setAttribute("aria-expanded", String(!help.hidden));
  };
  byId("settings-custom-form").onsubmit = (event) => {
    event.preventDefault();
    const field = byId("settings-custom-name");
    const name = field.value.trim();
    if (!name) { field.focus(); return; }
    const id = "custom_" + Date.now().toString(36);
    settingsDraft.custom.push({id, name});
    settingsDraft.assignments[id] = [];
    field.value = "";
    byId("settings-task-rows").innerHTML = settingsTaskRows();
  };
  byId("settings-save-ai").onclick = async () => {
    const routingPayload = Object.fromEntries(Object.keys(settingsDraft.assignments).map((id) => [id, {
      agent: settingsDraft.assignments[id][0] || "", agents: settingsDraft.assignments[id], model: "",
    }]));
    try {
      await request("/api/setup/ai", {
        provider: "OpenAI 兼容",
        selected: [...new Set(["OpenAI 兼容", ...settingsDraft.assistants])],
        routing: routingPayload,
        roles: Object.fromEntries(settingsDraft.custom.map((item) => [item.id, item.name])),
        disabled_tasks: settingsDraft.disabled, builtin_provider: "OpenAI 兼容",
        builtin_model: settingsDraft.model,
        preserve_routes: true, custom_api: settingsDraft.url,
        orca: state.settings.orca === true,
      });
      settingsStatus("已保存", true);
      document.dispatchEvent(new Event("workbench:installation-changed"));
    } catch (error) {
      settingsStatus(error.message);
    }
  };
  byId("settings-install-skill").onclick = async () => {
    const button = byId("settings-install-skill");
    button.disabled = true;
    try {
      const result = await request("/api/setup/install-skill", {});
      settingsStatus(result.message || "", result.state === "ready");
    } catch (error) {
      settingsStatus(error.message);
    } finally {
      button.disabled = false;
    }
  };
  box.onchange = (event) => {
    if (event.target.name === "settings-schedule") {
      byId("settings-google").hidden = settingsChecked("settings-schedule") !== "google";
    }
    if (event.target.name === "settings-frequency") {
      byId("settings-custom-frequency").hidden = settingsChecked("settings-frequency") !== "custom";
    }
    if (event.target.name === "settings-custom-mode") {
      const mode = settingsChecked("settings-custom-mode");
      byId("settings-custom-hours-field").hidden = mode !== "hours";
      byId("settings-custom-times-field").hidden = mode !== "times";
    }
  };
  byId("settings-copy-prompt").onclick = async () => {
    const names = settingsDraft.assistants.map((key) => assistants[key]);
    const message = names.length === 0
      ? "已复制提示词，请直接发给你的常用助手代为获取"
      : names.length === 1
        ? `已复制，可直接发给 ${names[0]} 代为获取`
        : `已复制，可直接发给 ${names[0]} 或 ${names[1]} 代为获取`;
    try {
      await navigator.clipboard.writeText(googlePrompt);
      settingsStatus(message, true);
    } catch (error) {
      settingsStatus("复制失败");
    }
  };
  byId("settings-authorize").onclick = async () => {
    const input = byId("settings-oauth");
    if (!input.files.length) { input.reportValidity(); return; }
    const services = settingsCheckedValues("settings-google-service");
    if (!services.length) { settingsStatus("请选择要授权的服务"); return; }
    try {
      const client = JSON.parse(await input.files[0].text());
      const result = await request("/api/setup/google", {services, enabled: true, client});
      if (result.url) location.assign(result.url);
    } catch (error) {
      settingsStatus(error.message);
    }
  };
  byId("settings-save-schedule").onclick = async () => {
    try {
      await request("/api/setup/schedule", {mode: settingsChecked("settings-schedule")});
      settingsStatus("已保存", true);
    } catch (error) {
      settingsStatus(error.message);
    }
  };
  byId("settings-check-update").onclick = async () => {
    try {
      const result = await request("/api/update", {});
      settingsStatus(result.available ? `可更新到 ${result.latest}` : "暂无可用更新", !result.available);
    } catch (error) {
      settingsStatus(error.message);
    }
  };
}

function closeSettings() {
  const box = byId("settings-screen");
  box.hidden = true;
  box.classList.add("hidden");
  box.setAttribute("aria-hidden", "true");
  setBackgroundInert(false);
  settingsDraft = null;
}

if (document.body.dataset.commercial === "true") {
  state = await request("/api/setup");
  for (const id of ["btn-settings", "installation-settings", "installation-update", "installation-schedule", "dispatch-task-type", "dispatch-online"]) {
    byId(id)?.classList.remove("hidden");
  }
  byId("btn-settings").onclick = openSettings;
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
