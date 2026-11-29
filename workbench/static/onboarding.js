const byId = (id) => document.getElementById(id);
const dialog = byId("installation-dialog");
const sample = "ONBOARDING-SAMPLE";
let state;
let promptText = "";
let delivery = "";
let activeDispatch = "";

const escape = (text) => String(text ?? "").replace(/[&<>"']/g, (c) => ({
  "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
})[c]);

async function request(path, body) {
  const options = body === undefined ? {} : {
    method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify(body),
  };
  const response = await fetch(path, options);
  if (!response.ok) {
    const payload = await response.json().catch(() => ({}));
    throw new Error(payload.error || "请求失败，请稍后重试。");
  }
  return response.json();
}

function frame(title, body) {
  dialog.innerHTML = `<header><h2 id="installation-title">${title}</h2>
    <button id="installation-close" class="btn" type="button" aria-label="关闭">×</button></header>
    ${body}<p id="installation-status" role="status" aria-live="polite"></p>`;
  byId("installation-close").onclick = () => dialog.close();
  if (!dialog.open) dialog.showModal();
}

function note(value) {
  byId("installation-status").textContent = value;
}

function action(id, callback) {
  const control = byId(id);
  control.onclick = async () => {
    control.disabled = true;
    try {
      await callback();
    } catch (error) {
      note(error.message);
    } finally {
      control.disabled = false;
    }
  };
}

function next(label = "保存并继续") {
  return `<footer><button class="btn btn-primary" id="installation-next">${label}</button></footer>`;
}

