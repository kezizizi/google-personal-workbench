import { browserTimeZone, timeZoneLabel, timeZoneOptions, zonedInput } from "/time_zone.js";
import { showToast } from "/app.js";

const byId = (id) => document.getElementById(id);
const dialog = byId("installation-dialog");
const screen = byId("setup-screen");
const portable = document.body.dataset.profile !== "private";
const preferencesEndpoint = portable ? "/api/setup" : "/api/settings";
const steps = ["欢迎", "1 消息来源", "2 AI 与分工", "3 日程与云盘", "4 首次体验"];
const meeting = "周三项目复盘会准备";
const notice = "周三下午两点开项目复盘会，请提前整理上周数据对比，会后把结论发到群里。";
const milestones = [
  "已生成事务卡：周三项目复盘会准备",
  "已按你的分工生成结构化派单提示词",
  "已回收执行结果并写入卡片进展",
];
const providers = ["DeepSeek", "Gemini", "OpenAI 兼容"];
const BUILTIN_PROVIDERS = {
  "OpenAI 兼容": { endpoint: "", placeholder: "https://api.openai.com/v1", modelHint: "例如 deepseek-chat", local: false, showEndpoint: true },
  "DeepSeek": { endpoint: "https://api.deepseek.com/v1", placeholder: "https://api.deepseek.com/v1", modelHint: "例如 deepseek-chat", local: false, showEndpoint: false },
  "Gemini": { endpoint: "", placeholder: "", modelHint: "例如 gemini-2.5-flash", local: false, showEndpoint: false },
  "Claude": { endpoint: "", placeholder: "", modelHint: "例如 claude-3-5-sonnet-latest", local: false, showEndpoint: false },
  "Ollama": { endpoint: "http://127.0.0.1:11434/v1", placeholder: "http://127.0.0.1:11434/v1", modelHint: "例如 qwen2.5:14b", local: true, showEndpoint: false },
  "LM Studio": { endpoint: "http://127.0.0.1:1234/v1", placeholder: "http://127.0.0.1:1234/v1", modelHint: "例如 local-model", local: true, showEndpoint: false },
};
function providerOptionsHtml(selected) {
  return Object.keys(BUILTIN_PROVIDERS).map((name) =>
    `<option value="${escape(name)}" ${name === selected ? "selected" : ""}>${escape(name)}</option>`
  ).join("");
}
function isLocalEndpoint(url) {
  return /^https?:\/\/(127\.0\.0\.1|localhost|\[::1\])(?::\d+)?(\/|$)/i.test(String(url || "").trim());
}
// 设置页只展示一次 Claude：Claude Code 是 Claude 的 CLI 入口，工作台侧两者是
// 同一个规范标识（服务端 onboarding.normalize_assistant_keys 做同样的归一）。
const fallbackAssistants = {
  "Codex CLI": "Codex",
  "Claude": "Claude",
  "Gemini CLI": "Gemini",
  "Antigravity": "Antigravity",
  "Cursor": "Cursor",
  "DeepSeek": "DeepSeek",
  "Kimi": "Kimi",
};

function normalizeAssistants(list) {
  const catalog = assistantCatalog();
  const aliases = agentAliases();
  const out = [];
  for (const raw of Array.isArray(list) ? list : []) {
    const text = String(raw || "").trim();
    const canonical = aliases[text] || text;
    const key = Object.hasOwn(catalog, text) ? text
      : Object.keys(catalog).find((key) => catalog[key] === canonical);
    if (key && !out.includes(key)) out.push(key);
  }
  return out;
}
const tasks = {
  code: "写代码与改工程",
  writing: "写文案与做策划",
  research: "查资料与整理汇总",
};
const fallbackAgentAliases = {"Codex CLI": "Codex", "Claude Code": "Claude", "Gemini CLI": "Gemini"};
const frequencies = {manual: "仅手动", two_hours: "每两小时", morning_evening: "早晚各一次", custom: "自定义"};
const googleAuthorization = "日历、Tasks 与 Drive 须一并授权，将在 Google Drive 新建 Personal_Workbench 文件夹，仅用 Drive、无法读取本地文件的 AI 助手也可同步看板进度。";
const siliconFlowPrompt = "请帮我在谷歌个人工作台配置硅基流动的 DeepSeek V4.1 Flash。请通过硅基流动官方文档和模型广场确认 OpenAI 兼容的接口地址与完整模型名称，再引导我在硅基流动控制台创建 API 密钥。我会亲自在工作台设置的主力模型区域输入密钥并点击测试并保存。请勿在对话中索取或回显密钥。";
const googlePrompt = "请引导我在自己的 Google Cloud 项目中启用 Google Calendar API、Google Tasks API 和 Google Drive API。在 Google Auth Platform 的 Audience（受众）页面配置 External（外部）OAuth 同意屏幕，将发布状态从 Testing（测试）改为 In Production（正式发布），点击 Publish app（发布应用）并确认。这样新授权的刷新令牌就不会受 Testing 的 7 天有效期限制。然后在 https://console.cloud.google.com/apis/credentials 创建桌面应用 OAuth 客户端 ID。我会自行下载 JSON 并在工作台上传。已有客户端凭据时，发布后直接在工作台重新授权。";
const sample = "ONBOARDING-MEETING";
// Orca 官方下载页：orca.dev 页面发布者标注为 Stably AI；
// 本机 Orca 的 resources/app-update.yml 也指向 stablyai/orca，可交叉印证。
const ORCA_DOWNLOAD_URL = "https://orca.dev/download";
let state;
const assistantCatalog = () => state?.assistants_catalog ?? fallbackAssistants;
const agentAliases = () => state?.agent_aliases ?? fallbackAgentAliases;
let drafts = {};
let progress = 0;
let orcaStatus = null;

function escape(text) {
  return String(text ?? "").replace(/[&<>"']/g, (c) => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
  })[c]);
}

