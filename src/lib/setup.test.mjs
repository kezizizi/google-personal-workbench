import assert from "node:assert/strict";
import { test } from "node:test";
import {
  aiSetupPayload, assistantKeys, normalizedRules, collectorInstallOutcome, detectedAssistantKeys, pickDefaultAgents, routingRules,
  wechatPrerequisite,
} from "./setup.ts";

const catalog = { Codex: "Codex", Claude: "Claude", "Gemini CLI": "Gemini", DeepSeek: "DeepSeek" };
const aliases = { "Codex CLI": "Codex", Claude: "Claude", "Claude Code": "Claude", "Gemini CLI": "Gemini", Codex: "Codex", DeepSeek: "DeepSeek" };

test("detected CLI labels become selectable assistant keys without duplicates", () => {
  const installed = [{ label: "Codex CLI", command: "codex" }, { label: "Claude", command: "claude" },
    { label: "Claude", command: "claude" }, { label: "WorkBuddy", command: "wb" }];
  assert.deepEqual(detectedAssistantKeys(installed, catalog, aliases), ["Codex", "Claude"]);
  assert.deepEqual(detectedAssistantKeys(undefined, catalog, aliases), []);
});

test("saved assistant names are normalized to catalog keys through aliases", () => {
  assert.deepEqual(assistantKeys(["Claude Code", "Codex CLI", "Codex", "Claude", "Unknown", "Gemini CLI"], catalog, aliases),
    ["Claude", "Codex", "Gemini CLI"]);
});

test("routing rules read saved agents, custom roles and hide disabled tasks", () => {
  const rules = routingRules({
    settings: {}, roles: { code: "工程实现", writing: "文案与统筹" },
    routing: { code: { agent: "Codex CLI", agents: ["Codex CLI"], model: "", instruction: "先读代码" },
      writing: { agent: "手动选择", agents: [] }, custom_x: { agents: ["Claude"] },
      _roles: { custom_x: "排期" }, _disabled_tasks: ["writing"] },
  });
  assert.deepEqual(Object.keys(rules), ["code", "custom_x"]);
  assert.deepEqual(rules.code, { name: "工程实现", agents: ["Codex CLI"], model: "", instruction: "先读代码" });
  assert.equal(rules.custom_x.name, "排期");
});

test("the AI step payload keeps only selected assistants in each route and leaves model settings untouched", () => {
  const payload = aiSetupPayload(["Codex"], {
    code: { name: "工程实现", agents: ["Codex", "Claude"], model: "", instruction: "" },
    custom_a: { name: "排期", agents: ["Claude"], model: "", instruction: "x" },
  });
  assert.deepEqual(payload.selected, ["Codex"]);
  assert.deepEqual(payload.routing.code.agents, ["Codex"]);
  assert.equal(payload.routing.code.agent, "Codex");
  assert.deepEqual(payload.routing.custom_a.agents, []);
  assert.equal(payload.routing.custom_a.agent, "");
  assert.deepEqual(payload.roles, { code: "工程实现", custom_a: "排期" });
  assert.equal(payload.preserve_routes, true);
  for (const key of ["provider", "builtin_provider", "builtin_model", "custom_api"]) assert.equal(key in payload, false);
});

test("collector installation results report readiness honestly", () => {
  assert.deepEqual(collectorInstallOutcome({ state: "ready", message: "微信采集工具已就绪" }), { ready: true, failed: false, text: "微信采集工具已就绪" });
  assert.deepEqual(collectorInstallOutcome({ state: "unsupported", message: "本机自动安装仅在 Windows 上可用" }),
    { ready: false, failed: true, text: "本机自动安装仅在 Windows 上可用" });
  assert.equal(collectorInstallOutcome({ state: "error" }).text, "安装未完成，请稍后重试或手动安装采集工具。");
});

test("wechat prerequisite separates missing collector from disabled collection", () => {
  assert.equal(wechatPrerequisite({ settings: { wechat: true }, wechat_available: true }), "ready");
  assert.equal(wechatPrerequisite({ settings: { wechat: false }, wechat_available: false }), "not_installed");
  assert.equal(wechatPrerequisite({ settings: { wechat: false }, wechat_available: true }), "disabled");
  assert.equal(wechatPrerequisite({ settings: { wechat: true }, wechat_available: false }), "not_installed");
  assert.equal(wechatPrerequisite(undefined), "unknown");
});

test("saved route agents are normalized to the same keys as the assistant picker", () => {
  const rules = routingRules({ roles: { code: "工程实现" }, routing: { code: { agents: ["Claude Code", "Codex CLI", "Gone"] } } });
  assert.deepEqual(normalizedRules(rules, catalog, aliases).code.agents, ["Claude", "Codex"]);
});

test("saved assistant names match regardless of case", () => {
  assert.deepEqual(assistantKeys(["codex", "CLAUDE CODE", "deepseek"], catalog, aliases), ["Codex", "Claude", "DeepSeek"]);
});

test("a non-ready collector install is reported as a failure", () => {
  assert.equal(collectorInstallOutcome({ state: "missing", message: "未找到安装脚本" }).failed, true);
  assert.equal(collectorInstallOutcome({ state: "ready" }).failed, false);
});

test("unsaved model input typed in the wizard travels with the AI step like the legacy wizard", () => {
  const payload = aiSetupPayload(["Codex"], {}, { customApi: "https://api.deepseek.com/v1/", model: " deepseek-chat " });
  assert.equal(payload.builtin_provider, "OpenAI 兼容");
  assert.equal(payload.provider, "OpenAI 兼容");
  assert.equal(payload.builtin_model, "deepseek-chat");
  assert.equal(payload.custom_api, "https://api.deepseek.com/v1");
  assert.deepEqual(payload.selected, ["Codex"]);
});

test("pickDefaultAgents prioritizes category over task_type over global and respects availableAgents", () => {
  const rules = [
    { enabled: true, scope: { kind: "global", value: "" }, default_agent: "DeepSeek" },
    { enabled: true, scope: { kind: "task_type", value: "工程实现" }, default_agent: "Codex" },
    { enabled: true, scope: { kind: "category", value: "工作" }, default_agent: "Claude" },
    { enabled: false, scope: { kind: "category", value: "禁用" }, default_agent: "Codex" },
  ];
  assert.deepEqual(pickDefaultAgents(rules, { categoryName: "工作", taskType: "工程实现", availableAgents: ["Codex", "Claude", "DeepSeek"] }), ["Claude"]);
  assert.deepEqual(pickDefaultAgents(rules, { categoryName: "工程实现", availableAgents: ["Codex", "Claude", "DeepSeek"] }), ["Codex"]);
  assert.deepEqual(pickDefaultAgents(rules, { categoryName: "禁用", availableAgents: ["Codex", "Claude", "DeepSeek"] }), ["DeepSeek"]);
  assert.deepEqual(pickDefaultAgents(rules, { categoryName: "工作", availableAgents: ["Codex", "DeepSeek"] }), ["DeepSeek"]);
});