async function showStep(step) {
  state = await request("/api/setup");
  if (step === 1) {
    frame("1 / 4　消息来源", `<p>Python ${escape(state.python)} · 端口 ${state.port} · ${state.proxy ? "使用系统代理" : "直连"}</p>
      <label><input type="checkbox" id="setup-wechat" ${state.settings.wechat ? "checked" : ""}> 启用微信采集</label>
      <label>采集频率 <select id="setup-frequency">
        <option value="manual">手动触发</option><option value="two_hours">每两小时</option>
        <option value="morning_evening">每天 09:00 和 21:00</option></select></label>
      <label><input type="checkbox" id="setup-automation" ${state.settings.wechat_automation ? "checked" : ""}>
        定时采集后生成候选卡片和简报</label>
      <p>启用后，采集内容会交给下一步选定的内置模型处理。候选卡片由你确认后入板。</p>
      <p>${state.wechat_available ? "已检测到 wechat-cli。自动采集在工作台运行期间执行。" : "请先安装并在本机初始化 wechat-cli。当前可继续使用手动建卡及文本导入。"}</p>
      <p>消息保存到 <code>${escape(state.data)}/inbox/wechat</code>，简报保存到 <code>${escape(state.data)}/briefs</code>。</p>${next()}`);
    byId("setup-frequency").value = state.settings.frequency || "morning_evening";
    action("installation-next", async () => {
      const result = await request("/api/setup/messages", {
        wechat: byId("setup-wechat").checked, frequency: byId("setup-frequency").value,
        automation: byId("setup-automation").checked,
      });
      await showStep(2);
      if (result.fallback) note("未找到采集工具，已进入纯手动模式。");
    });
  } else if (step === 2) {
    const labels = Object.entries(state.catalog);
    const providers = labels.filter(([, api]) => api).map(([name]) =>
      `<option>${escape(name)}</option>`).join("");
    const tools = labels.map(([name]) => `<label><input type="checkbox" name="setup-tool" value="${escape(name)}"
      ${(state.settings.tools || Object.values(state.preset)).includes(name) ? "checked" : ""}> ${escape(name)}</label>`).join("");
    const rows = Object.entries(state.roles).map(([id, title]) => `<label>${escape(title)}
      <select id="setup-route-${id}"><option value="">手动选择</option></select>
      <input id="setup-model-${id}" placeholder="模型（可选）" maxlength="100"></label>`).join("");
    frame("2 / 4　AI 工具与协作分工", `<div class="installation-tools">${tools}</div>
      <details><summary>API 密钥与连通性测试</summary>
        <label>服务 <select id="setup-provider">${providers}</select></label>
        <label>API Key <input id="setup-key" type="password" autocomplete="off" maxlength="4096"></label>
        <button class="btn" id="setup-test">测试并加密保存</button>
        <button class="btn" id="setup-remove">删除已保存密钥</button>
        <p>Windows 按当前账号加密。已保存的密钥不会回填到网页。</p>
      </details>
      <label>分工模板 <select id="setup-preset"><option value="default">效率分工</option>
        <option value="solo">单 Agent</option><option value="custom">自定义</option></select></label>
      <div class="installation-routing">${rows}</div>
      <label>候选卡片与简报模型 <select id="setup-builtin"><option value="">仅本地汇总</option></select>
        <input id="setup-builtin-model" placeholder="填写服务商的模型 ID" maxlength="100"></label>
      <label><input type="checkbox" id="setup-orca" ${state.settings.orca ? "checked" : ""} ${state.orca_available ? "" : "disabled"}>
        使用 Orca 直发任务</label>
      <p>${state.orca_available ? "已检测到 Orca CLI。请先在 Orca 中登录 Agent 并选择可用模型。" :
        '<a href="https://github.com/stablyai/orca/releases/latest/download/orca-windows-setup.exe" rel="noopener noreferrer" target="_blank">下载 Orca</a>，安装后在 Orca 配好 Agent 和模型，再刷新本向导。'}
        也可以复制提示词到常用 AI。</p>${next()}`);
    const checked = () => [...dialog.querySelectorAll("[name=setup-tool]:checked")].map(el => el.value);
    const fillRoutes = (choose) => {
      for (const id of Object.keys(state.roles)) {
        const select = byId("setup-route-" + id);
        const previous = choose ? choose(id) : select.value;
        select.replaceChildren(new Option("手动选择", ""), ...checked().map(name => new Option(name)));
        select.value = checked().includes(previous) ? previous : "";
      }
      const builtin = byId("setup-builtin");
      const prior = choose && !builtin.value ? (state.settings.builtin_provider || "") : builtin.value;
      const available = checked().filter(name => state.catalog[name]);
      builtin.replaceChildren(new Option("仅本地汇总", ""), ...available.map(name => new Option(name)));
      builtin.value = available.includes(prior) ? prior : "";
    };
    fillRoutes(id => state.routing[id]?.agent || state.preset[id]);
    byId("setup-builtin-model").value = state.settings.builtin_model || "";
    for (const id of Object.keys(state.roles)) byId("setup-model-" + id).value = state.routing[id]?.model || "";
    for (const el of dialog.querySelectorAll("[name=setup-tool]")) el.onchange = () => fillRoutes();
    byId("setup-preset").onchange = ({target}) => {
      if (target.value === "default") fillRoutes(id => state.preset[id]);
      if (target.value === "solo") fillRoutes(() => checked()[0]);
      if (target.value !== "custom") {
        for (const id of Object.keys(state.roles)) byId("setup-model-" + id).value = "";
      }
    };
    action("setup-test", async () => {
      const key = byId("setup-key");
      const value = key.value.trim();
      key.value = "";
      const result = await request("/api/setup/credential", {provider: byId("setup-provider").value, key: value});
      note(result.saved ? "连接成功，凭据已加密保存。" : "服务可连接。");
    });
    action("setup-remove", async () => {
      await request("/api/setup/credential", {provider: byId("setup-provider").value, remove: true});
      note("凭据已删除。");
    });
    action("installation-next", async () => {
      const routing = Object.fromEntries(Object.keys(state.roles).map(id => [id, {
        agent: byId("setup-route-" + id).value, model: byId("setup-model-" + id).value,
      }]));
      const builtin_provider = byId("setup-builtin").value;
      const builtin_model = byId("setup-builtin-model").value.trim();
      if (builtin_provider && builtin_provider !== "Gemini" && !builtin_model) throw new Error("请填写内置模型 ID。");
      await request("/api/setup/ai", {selected: checked(), routing, builtin_provider, builtin_model,
        orca: byId("setup-orca").checked});
      await showStep(3);
    });
  } else if (step === 3) {
    const services = {calendar: "Google Calendar", tasks: "Google Tasks", drive: "Google Drive"};
    frame("3 / 4　日程、任务与云盘", `<p>可逐项授权。离线时仍可在本地安排日期和管理卡片。</p>
      <label>Google Cloud 桌面应用 OAuth 客户端 JSON <input type="file" id="setup-oauth" accept=".json,application/json"></label>
      <p>在 Google Cloud 为 OAuth 客户端启用对应 API。授权完成后会返回本页。</p>
      ${Object.entries(services).map(([id, name]) => {
        const enabled = Boolean(state.settings.google?.[id]);
        return `<p>${name} · ${enabled ? "已连接" : "本地"}
          <button class="btn" id="google-${id}">${enabled ? "断开" : "启用并授权"}</button></p>`;
      }).join("")}${next("继续到示例卡")}`);
    for (const service of Object.keys(services)) action("google-" + service, async () => {
      const enabled = !state.settings.google?.[service];
      const file = byId("setup-oauth").files[0];
      if (enabled && !file) throw new Error("请选择 Google 桌面 OAuth 客户端 JSON。");
      const client = enabled ? JSON.parse(await file.text()) : undefined;
      const result = await request("/api/setup/google", {service, enabled, client});
      if (result.url) location.assign(result.url);
      else await showStep(3);
    });
    action("installation-next", () => showStep(4));
  } else {
    frame("4 / 4　体验一张示例卡", `<p>生成一份活动准备清单的提示词，交给 AI，再把回执写回卡片并验收。</p>
      <button class="btn btn-primary" id="sample-generate">建立示例卡并生成提示词</button>
      <label>提示词<textarea id="sample-prompt" readonly rows="6">${escape(promptText)}</textarea></label>
      <button class="btn" id="sample-copy">复制提示词并记录派单</button>
      ${state.orca_enabled ? '<label>Orca 模型 <input id="sample-model" placeholder="留空使用 Orca 默认模型"></label><button class="btn" id="sample-orca">派给 Orca Codex</button> <button class="btn" id="sample-read">读取 Orca 回执</button>' : ""}
      <label>回执<textarea id="sample-result" rows="4" placeholder="粘贴 AI 的结果"></textarea></label>
      ${next("写回回执并完成")}<button class="btn" id="sample-skip">跳过示例，进入工作台</button>`);
    action("sample-generate", async () => {
      if (state.orca_enabled) await request("/api/setup/demo", {});
      await request("/api/projects/upsert", {action: "create", id: sample, name: "示例 · 活动准备清单",
        goal: "列出三项活动准备事项，并给出每项的验收标准。", owners: ["用户"],
        workspace_dir: state.orca_enabled ? state.demo_workspace : ""});
      const result = await request("/api/llm/generate-prompt", {project_id: sample, agents: ["Codex"],
        channel: state.orca_enabled ? "orca" : "direct_chat", local: true, task_type: "organize"});
      promptText = result.prompt;
      byId("sample-prompt").value = promptText;
      note("提示词已生成。可复制或派发给 Orca。");
    });
    action("sample-copy", async () => {
      if (!promptText) throw new Error("请先生成示例提示词。");
      await navigator.clipboard.writeText(promptText);
      await request("/api/dispatch/log", {project_id: sample, final_prompt: promptText, sync_drive: false});
      delivery = "copy";
      note("已复制。请将 AI 回执粘贴在下方。");
    });
    if (state.orca_enabled) {
      action("sample-orca", async () => {
        if (!promptText) throw new Error("请先生成示例提示词。");
        const result = await request("/api/dispatch/orca", {project_id: sample, agents: ["Codex"],
          workspace_dir: state.demo_workspace, prompt: promptText, model: byId("sample-model").value.trim()});
        activeDispatch = result.dispatch_id;
        delivery = "orca";
        note("已派发。执行完成后点击读取回执。");
      });
      action("sample-read", async () => {
        if (!activeDispatch) throw new Error("请先派发示例。");
        const result = await request(`/api/orca/dispatch-status?project_id=${sample}&dispatch_id=${encodeURIComponent(activeDispatch)}`);
        if (!result.output) throw new Error(result.warning || "尚无回执，请稍后再试。");
        byId("sample-result").value = result.output;
        note("已读回 Orca 输出，请核对后写回。");
      });
    }
    action("installation-next", async () => {
      const result = byId("sample-result").value.trim();
      if (!delivery || !result) throw new Error("请先复制或派发提示词，再填入回执。");
      await request("/api/projects/upsert", {action: "update", id: sample, completed: [result], status: "done"});
      await finish();
    });
    action("sample-skip", finish);
  }
}