async function request(path, body) {
  const csrf = document.querySelector('meta[name="workbench-csrf"]')?.content || "";
  const response = await fetch(path, body === undefined ? {} : {
    method: "POST", headers: {"Content-Type": "application/json", "X-CSRF-Token": csrf}, body: JSON.stringify(body),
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

function wechatFilterFields(prefix, filters = {}) {
  const source = filters || {};
  const flag = (key, fallback) => (typeof source[key] === "boolean" ? source[key] : fallback);
  const csv = (items) => (Array.isArray(items) ? items.join(", ") : "");
  return `<fieldset class="paper-section wechat-filter-fields">
    <legend>采集过滤</legend>
    <div class="paper-chips">
      ${checkChip(`${prefix}-dynamic-groups`, "1", "动态群聊", flag("dynamic_groups", true))}
      ${checkChip(`${prefix}-dynamic-context`, "1", "动态私聊", flag("dynamic_context", true))}
      ${checkChip(`${prefix}-scheduled-bind`, "1", "定时采集自动绑定附件", flag("scheduled_auto_bind", false))}
    </div>
    <label class="paper-field">排除群聊关键词（逗号分隔）
      <input id="${prefix}-exclude-keywords" maxlength="300" placeholder="例如 广告, 通知"
        value="${escape(csv(source.exclude_group_keywords))}"></label>
    <label class="paper-field">固定重点监控会话（逗号分隔）
      <input id="${prefix}-sessions" maxlength="500" placeholder="例如 项目群, 家人群"
        value="${escape(csv(source.sessions))}"></label>
  </fieldset>`;
}

function wechatFilterPayload(prefix, root) {
  const checked = (suffix) => Boolean(root.querySelector(`[name="${prefix}-${suffix}"]`)?.checked);
  return {
    dynamic_groups: checked("dynamic-groups"),
    dynamic_context: checked("dynamic-context"),
    scheduled_auto_bind: checked("scheduled-bind"),
    exclude_group_keywords: byId(`${prefix}-exclude-keywords`).value,
    sessions: byId(`${prefix}-sessions`).value,
  };
}

async function probeWechat(button, target) {
  const label = button.textContent;
  button.disabled = true;
  button.textContent = "正在检测";
  if (target) target.textContent = "正在检测微信会话…";
  try {
    const result = await request(preferencesEndpoint + "/probe-wechat", {});
    if (target) {
      target.textContent = result.ready ? `已连接：${result.reason}` : `未就绪：${result.reason}`;
      target.className = result.ready ? "paper-success" : "paper-option-status";
    }
  } catch (error) {
    if (target) target.textContent = error.message;
  } finally {
    button.disabled = false;
    button.textContent = label;
  }
}

function value(name) {
  return screen.querySelector(`[name="${name}"]:checked`)?.value || "";
}

function checkedValues(name) {
  return [...screen.querySelectorAll(`[name="${name}"]:checked`)].map((element) => element.value);
}

function paperCard(title, blocks) {
  return `<article class="paper-card drawer-section"><h2>${title}</h2><dl>${blocks.map(([label, detail, active]) =>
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
        return [assistantCatalog()[key], assigned.filter(Boolean).join("、") || "—"];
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
      ${subtitle ? `<p class="setup-subtitle">${subtitle}</p>` : ""}${body}
      <p id="setup-status" role="status"></p>
      <footer class="paper-actions">
        ${secondary ? `<button class="btn btn-subtle" id="setup-back" type="button">${secondary}</button>` : ""}
        <button class="btn btn-primary" id="setup-next" type="button">${next}</button>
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
  const current = drafts.source || settings.message_source || (settings.wechat ? "wechat" : "manual");
  const status = state.wechat_available
    ? '<span class="paper-success">微信采集工具已就绪</span>'
    : '<span id="wechat-status"><span class="paper-status-text">尚未安装微信采集工具</span><button class="btn btn-subtle" id="install-wechat" type="button">一键安装并配置采集工具</button><span id="install-wechat-status" role="status"></span></span>';
  frame(1, "平时工作消息主要来自哪里", "选一种方式开始，之后随时可改", `
    <div class="setup-options">
      <div class="paper-message-option">${option("source", "wechat", current, "自动整理微信待办", "定时扫描微信消息，自动生成候选卡片与日报")}
        <div class="paper-option-settings" id="wechat-settings">
          <div class="paper-chips">${chips("frequency", frequencies, drafts.frequency || settings.frequency || "morning_evening")}</div>
          <div id="custom-frequency" class="paper-section" hidden>
            <div class="paper-chips">${chips("custom-mode", {hours: "每 X 小时", times: "每日固定时点"}, settings.custom_mode || "hours")}</div>
            <label class="paper-field" id="custom-hours-field">小时数<input id="custom-hours" type="number" min="1" max="23" value="${settings.custom_hours || 4}"></label>
            <label class="paper-field" id="custom-times-field" hidden>每天整点<input id="custom-times" maxlength="80" placeholder="09, 18" value="${escape((settings.custom_times || []).join(", "))}"></label>
          </div>
          <p class="paper-option-status">${status}</p>
          <div class="paper-inline-actions">
            <button class="btn btn-subtle" id="probe-wechat" type="button">检测微信连接</button>
            <span id="probe-wechat-status" class="paper-option-status" role="status"></span>
          </div>
          ${wechatFilterFields("setup-wechat", state.wechat_filters)}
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
  const probe = byId("probe-wechat");
  if (probe) probe.onclick = () => probeWechat(probe, byId("probe-wechat-status"));
  action("setup-next", async () => {
    const times = byId("custom-times").value.split(",").map((item) => item.trim()).filter(Boolean);
    await request("/api/setup/messages", {
      wechat: drafts.source === "wechat", frequency: drafts.frequency, automation: true,
      custom_mode: value("custom-mode") || "hours",
      custom_hours: Number(byId("custom-hours").value || 0),
      custom_times: times,
      ...wechatFilterPayload("setup-wechat", screen),
    });
    render(2);
  });
}

function assignmentChips(id) {
  const chosen = drafts.ai.assignments[id] || [];
  return drafts.ai.assistants.map((key) =>
    checkChip("task-" + id, key, assistantCatalog()[key], chosen.includes(key))).join("");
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
    provider: settings.builtin_provider || settings.provider || "OpenAI 兼容",
    url: settings.custom_api || "",
    model: settings.builtin_model || "",
    disabled: routing._disabled_tasks || [],
    assistants: normalizeAssistants(settings.tools),
    assignments: Object.fromEntries(Object.keys(tasks).map((id) => {
      const row = routing[id] || {};
      const saved = row.agents || (row.agent && row.agent !== "手动选择" ? [row.agent] : []);
      return [id, normalizeAssistants(saved)];
    })),
    custom: Object.entries(customRoles).map(([id, name]) => ({id, name})),
    delivery: settings.orca && state.orca_available ? "orca" : "local",
  };
  for (const item of input.custom) {
    input.assignments[item.id] = normalizeAssistants(routing[item.id]?.agents || []);
  }
  drafts.ai = input;
  const orcaDesc = state.orca_available
    ? "已检测到 Orca，可直接自动派单"
    : "尚未检测到 Orca，可一键检测本机助手或下载 Orca";
  const orcaAction = state.orca_available ? ""
    : `<div class="paper-inline-actions"><button class="btn btn-subtle" id="detect-agents" type="button">检测本机助手</button>
      <a class="btn btn-subtle" href="${ORCA_DOWNLOAD_URL}" target="_blank" rel="noopener noreferrer">下载 Orca</a></div>`;
  frame(2, "连接你的 AI 助手", "配置内置主力模型，并按习惯指定顺手的助手", `
    <section class="paper-section drawer-section">
      <h2>填入主力模型密钥</h2>
      <p class="paper-note">内置主力模型用于把粘贴的聊天或邮件整理成事务卡、定时分析微信消息，并生成每日简报。</p>
      <label class="paper-field">模型服务商
        <select id="setup-provider">${providerOptionsHtml(input.provider)}</select></label>
      <label class="paper-field" id="setup-endpoint-field">接口地址
        <input id="setup-endpoint" type="url" maxlength="300" placeholder="填写服务商提供的接口地址" value="${escape(input.url)}"></label>
      <label class="paper-field">模型名称
        <input id="setup-model" maxlength="120" placeholder="例如 deepseek-chat" value="${escape(input.model)}"></label>
      <form id="setup-key-form" class="paper-key-form">
        <label>API 密钥<span class="paper-note" id="setup-key-hint"></span><input type="password" id="setup-key" autocomplete="off" maxlength="4096"></label>
        <button class="btn btn-subtle" id="setup-test" type="submit">测试并保存</button>
      </form>
      <button class="paper-link" id="setup-skip-key" type="button">先跳过，稍后再填</button>
    </section>
    <section class="paper-section" id="setup-roles">
      <h3>选择常用 AI 助手与任务分工</h3>
      <fieldset>
        <legend>先选你常用的 AI 助手</legend>
        <div class="paper-chips" id="setup-assistants">
          ${Object.entries(assistantCatalog()).map(([key, label]) =>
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
          <button class="btn btn-subtle" type="submit">添加自定义任务</button>
        </form>
      </fieldset>
      <div class="paper-inline-actions">
        <button class="btn btn-subtle" id="install-skill" type="button">一键安装工作台技能到本机助手</button>
        <button class="paper-help" id="skill-help-toggle" type="button" aria-expanded="false" aria-controls="skill-help">?</button>
      </div>
      <p class="paper-help-text" id="skill-help" hidden>工作台技能包含 workbench-ops，安装到本机助手目录后，本地助手即可直接操作卡片与日程。</p>
      <p class="paper-hint" id="single-hint" ${input.assistants.length === 1 ? "" : "hidden"}>只用单个助手时，工作台会自动生成结构化派单提示词</p>
    </section>
    <section class="paper-section drawer-section">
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
  const syncSetupProvider = (resetUrl = false) => {
    const prov = byId("setup-provider").value || "OpenAI 兼容";
    const meta = BUILTIN_PROVIDERS[prov] || BUILTIN_PROVIDERS["OpenAI 兼容"];
    input.provider = prov;
    byId("setup-endpoint-field").hidden = !meta.showEndpoint;
    if (resetUrl && meta.endpoint) byId("setup-endpoint").value = meta.endpoint;
    byId("setup-endpoint").placeholder = meta.placeholder || "填写服务商提供的接口地址";
    byId("setup-model").placeholder = meta.modelHint;
    const keyOptional = meta.local || isLocalEndpoint(byId("setup-endpoint").value);
    byId("setup-key-hint").textContent = keyOptional ? "（本机服务可留空）" : "";
  };
  syncSetupProvider(false);
  byId("setup-provider").onchange = () => syncSetupProvider(true);
  byId("setup-endpoint").oninput = () => syncSetupProvider(false);
  byId("setup-key-form").onsubmit = async (event) => {
    event.preventDefault();
    collectAssignments();
    const prov = byId("setup-provider").value || "OpenAI 兼容";
    const meta = BUILTIN_PROVIDERS[prov] || BUILTIN_PROVIDERS["OpenAI 兼容"];
    input.provider = prov;
    input.url = meta.showEndpoint ? byId("setup-endpoint").value.trim() : "";
    input.model = byId("setup-model").value.trim();
    input.delivery = value("delivery") || input.delivery;
    if (meta.showEndpoint && !byId("setup-endpoint").reportValidity()) return;
    if (!input.model) { byId("setup-status").textContent = "请输入模型名称"; return; }
    const key = byId("setup-key");
    const button = byId("setup-test");
    button.disabled = true;
    try {
      const result = await request("/api/setup/credential", {
        provider: prov, key: key.value.trim(), custom_api: input.url, builtin_model: input.model,
      });
      key.value = "";
      byId("setup-status").textContent = result.saved || result.connected ? "已就绪" : "";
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
    const prov = byId("setup-provider").value || "OpenAI 兼容";
    const meta = BUILTIN_PROVIDERS[prov] || BUILTIN_PROVIDERS["OpenAI 兼容"];
    input.provider = prov;
    input.url = meta.showEndpoint ? byId("setup-endpoint").value.trim() : "";
    input.model = byId("setup-model").value.trim();
    input.delivery = value("delivery") || input.delivery;
    while (input.url.endsWith("/")) input.url = input.url.slice(0, -1);
    const routing = Object.fromEntries(Object.keys(input.assignments).map((id) => [id, {
      agent: input.assignments[id][0] || "",
      agents: input.assignments[id],
      model: "",
    }]));
    await request("/api/setup/ai", {
      provider: prov,
      selected: [...new Set([prov, ...input.assistants])],
      routing, roles: Object.fromEntries(input.custom.map((item) => [item.id, item.name])),
      disabled_tasks: input.disabled, builtin_provider: prov, builtin_model: input.model,
      preserve_routes: true, custom_api: input.url, orca: input.delivery === "orca",
    });
    render(returnStep ?? 3);
  });
}

async function authorizeGoogle(input) {
  const payload = {enabled: true};
  if (input.files.length) {
    payload.client = JSON.parse(await input.files[0].text());
  } else if (state.google_has_client) {
    payload.reuse_saved = true;
  } else {
    input.reportValidity();
    return;
  }
  const result = await request(portable ? "/api/setup/google" : "/api/settings/google-oauth", payload);
  if (result.url) location.assign(result.url);
}

function scheduleStep() {
  const current = drafts.schedule || state.settings.schedule_mode || (state.google_linked ? "google" : "local");
  const chosenAssistants = (drafts.ai?.assistants || normalizeAssistants(state.settings.tools))
    .map((key) => assistantCatalog()[key]);
  const copyMessage = () => {
    if (!chosenAssistants.length) return "已复制提示词，请直接发给你的常用助手代为获取";
    if (chosenAssistants.length === 1) return `已复制，可直接发给 ${chosenAssistants[0]} 代为获取`;
    return `已复制，可直接发给 ${chosenAssistants[0]} 或 ${chosenAssistants[1]} 代为获取`;
  };
  frame(3, "选择日程方式", "", `
    <div class="paper-two">
      ${option("schedule", "local", current, "本地日程", "日程和待办保存在本机")}
      ${option("schedule", "google", current, "连接 Google", "同步日历、Tasks 和 Drive")}
    </div>
    <div id="google-settings" class="paper-section">
      <div class="paper-file-row">
        <label>上传谷歌桌面应用凭据文件<input type="file" id="setup-oauth" accept=".json,application/json" ${state.google_has_client ? "" : "required"}></label>
        <button class="btn btn-subtle" id="copy-google-prompt" type="button">复制获取凭据提示词</button>
      </div>
      <p>${googleAuthorization}</p>
      <button class="btn btn-primary" id="google-authorize" type="button">${state.google_has_client ? "重新授权三项服务" : "授权三项服务"}</button>
      ${state.google_linked ? '<span class="paper-success">三项服务已授权</span>' : ""}
    </div>`, "下一步，体验首张卡片", "上一步");
  const update = () => {
    drafts.schedule = value("schedule");
    byId("google-settings").hidden = drafts.schedule !== "google";
    byId("setup-next").disabled = drafts.schedule === "google" && !state.google_linked;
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
  action("google-authorize", () => authorizeGoogle(byId("setup-oauth")));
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
    <button class="btn btn-primary" id="sample-generate" type="button">一键转为事务卡并生成 AI 派单</button>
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
    const assigned = normalizeAssistants([...new Set(Object.values(drafts.ai?.assignments || {}).flat())]);
    const saved = normalizeAssistants(state.routing?.research?.agents || []);
    return assigned.length ? assigned : (saved.length ? saved : ["Codex CLI"]);
  };
  const routeAgents = () => {
    const names = assignedKeys().map((key) => agentAliases()[key] || assistantCatalog()[key] || key);
    return [...new Set(names)].slice(0, 3);
  };
  const recommendation = () => assignedKeys().map((key) => assistantCatalog()[key] || key).join("、");
  action("sample-generate", async () => {
    if (progress === 3) return;
    const channel = drafts.ai?.delivery === "orca" || (!drafts.ai && state.orca_enabled) ? "orca" : "direct_chat";
    const day = zonedInput(new Date(), state.time_zone || browserTimeZone).slice(0, 10);
    const target = new Date(day + "T00:00:00Z");
    const delta = ((3 - target.getUTCDay() + 7) % 7) || 7;
    target.setUTCDate(target.getUTCDate() + delta);
    const date = target.toISOString().slice(0, 10);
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
  await request("/api/projects/upsert", {action: "delete", id: sample});
  await request("/api/setup/complete", {});
  screen.hidden = true;
  setBackgroundInert(false);
  try { localStorage.setItem("workbench_onboarding_done", "1"); } catch (error) { /* 隐私模式下忽略 */ }
  document.dispatchEvent(new Event("workbench:installation-changed"));
}

function dialogFrame(title, body, closeButton = false) {
  const heading = `<h2 id="installation-title">${title}</h2>`;
  dialog.innerHTML = (closeButton
    ? `<header class="schedule-dialog-heading">${heading}<button class="btn-icon" id="schedule-dismiss" type="button" aria-label="关闭">✕</button></header>`
    : heading) + body + '<p id="installation-status" role="status"></p>';
  if (!dialog.open) dialog.showModal();
}
function dateLabel(value) {
  const date = new Date(value + "T00:00:00");
  return Number.isNaN(date.getTime()) ? value
    : new Intl.DateTimeFormat("zh-CN", {dateStyle: "full"}).format(date).replace(/日(星期)/, "日 $1");
}

function timeSelect(id, options, selected, label) {
  return `<select id="${id}" aria-label="${label}">${options.map((value) =>
    `<option value="${value}" ${value === selected ? "selected" : ""}>${value}</option>`).join("")}</select>`;
}

function googleRows(containers, kind) {
  const rows = kind === "event" ? containers?.calendars : containers?.tasklists;
  return (rows || []).map(row => ({
    id: row.id, name: row.name || row.title, key: `${kind}:${row.id}`,
  }));
}

function mappedCategory(mapping, row) {
  return Object.hasOwn(mapping, row.key) ? mapping[row.key]
    : Object.hasOwn(mapping, row.id) ? mapping[row.id]
    : Object.hasOwn(mapping, row.name) ? mapping[row.name] : "";
}

async function showSchedule() {
  const {categories, google_capabilities: capabilities = {}, time_zone: zone,
    google_containers: containers, google_source_category_map: mapping = {}} =
    await request("/api/overview?local_only=1");
  const categoryOptions = categories.map(category =>
    `<option value="${escape(category.id)}">${escape(category.name)}</option>`).join("");
  const hours = Array.from({length: 24}, (_, index) => String(index).padStart(2, "0"));
  const minutes = ["00", "15", "30", "45"];
  const timeControl = (prefix, label, selectedHour) =>
    `<span class="paper-time-controls">${timeSelect(prefix + "-hour", hours, selectedHour, label + "小时")}<span aria-hidden="true">:</span>${timeSelect(prefix + "-minute", minutes, "00", label + "分钟")}</span>`;
  dialogFrame("新建日程", `
    <form id="schedule-form">
      <input id="local-title" aria-label="事项名称" placeholder="事项名称" required maxlength="200" autofocus>
      <div class="schedule-options-row">
        <div class="paper-chips" id="schedule-kind">${chips("schedule-kind", {activity: "活动", task: "Tasks", ongoing: "持续推进"}, "activity")}</div>
        <div class="schedule-organization" id="schedule-organization">
          <label><span>所属分类</span><select id="local-category">${categoryOptions}</select></label>
          <label id="schedule-target-field" hidden><span>目标日历 / 任务清单</span><select id="schedule-target"></select></label>
        </div>
      </div>
      <div id="local-date-fieldset" class="schedule-time-strip">
        <label id="local-date-label"><span id="local-date-label-text">日期</span><input id="local-date" type="date" required></label>
        <div id="local-time-fields">
          ${timeControl("local-start", "开始时间", "09")}
          <span class="schedule-time-divider">至</span>
          ${timeControl("local-end", "结束时间", "10")}
        </div>
        <label id="local-location-field"><span>地点</span><input id="local-location" maxlength="200" placeholder="填写地点"></label>
      </div>
      <p class="schedule-time-strip" id="local-ongoing-hint" hidden>持续推进事务将直接进入右侧持续推进看板</p>
      <details id="schedule-content" class="schedule-content">
        <summary>备注与内容</summary>
        <div class="schedule-content-fields">
          <label>背景<textarea id="local-background" rows="2" placeholder="一句话说明来源"></textarea></label>
          <label>目标<textarea id="local-goal" rows="2" placeholder="具体动作或交付物"></textarea></label>
        </div>
      </details>
      <footer class="paper-actions">
        <button class="btn btn-subtle" type="button" id="installation-close">取消</button>
        <button class="btn btn-primary" type="submit" id="local-add">保存</button>
      </footer>
    </form>`, true);
  byId("schedule-dismiss").onclick = () => dialog.close();
  // 一次弹窗共用一个幂等键：失败重试沿用同一键，远端最多建一项。
  const scheduleClientKey = "SCH-" + (crypto.randomUUID?.() || Date.now().toString(36) + Math.random().toString(36).slice(2));
  byId("local-date").value = zonedInput(new Date(), zone || browserTimeZone).slice(0, 10);
  const selectedKind = () => dialog.querySelector('[name="schedule-kind"]:checked')?.value || "activity";
  const syncKind = () => {
    const kind = selectedKind();
    const isTask = kind === "task";
    const isOngoing = kind === "ongoing";
    byId("local-date-fieldset").hidden = isOngoing;
    byId("local-time-fields").hidden = kind !== "activity";
    byId("local-location-field").hidden = kind !== "activity";
    byId("local-date").required = !isOngoing;
    byId("local-date-label-text").textContent = isTask ? "截止日期" : "日期";
    const remote = !isOngoing && (isTask ? capabilities.tasks : capabilities.calendar);
    byId("schedule-target-field").hidden = !remote;
    if (remote) {
      const rows = googleRows(containers, isTask ? "task" : "event");
      const category = byId("local-category").value;
      const fallback = isTask ? containers?.preferred_tasklist_id : containers?.default_calendar_id;
      const legacyMapping = containers?.source_category_map || {};
      const defaultRow = rows.find(row => mappedCategory(mapping, row) === category)
        || rows.find(row => !mappedCategory(mapping, row) && Object.hasOwn(legacyMapping, row.name)
          && legacyMapping[row.name] === category)
        || rows.find(row => row.id === fallback)
        || rows.find(row => row.name === (isTask ? "我的任务" : "Personal Workbench"))
        || rows[0];
      const target = byId("schedule-target");
      target.replaceChildren(...rows.map(row => new Option(row.name, row.id)));
      if (defaultRow) target.value = defaultRow.id;
      else target.add(new Option(isTask ? "首选清单" : "Personal Workbench", ""));
    }
    byId("local-ongoing-hint").hidden = !isOngoing;
  };
  syncKind();
  byId("schedule-kind").onchange = syncKind;
  byId("local-category").onchange = syncKind;
  byId("installation-close").onclick = () => dialog.close();
  byId("schedule-form").onsubmit = async (event) => {
    event.preventDefault();
    const title = byId("local-title");
    if (!title.value.trim()) { title.value = ""; title.reportValidity(); return; }
    const kind = selectedKind();
    const button = byId("local-add");
    if (button.disabled) return;
    const common = {
      name: title.value.trim(), category: byId("local-category").value,
      status: "in_progress", background: byId("local-background").value,
      goal: byId("local-goal").value,
    };
    if (kind !== "ongoing") {
      const date = byId("local-date").value;
      const startHour = byId("local-start-hour").value;
      const startMinute = byId("local-start-minute").value;
      const endHour = byId("local-end-hour").value;
      const endMinute = byId("local-end-minute").value;
      if (kind === "activity" && (Number(endHour) * 60 + Number(endMinute)) <= (Number(startHour) * 60 + Number(startMinute))) {
        byId("installation-status").textContent = "结束时间须晚于开始时间";
        return;
      }
      common.kind = kind === "task" ? "task" : "event";
      common.deadline_at = date;
      common.start_at = kind === "task" ? date : date + "T" + startHour + ":" + startMinute;
      common.end_at = kind === "task" ? "" : date + "T" + endHour + ":" + endMinute;
      common.location = kind === "task" ? "" : byId("local-location").value;
      const target = byId("schedule-target");
      if (!byId("schedule-target-field").hidden && target.value) {
        common.container_id = target.value;
        common.container_name = target.selectedOptions[0].textContent;
      }
    }
    button.disabled = true;
    try {
      if (kind === "ongoing") {
        await request("/api/projects/upsert", {action: "create", ...common, owners: ["用户"]});
        dialog.close();
      } else {
        const result = await request("/api/schedules/create", {...common, client_key: scheduleClientKey});
        if (result.google === false && result.warning) {
          // 远端失败但本地记录已保留，保持弹窗打开，用户可用同一幂等键重试。
          byId("installation-status").textContent = result.warning;
          if (result.retryable === false) button.hidden = true;
          document.dispatchEvent(new Event("workbench:installation-changed"));
          return;
        }
        dialog.close();
      }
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
    <button class="btn btn-subtle" id="installation-close">关闭</button>
    ${update.available ? '<button class="btn btn-primary" id="installation-next">下载并校验</button>' : ""}</footer>`);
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
    checkChip("settings-task-" + id, key, assistantCatalog()[key], chosen.includes(key))).join("");
  return `<fieldset><legend><span>${escape(title)}</span>
    <button class="paper-remove" type="button" data-remove-settings-task="${id}" aria-label="删除任务">×</button></legend>
    <div class="paper-chips">${chipsHtml}</div></fieldset>`;
}

function settingsTaskRows() {
  const defaults = Object.entries(tasks).filter(([id]) => !settingsDraft.disabled.includes(id));
  return [...defaults, ...settingsDraft.custom.map((item) => [item.id, item.name])]
    .map(([id, title]) => settingsTaskRow(id, title)).join("");
}

function orcaInstalled() {
  if (orcaStatus && typeof orcaStatus.installed === "boolean") return orcaStatus.installed;
  return state?.orca_available === true;
}

const ORCA_STATE_LABEL = {
  available: "Orca 可直发",
  not_installed: "本机未安装/未授权",
  unavailable: "不可直发",
  unknown: "无法确认",
  unsupported: "未接入直发",
};

function renderOrcaAgentCompat() {
  const compat = orcaStatus?.agent_compat;
  const noteEl = byId("settings-assistant-compat");
  const selected = settingsDraft?.assistants || [];
  if (noteEl) {
    if (!selected.length || !compat) {
      noteEl.hidden = true;
      noteEl.textContent = "";
    } else {
      const blocked = selected
        .map((key) => {
          const canon = agentAliases()[key] || assistantCatalog()[key] || key;
          return [assistantCatalog()[key] || key, compat.agents?.[canon]];
        })
        .filter(([, entry]) => entry && entry.state !== "available");
      noteEl.hidden = !blocked.length;
      noteEl.textContent = blocked.length
        ? `Orca 直发不可用：${blocked.map(([key, entry]) =>
          `${key}（${ORCA_STATE_LABEL[entry.state] || entry.state}）`).join("、")}。这些助手仍可用「本机 Agent 聊天框」派单。`
        : "";
    }
  }
  const box = byId("settings-orca-agents");
  if (!box) return;
  if (!compat) {
    box.innerHTML = "";
    return;
  }
  const rows = (compat.supported || []).map((name) => {
    const entry = compat.agents?.[name] || {};
    const label = ORCA_STATE_LABEL[entry.state] || entry.state || "未知";
    return `<li><strong>${escape(name)}</strong> · <span class="orca-agent-state is-${escape(entry.state || "unknown")}">${escape(label)}</span>
      <span class="paper-note">${escape(entry.reason || "")}</span></li>`;
  }).join("");
  // 探测未成功（probe_state 非 ok）时在摘要行补一句下一步；判定仍只看既有兼容结论。
  const probeHint = compat.orca?.probe_state === "ok"
    ? ""
    : "打开 Orca 桌面端后点「重新检测」。";
  const summary = (compat.available?.length
    ? `当前可由 Orca 直发：${escape(compat.available.join("、"))}。`
    : "当前没有可由 Orca 直发的 Agent；可改用「本机 Agent 聊天框」。") + probeHint;
  box.innerHTML = `<p class="paper-note">${escape(summary)}</p><ul class="orca-agent-compat-list">${rows}</ul>`;
}

function renderOrcaPanel() {
  const statusEl = byId("settings-orca-status");
  if (!statusEl) return;
  const installed = orcaInstalled();
  const enabled = state?.settings?.orca === true;
  // 运行时是否就绪：优先看 Orca 自己的探测；隔离 test-mode 不刷新 runtime_running，
  // 此时若能列出可直发的 Agent，同样说明运行时可达（不能反过来谎称可用）。
  const runtimeRunning = orcaStatus?.runtime_running === true
    || orcaStatus?.agent_compat?.orca?.probe_state === "ok";
  const connected = installed && enabled && runtimeRunning;
  if (connected) {
    statusEl.textContent = "Orca 已连接";
    statusEl.className = "paper-note paper-success";
  } else if (!installed) {
    statusEl.textContent = "未检测到 Orca。安装后可以自动配置连接。";
    statusEl.className = "paper-note";
  } else if (enabled) {
    statusEl.textContent = "已启用 Orca 派单；打开 Orca 桌面端后点击「重新检测」。";
    statusEl.className = "paper-note";
  } else {
    statusEl.textContent = "已检测到 Orca，可自动配置连接。";
    statusEl.className = "paper-note";
  }
  const configure = byId("settings-orca-configure");
  if (configure) configure.disabled = !installed || connected;
  const detail = byId("settings-orca-detail");
  if (detail) {
    const bits = [];
    if (orcaStatus?.version) bits.push(`版本 ${orcaStatus.version}`);
    if (orcaStatus?.bin_path) bits.push(orcaStatus.bin_path);
    if (installed && orcaStatus?.warning) bits.push(orcaStatus.warning);
    detail.textContent = bits.join(" · ");
  }
  renderOrcaAgentCompat();
}

async function refreshOrcaStatus() {
  try {
    orcaStatus = await request("/api/orca/status");
    if (state && typeof orcaStatus.installed === "boolean") state.orca_available = orcaStatus.installed;
  } catch (error) {
    orcaStatus = null;
  }
  renderOrcaPanel();
  return orcaStatus;
}

function googlePreferencesFields(categories, canMap) {
  const {google_containers: containers, google_source_category_map: mapping = {},
    drive_upload_attachments: upload, drive_attachment_max_mb: limit,
    skip_delete_remote_confirm: skipConfirm} = state;
  const groups = [["event", "日历"], ["task", "任务清单"]];
  return `
    <label class="paper-field"><span><input id="settings-drive-attachments" type="checkbox" ${upload ? "checked" : ""}> 同步卡片关联附件到 Google Drive</span></label>
    <label class="paper-field">单文件上限 (MB)
      <input id="settings-drive-max-mb" type="number" min="1" max="100" step="any" value="${escape(limit ?? 10)}" required>
    </label>
    <label class="paper-field"><span><input id="settings-skip-delete-remote-confirm" type="checkbox" ${skipConfirm ? "checked" : ""}> 删卡时同时删除 Google 原日程/待办不再提示</span></label>
    ${canMap ? `
      <h3>日历与清单分类映射</h3>
      ${groups.map(([kind, label]) => googleRows(containers, kind).map(row => {
        const selected = mappedCategory(mapping, row);
        const legacyMap = containers?.source_category_map || {};
        const legacy = Object.hasOwn(legacyMap, row.name) ? legacyMap[row.name] : "";
        const defaultName = categories.find(category => category.id === legacy)?.name;
        return `<label class="paper-field">${label} · ${escape(row.name)}
          <select data-google-mapping="${escape(row.key)}" data-google-container-id="${escape(row.id)}" data-google-container-name="${escape(row.name)}">
            <option value="">${defaultName ? "默认 · " + escape(defaultName) : "按默认规则"}</option>
            ${categories.map(category => `<option value="${escape(category.id)}" ${selected === category.id ? "selected" : ""}>${escape(category.name)}</option>`).join("")}
          </select></label>`;
      }).join("")).join("")}` : ""}
    <div class="settings-actions"><button class="btn btn-primary" id="settings-save-google-preferences" type="button">保存同步偏好</button></div>`;
}

async function openSettings(initialPanel = "messages") {
  const [preferences, overview] = await Promise.all([
    request(preferencesEndpoint), request("/api/overview?local_only=1"),
  ]);
  state = preferences;
  const settings = state.settings || {};
  const routing = state.routing || {};
  const custom = Object.entries(routing._roles || {}).map(([id, name]) => ({id, name}));
  const assignments = {};
  for (const id of [...Object.keys(tasks), ...custom.map((item) => item.id)]) {
    const row = routing[id] || {};
    const saved = row.agents || (row.agent && row.agent !== "手动选择" ? [row.agent] : []);
    assignments[id] = normalizeAssistants(saved);
  }
  settingsDraft = {
    assistants: normalizeAssistants(settings.tools),
    assignments, custom,
    disabled: routing._disabled_tasks || [],
    provider: settings.builtin_provider || settings.provider || "OpenAI 兼容",
    url: settings.custom_api || "",
    model: settings.builtin_model || "",
    source: settings.message_source || (settings.wechat ? "wechat" : "manual"),
    frequency: settings.frequency || "morning_evening",
    customMode: settings.custom_mode || "hours",
    customHours: settings.custom_hours || 4,
    customTimes: (settings.custom_times || []).join(", "),
    schedule: settings.schedule_mode || "local",
    timeZone: settings.time_zone || "auto",
    briefMode: settings.brief_mode || "daily",
    briefTime: settings.brief_time || "09:00",
  };
  const box = byId("settings-screen");
  const googleForm = `          <div id="settings-google" ${!portable || settingsDraft.schedule === "google" ? "" : "hidden"}>
            <div class="paper-file-row">
              <label>上传谷歌桌面应用凭据文件<input type="file" id="settings-oauth" accept=".json,application/json" ${state.google_has_client ? "" : "required"}></label>
              <button class="btn btn-subtle" id="settings-copy-prompt" type="button">复制获取凭据提示词</button>
            </div>
            <p>${googleAuthorization}</p>
            <button class="btn btn-primary" id="settings-authorize" type="button">${state.google_has_client ? "重新授权三项服务" : "授权三项服务"}</button>
            ${state.google_linked ? '<span class="paper-success">三项服务已授权</span>' : ""}
          </div>
`;
  const google = state.google_config || {};
  box.innerHTML = `<div class="settings-header"><h2>设置</h2>
      <button class="btn-icon settings-close" id="settings-close" type="button" title="关闭设置">✕</button></div>
    <div class="settings-layout">
      <nav class="settings-nav" aria-label="设置分类">
        <button type="button" data-settings-panel="messages" aria-controls="settings-panel-messages">消息来源</button>
        <button type="button" data-settings-panel="brief" aria-controls="settings-panel-brief">每日简报</button>
        <button type="button" data-settings-panel="model" aria-controls="settings-panel-model">主力模型</button>
        <button type="button" data-settings-panel="assistants" aria-controls="settings-panel-assistants">助手与分工</button>
        <button type="button" data-settings-panel="orca" aria-controls="settings-panel-orca">连接 Orca</button>
        <button type="button" data-settings-panel="schedule" aria-controls="settings-panel-schedule">日程与云盘</button>
        <button type="button" data-settings-panel="system" aria-controls="settings-panel-system">时区与更新</button>
      </nav>
      <div class="settings-body">
        <section class="paper-section drawer-section" id="settings-panel-messages">
          <h2>消息来源</h2>
          <div class="paper-two">
            ${option("settings-source", "wechat", settingsDraft.source, "自动整理微信待办", "定时扫描微信消息，自动生成候选卡片与日报")}
            ${option("settings-source", "manual", settingsDraft.source, "先用手动建卡与粘贴", "不连微信，直接粘贴聊天记录让 AI 提取待办")}
          </div>
          <fieldset id="settings-frequency-options" ${settingsDraft.source === "wechat" ? "" : "hidden"}>
            <legend>采集频率</legend>
            <div class="paper-chips">${chips("settings-frequency", frequencies, settingsDraft.frequency)}</div>
            <div id="settings-custom-frequency" ${settingsDraft.frequency === "custom" ? "" : "hidden"}>
              <div class="paper-chips">${chips("settings-custom-mode", {hours: "每 X 小时", times: "每日固定时点"}, settingsDraft.customMode)}</div>
              <label class="paper-field" id="settings-custom-hours-field" ${settingsDraft.customMode === "hours" ? "" : "hidden"}>小时数
                <input id="settings-custom-hours" type="number" min="1" max="23" value="${settingsDraft.customHours}"></label>
              <label class="paper-field" id="settings-custom-times-field" ${settingsDraft.customMode === "times" ? "" : "hidden"}>每天整点
                <input id="settings-custom-times" maxlength="80" placeholder="09, 18" value="${escape(settingsDraft.customTimes)}"></label>
            </div>
          </fieldset>
          <div class="paper-inline-actions">
            <button class="btn btn-subtle" id="settings-probe-wechat" type="button">检测微信连接</button>
            <span id="settings-probe-status" class="paper-note" role="status"></span>
          </div>
          ${wechatFilterFields("settings-wechat", state.wechat_filters)}
          <div class="settings-actions">
            <button class="btn btn-primary" id="settings-save-messages" type="button">保存消息来源</button>
            ${!portable ? '<span class="paper-note">沿用本机微信采集配置</span>' : state.wechat_available
              ? '<span class="paper-success">微信采集工具已就绪</span>'
              : '<button class="btn btn-subtle" id="settings-install-wechat" type="button">一键安装并配置采集工具</button>'}
          </div>
        </section>
        <section class="paper-section drawer-section" id="settings-panel-brief">
          <h2>每日简报</h2>
          <fieldset>
            <legend>生成方式</legend>
            <div class="paper-two">
              ${option("settings-brief-mode", "daily", settingsDraft.briefMode, "每天固定时间", "使用工作台时区按每日时间生成")}
              ${option("settings-brief-mode", "wechat", settingsDraft.briefMode, "微信采集有新内容后", "仅在工作台采集到新消息后更新当天简报")}
              ${option("settings-brief-mode", "off", settingsDraft.briefMode, "关闭简报生成", "保留已有简报文件")}
            </div>
          </fieldset>
          <label class="paper-field" id="settings-brief-time-field" ${settingsDraft.briefMode === "daily" ? "" : "hidden"}>每日生成时间
            <input id="settings-brief-time" type="time" value="${escape(settingsDraft.briefTime)}"></label>
          <div class="settings-actions">
            <button class="btn btn-primary" id="settings-save-brief" type="button">保存简报设置</button>
          </div>
        </section>
        <section class="paper-section drawer-section" id="settings-panel-model">
          <h2>主力模型</h2>
          <p class="paper-note">内置主力模型用于把粘贴的聊天或邮件整理成事务卡、定时分析微信消息，并生成每日简报。</p>
          <label class="paper-field">模型服务商
            <select id="settings-provider">${providerOptionsHtml(settingsDraft.provider)}</select></label>
          <label class="paper-field" id="settings-endpoint-field">接口地址
            <input id="settings-endpoint" type="url" maxlength="300" placeholder="填写服务商提供的接口地址" value="${escape(settingsDraft.url)}"></label>
          <label class="paper-field">模型名称
            <input id="settings-model" maxlength="120" placeholder="例如 deepseek-chat" value="${escape(settingsDraft.model)}"></label>
          <form id="settings-key-form" class="paper-key-form">
            <label>API 密钥<span class="paper-note" id="settings-key-hint"></span><input type="password" id="settings-key" autocomplete="off" maxlength="4096"></label>
            <div class="settings-actions">
              <button class="btn btn-primary" type="submit">${!portable && state.test_mode ? "保存模型设置" : "测试并保存"}</button>
              <button class="btn btn-subtle" id="settings-copy-model-prompt" type="button">复制获取接口与密钥提示词</button>
            </div>
          </form>
        </section>
        <section class="paper-section drawer-section" id="settings-panel-assistants">
          <h2>常用助手与任务分工</h2>
          <div class="paper-chips" id="settings-assistants">
            ${Object.entries(assistantCatalog()).map(([key, label]) =>
              checkChip("settings-assistants", key, label, settingsDraft.assistants.includes(key))).join("")}
          </div>
          <p class="paper-note" id="settings-assistant-compat" hidden></p>
          <div id="settings-task-rows" style="margin-top:10px">${settingsTaskRows()}</div>
          <form id="settings-custom-form" class="paper-inline-form">
            <input id="settings-custom-name" maxlength="40" placeholder="任务名称">
            <button class="btn btn-subtle" type="submit">添加自定义任务</button>
          </form>
          <div class="settings-actions">
            <button class="btn btn-primary" id="settings-save-ai" type="button">保存助手与分工</button>
            <button class="btn btn-subtle" id="settings-install-skill" type="button" ${!portable && state.test_mode ? "disabled" : ""}>一键安装工作台技能到本机助手</button>
            <button class="paper-help" id="settings-skill-help-toggle" type="button" aria-expanded="false" aria-controls="settings-skill-help">?</button>
          </div>
          <p class="paper-help-text" id="settings-skill-help" hidden>工作台技能包含 workbench-ops，安装到本机助手目录后，本地助手即可直接操作卡片与日程。</p>
        </section>
        <section class="paper-section drawer-section" id="settings-panel-orca">
          <h2>连接 Orca</h2>
          <p class="paper-note">连接 Orca 后，可从工作台向本机 Agent 派单。</p>
          <p class="paper-note" id="settings-orca-status" role="status"></p>
          <div class="settings-actions">
            <a class="btn btn-subtle" id="settings-orca-get" href="${ORCA_DOWNLOAD_URL}" target="_blank" rel="noopener noreferrer">获取 Orca</a>
            <button class="btn btn-primary" id="settings-orca-configure" type="button">自动配置</button>
            <button class="btn btn-subtle" id="settings-orca-detect" type="button">重新检测</button>
          </div>
          <p class="paper-note" id="settings-orca-detail"></p>
          <div id="settings-orca-agents" class="settings-orca-agents"></div>
        </section>
        <section class="paper-section drawer-section" id="settings-panel-schedule">
          <h2>日程与云盘</h2>
          ${portable ? `<div class="paper-two">
            ${option("settings-schedule", "local", settingsDraft.schedule, "本地日程", "日程和待办保存在本机")}
            ${option("settings-schedule", "google", settingsDraft.schedule, "连接 Google", "同步日历、Tasks 和 Drive")}
          </div>
${googleForm}          <div class="settings-actions">
            <button class="btn btn-primary" id="settings-save-schedule" type="button" ${settingsDraft.schedule === "google" && !state.google_linked ? "disabled" : ""}>保存日程方式</button>
          </div>` : `
          <p>${escape(google.error || (google.configured ? "已读取私用 Google 配置" : "当前使用本地日程"))}</p>
          <ul>
            <li>日历 · ${google.calendar ? "已连接" : "未连接"}</li>
            <li>任务清单 · ${google.tasks ? "已连接" : "未连接"}</li>
            <li>云盘 · ${google.drive ? "已连接" : "未连接"}</li>
          </ul>
          ${googleForm}`}
          ${googlePreferencesFields(overview.categories, state.google_linked || google.calendar || google.tasks)}
        </section>
        <div id="settings-panel-system">
          <section class="paper-section drawer-section">
            <h2>时区设置</h2>
            <label class="paper-field">工作台时区
              <select id="settings-time-zone">
                <option value="auto">自动跟随浏览器</option>
                ${timeZoneOptions.map(([key, label]) => `<option value="${key}">${label}</option>`).join("")}
                ${settingsDraft.timeZone !== "auto" && !timeZoneOptions.some(([zone]) => zone === settingsDraft.timeZone)
                  ? `<option value="${escape(settingsDraft.timeZone)}">${escape(timeZoneLabel(settingsDraft.timeZone))}</option>` : ""}
              </select>
            </label>
            <p id="settings-current-time-zone">当前时区 ${escape(timeZoneLabel(state.time_zone || browserTimeZone))}</p>
            <div class="settings-actions">
              <button class="btn btn-primary" id="settings-save-time-zone" type="button">保存时区</button>
            </div>
          </section>
          ${portable ? `<section class="paper-section drawer-section">
            <h2>检查更新</h2>
            <div class="settings-actions">
              <button class="btn btn-primary" id="settings-check-update" type="button">检查更新</button>
            </div>
          </section>` : ""}
        </div>
        <div id="settings-status" class="settings-status" role="status"></div>
      </div>
    </div>`;
  const navigation = [...box.querySelectorAll("[data-settings-panel]")];
  const selectPanel = (name) => {
    for (const button of navigation) {
      const active = button.dataset.settingsPanel === name;
      if (active) button.setAttribute("aria-current", "true");
      else button.removeAttribute("aria-current");
      byId(button.getAttribute("aria-controls")).hidden = !active;
    }
    box.querySelector(".settings-body").scrollTop = 0;
    settingsStatus("");
  };
  for (const button of navigation) button.onclick = () => selectPanel(button.dataset.settingsPanel);
  selectPanel(initialPanel);
  box.classList.remove("hidden");
  box.hidden = false;
  box.setAttribute("aria-hidden", "false");
  byId("settings-time-zone").value = settingsDraft.timeZone;
  renderOrcaPanel();
  // 打开设置时只做只读探测；安装/配置仍须用户点击按钮。
  refreshOrcaStatus();
  setBackgroundInert(true);
  byId("settings-close").onclick = closeSettings;
  byId("settings-save-messages").onclick = async () => {
    const source = settingsChecked("settings-source");
    const frequency = settingsChecked("settings-frequency");
    try {
      const times = byId("settings-custom-times").value.split(",").map((item) => item.trim()).filter(Boolean);
      const saved = await request(preferencesEndpoint + "/messages", {
        wechat: source === "wechat", frequency, automation: true,
        custom_mode: settingsChecked("settings-custom-mode") || "hours",
        custom_hours: Number(byId("settings-custom-hours").value || 0),
        custom_times: times,
        ...wechatFilterPayload("settings-wechat", byId("settings-screen")),
      });
      // 采集工具缺失时服务端会明确回报降级原因，不能只显示「已保存」。
      settingsStatus(saved.warning || "已保存", !saved.warning);
      const refreshed = await request(preferencesEndpoint);
      state = refreshed;
      document.dispatchEvent(new Event("workbench:installation-changed"));
    } catch (error) {
      settingsStatus(error.message);
    }
  };
  byId("settings-save-brief").onclick = async () => {
    try {
      const result = await request(preferencesEndpoint + "/brief", {
        mode: settingsChecked("settings-brief-mode"),
        time: byId("settings-brief-time").value,
      });
      settingsDraft.briefMode = result.brief_mode;
      settingsDraft.briefTime = result.brief_time;
      state = await request(preferencesEndpoint);
      settingsStatus("已保存", true);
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
  const probeWechatButton = byId("settings-probe-wechat");
  if (probeWechatButton) {
    probeWechatButton.onclick = () => probeWechat(probeWechatButton, byId("settings-probe-status"));
  }
  const syncSettingsProvider = (resetUrl = false) => {
    const prov = byId("settings-provider").value || "OpenAI 兼容";
    const meta = BUILTIN_PROVIDERS[prov] || BUILTIN_PROVIDERS["OpenAI 兼容"];
    settingsDraft.provider = prov;
    byId("settings-endpoint-field").hidden = !meta.showEndpoint;
    if (resetUrl && meta.endpoint) byId("settings-endpoint").value = meta.endpoint;
    byId("settings-endpoint").placeholder = meta.placeholder || "填写服务商提供的接口地址";
    byId("settings-model").placeholder = meta.modelHint;
    const keyOptional = meta.local || isLocalEndpoint(byId("settings-endpoint").value);
    byId("settings-key-hint").textContent = keyOptional ? "（本机服务可留空）" : "";
  };
  syncSettingsProvider(false);
  byId("settings-provider").onchange = () => syncSettingsProvider(true);
  byId("settings-endpoint").oninput = () => syncSettingsProvider(false);
  byId("settings-key-form").onsubmit = async (event) => {
    event.preventDefault();
    const prov = byId("settings-provider").value || "OpenAI 兼容";
    const meta = BUILTIN_PROVIDERS[prov] || BUILTIN_PROVIDERS["OpenAI 兼容"];
    settingsDraft.provider = prov;
    settingsDraft.url = meta.showEndpoint ? byId("settings-endpoint").value.trim() : "";
    settingsDraft.model = byId("settings-model").value.trim();
    if (meta.showEndpoint && !byId("settings-endpoint").reportValidity()) return;
    if (!settingsDraft.model) { settingsStatus("请输入模型名称"); return; }
    const button = event.target.querySelector("button");
    button.disabled = true;
    try {
      const result = await request(preferencesEndpoint + "/credential", {
        provider: prov, key: byId("settings-key").value.trim(),
        custom_api: settingsDraft.url, builtin_model: settingsDraft.model,
      });
      byId("settings-key").value = "";
      settingsStatus(result.saved || result.connected ? "已就绪" : "", result.saved || result.connected);
      document.dispatchEvent(new Event("workbench:installation-changed"));
    } catch (error) {
      settingsStatus(error.message);
    } finally {
      button.disabled = false;
    }
  };
  byId("settings-copy-model-prompt").onclick = async () => {
    try {
      await navigator.clipboard.writeText(siliconFlowPrompt);
      showToast("已复制提示词，可发给常用助手协助获取", "success");
    } catch {
      showToast("复制失败，请检查剪贴板权限", "error");
    }
  };
  byId("settings-assistants").onchange = () => {
    settingsDraft.assistants = settingsCheckedValues("settings-assistants");
    for (const id of Object.keys(settingsDraft.assignments)) {
      settingsDraft.assignments[id] = settingsDraft.assignments[id].filter((agent) => settingsDraft.assistants.includes(agent));
    }
    byId("settings-task-rows").innerHTML = settingsTaskRows();
    renderOrcaAgentCompat();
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
      const prov = settingsDraft.provider || "OpenAI 兼容";
      await request(preferencesEndpoint + "/ai", {
        provider: prov,
        selected: [...new Set([prov, ...settingsDraft.assistants])],
        routing: routingPayload,
        roles: Object.fromEntries(settingsDraft.custom.map((item) => [item.id, item.name])),
        disabled_tasks: settingsDraft.disabled, builtin_provider: prov,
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
  byId("settings-orca-detect").onclick = async () => {
    const button = byId("settings-orca-detect");
    button.disabled = true;
    settingsStatus("");
    try {
      const result = await refreshOrcaStatus();
      const installed = Boolean(result && result.installed);
      const running = Boolean(result && result.runtime_running);
      settingsStatus(!installed ? "未检测到 Orca。安装后可以自动配置连接。"
        : running ? (state.settings.orca ? "Orca 已连接" : "已检测到 Orca，可自动配置连接。")
          : "已检测到 Orca，但桌面端未运行；打开 Orca 后重试。", installed && running && state.settings.orca);
    } catch (error) {
      settingsStatus(error.message);
    } finally {
      button.disabled = false;
    }
  };
  byId("settings-orca-configure").onclick = async () => {
    const button = byId("settings-orca-configure");
    button.disabled = true;
    settingsStatus("");
    try {
      const result = await request(preferencesEndpoint + "/orca", {enabled: true});
      state.settings.orca = result.orca === true;
      if (typeof result.orca_available === "boolean") state.orca_available = result.orca_available;
      orcaStatus = {
        installed: result.installed === true || result.orca_available === true,
        runtime_running: result.runtime_running === true,
        version: result.version || "",
        bin_path: result.bin_path || "",
        warning: result.warning || "",
        agent_compat: result.agent_compat || null,
      };
      renderOrcaPanel();
      const connected = orcaStatus.installed && state.settings.orca && orcaStatus.runtime_running;
      settingsStatus(!orcaStatus.installed ? "未检测到 Orca。安装后可以自动配置连接。"
        : connected ? "Orca 已连接"
          : "已启用 Orca 派单；打开 Orca 桌面端后点击「重新检测」。", connected);
      if (state.settings.orca) document.dispatchEvent(new Event("workbench:installation-changed"));
    } catch (error) {
      settingsStatus(error.message);
    } finally {
      renderOrcaPanel();
    }
  };
  byId("settings-install-skill").onclick = async () => {
    const button = byId("settings-install-skill");
    button.disabled = true;
    try {
      const result = await request(preferencesEndpoint + "/install-skill", {});
      settingsStatus(result.message || "", result.state === "ready");
    } catch (error) {
      settingsStatus(error.message);
    } finally {
      button.disabled = false;
    }
  };
  box.onchange = (event) => {
    if (event.target.name === "settings-schedule") {
      const isGoogle = settingsChecked("settings-schedule") === "google";
      byId("settings-google").hidden = !isGoogle;
      byId("settings-save-schedule").disabled = isGoogle && !state.google_linked;
    }
    if (event.target.name === "settings-source") {
      byId("settings-frequency-options").hidden = settingsChecked("settings-source") !== "wechat";
    }
    if (event.target.name === "settings-brief-mode") {
      byId("settings-brief-time-field").hidden = settingsChecked("settings-brief-mode") !== "daily";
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
  if (portable) byId("settings-copy-prompt").onclick = async () => {
    const names = settingsDraft.assistants.map((key) => assistantCatalog()[key]);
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
  action("settings-authorize", () => authorizeGoogle(byId("settings-oauth")), "settings-status");
  if (portable) byId("settings-save-schedule").onclick = async () => {
    try {
      await request("/api/setup/schedule", {mode: settingsChecked("settings-schedule")});
      settingsStatus("已保存", true);
      document.dispatchEvent(new Event("workbench:installation-changed"));
    } catch (error) {
      settingsStatus(error.message);
    }
  };
  action("settings-save-google-preferences", async () => {
    const limit = byId("settings-drive-max-mb");
    if (!limit.reportValidity()) return;
    const mapping = {...state.google_source_category_map};
    const selects = [...box.querySelectorAll("[data-google-mapping]")];
    for (const select of selects) {
      delete mapping[select.dataset.googleContainerId];
      delete mapping[select.dataset.googleContainerName];
      delete mapping[select.dataset.googleMapping];
    }
    for (const select of selects) {
      if (select.value) mapping[select.dataset.googleMapping] = select.value;
    }
    const result = await request(preferencesEndpoint + "/google-preferences", {
      drive_upload_attachments: byId("settings-drive-attachments").checked,
      drive_attachment_max_mb: limit.valueAsNumber,
      skip_delete_remote_confirm: byId("settings-skip-delete-remote-confirm").checked,
      google_source_category_map: mapping,
    });
    Object.assign(state, result);
    settingsStatus("已保存", true);
    document.dispatchEvent(new Event("workbench:installation-changed"));
  }, "settings-status");
  action("settings-save-time-zone", async () => {
    const result = await request(preferencesEndpoint + "/timezone", {
      time_zone: byId("settings-time-zone").value, browser_time_zone: browserTimeZone,
    });
    state.time_zone = result.time_zone;
    byId("settings-current-time-zone").textContent = "当前时区 " + timeZoneLabel(result.time_zone || browserTimeZone);
    settingsStatus("时区已保存", true);
    document.dispatchEvent(new Event("workbench:installation-changed"));
  }, "settings-status");
  if (portable) byId("settings-check-update").onclick = async () => {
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

{
  state = await request(preferencesEndpoint);
  if (state.settings.browser_time_zone !== browserTimeZone) {
    const result = await request(preferencesEndpoint + "/timezone", {browser_time_zone: browserTimeZone});
    state.time_zone = result.time_zone;
    document.dispatchEvent(new Event("workbench:installation-changed"));
  }
  for (const id of ["btn-settings", "installation-schedule"]) {
    byId(id)?.classList.remove("hidden");
  }
  byId("btn-settings").onclick = () => openSettings();
  byId("installation-schedule").onclick = showSchedule;
}
export async function openGoogleSettings() {
  await openSettings("schedule");
  const choice = byId("settings-screen").querySelector('[name="settings-schedule"][value="google"]');
  if (choice) {
    choice.checked = true;
    choice.dispatchEvent(new Event("change", {bubbles: true}));
  }
  byId("settings-google").scrollIntoView({block: "nearest"});
}

const google = new URLSearchParams(location.search).get("google");
if (portable || google) {
  if (google) {
    history.replaceState(null, "", "/");
    if (!portable || state.settings.complete) {
      await openGoogleSettings();
      settingsStatus(google === "connected" ? "三项服务已连接" : "授权未完成，请重试", google === "connected");
    } else {
      drafts.schedule = "google";
      render(3);
      byId("setup-status").textContent = google === "connected" ? "三项服务已连接" : "授权未完成，请重试";
    }
  } else if (!state.settings.complete) {
    render(state.settings.step || 0);
  } else if (!localStorage.getItem("workbench_onboarding_done")) {
    drafts = {};
    progress = 0;
    render(0);
  } else {
    request("/api/update", {daily: true}).then(update => {
      if (update.available && !dialog.open && screen.hidden) showUpdate(update);
    }).catch(() => {});
  }
}