async function finish() {
  await request("/api/setup/complete", {});
  location.replace("/");
}

async function showSchedule() {
  const {projects} = await request("/api/overview?local_only=1");
  const rows = projects.filter(p => p.deadline_at).sort((a, b) => a.deadline_at.localeCompare(b.deadline_at));
  frame("本地日程", `<label>事项 <input id="local-title" maxlength="200"></label>
    <label>日期 <input type="date" id="local-date"></label>
    <button class="btn btn-primary" id="local-add">保存到本地看板</button>
    <ul>${rows.map(row => `<li><time>${escape(row.local_schedule?.start_at || row.deadline_at)}</time> ${escape(row.name)}
      ${["done", "archived"].includes(row.status) ? " · 已完成" : ""}</li>`).join("") || "<li>暂无带日期的卡片</li>"}</ul>`);
  action("local-add", async () => {
    const name = byId("local-title").value.trim();
    const deadline_at = byId("local-date").value;
    if (!name || !deadline_at) throw new Error("请输入事项和日期。");
    await request("/api/projects/upsert", {action: "create", name, deadline_at, owners: ["用户"]});
    location.reload();
  });
}

async function showUpdate(update) {
  frame("检查更新", update.available
    ? `<p>当前版本 ${escape(update.current)}，可更新到 ${escape(update.latest)}。</p>${next("下载并校验")}`
    : `<p>当前版本 ${escape(update.current || "")}。暂无可用更新。</p>`);
  if (update.available) action("installation-next", async () => {
    const result = await request("/api/update", {stage: true});
    note(result.staged ? "下载和校验完成。关闭工作台并重新启动以备份并应用更新。" : "暂无可用更新。");
  });
}

try {
  state = await request("/api/setup");
  for (const id of ["installation-settings", "installation-update", "installation-schedule", "dispatch-task-type", "dispatch-online"]) {
    byId(id)?.classList.remove("hidden");
  }
  byId("installation-settings").onclick = () => showStep(1);
  byId("installation-schedule").onclick = showSchedule;
  byId("installation-update").onclick = async () => {
    frame("检查更新", "<p>正在检查发行源…</p>");
    try { await showUpdate(await request("/api/update", {})); }
    catch (error) { note(error.message); }
  };
  const google = new URLSearchParams(location.search).get("google");
  if (google) {
    history.replaceState(null, "", "/");
    await showStep(3);
    note(google === "connected" ? "Google 已连接。" : "授权未完成，可继续使用本地日程。");
  } else if (!state.settings.complete) {
    await showStep(state.settings.step || 1);
  } else {
    request("/api/update", {daily: true}).then(update => {
      if (update.available && !dialog.open) showUpdate(update);
    }).catch(() => {});
  }
} catch {
  // The wizard is available only in an installed edition.
}
