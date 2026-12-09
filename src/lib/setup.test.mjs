import assert from "node:assert/strict";
import { test } from "node:test";
import {
  aiSetupPayload, assistantKeys, normalizedRules, collectorInstallOutcome, detectedAssistantKeys, routingRules, skillInstallOutcome,
  wechatPrerequisite,
} from "./setup.ts";

const catalog = { "Codex CLI": "Codex", Claude: "Claude", "Gemini CLI": "Gemini", DeepSeek: "DeepSeek" };
const aliases = { "Codex CLI": "Codex", Claude: "Claude", "Claude Code": "Claude", "Gemini CLI": "Gemini", Codex: "Codex", DeepSeek: "DeepSeek" };

test("detected CLI labels become selectable assistant keys without duplicates", () => {
  const installed = [{ label: "Codex CLI", command: "codex" }, { label: "Claude", command: "claude" },
    { label: "Claude", command: "claude" }, { label: "WorkBuddy", command: "wb" }];
  assert.deepEqual(detectedAssistantKeys(installed, catalog, aliases), ["Codex CLI", "Claude"]);
  assert.deepEqual(detectedAssistantKeys(undefined, catalog, aliases), []);
});

test("saved assistant names are normalized to catalog keys through aliases", () => {
  assert.deepEqual(assistantKeys(["Claude Code", "Codex", "Claude", "Unknown", "Gemini CLI"], catalog, aliases),
    ["Claude", "Codex CLI", "Gemini CLI"]);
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
  const payload = aiSetupPayload(["Codex CLI"], {
    code: { name: "工程实现", agents: ["Codex CLI", "Claude"], model: "", instruction: "" },
    custom_a: { name: "排期", agents: ["Claude"], model: "", instruction: "x" },
  });
  assert.deepEqual(payload.selected, ["Codex CLI"]);
  assert.deepEqual(payload.routing.code.agents, ["Codex CLI"]);
  assert.equal(payload.routing.code.agent, "Codex CLI");
  assert.deepEqual(payload.routing.custom_a.agents, []);
  assert.equal(payload.routing.custom_a.agent, "");
  assert.deepEqual(payload.roles, { code: "工程实现", custom_a: "排期" });
  assert.equal(payload.preserve_routes, true);
  for (const key of ["provider", "builtin_provider", "builtin_model", "custom_api"]) assert.equal(key in payload, false);
});

test("skill installation results are classified by state", () => {
  assert.deepEqual(skillInstallOutcome({ state: "ready", message: "工作台技能已安装", target: "C:/x/workbench-ops" }),
    { tone: "success", text: "工作台技能已安装", target: "C:/x/workbench-ops", canOverwrite: false });
  assert.equal(skillInstallOutcome({ state: "exists", target: "t" }).canOverwrite, true);
  assert.equal(skillInstallOutcome({ state: "error" }).tone, "danger");
  assert.equal(skillInstallOutcome({ state: "missing" }).text, "未找到内置工作台技能");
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
  const rules = routingRules({ roles: { code: "工程实现" }, routing: { code: { agents: ["Claude Code", "Codex", "Gone"] } } });
  assert.deepEqual(normalizedRules(rules, catalog, aliases).code.agents, ["Claude", "Codex CLI"]);
});

test("saved assistant names match regardless of case", () => {
  assert.deepEqual(assistantKeys(["codex", "CLAUDE CODE", "deepseek"], catalog, aliases), ["Codex CLI", "Claude", "DeepSeek"]);
});

test("a non-ready collector install is reported as a failure", () => {
  assert.equal(collectorInstallOutcome({ state: "missing", message: "未找到安装脚本" }).failed, true);
  assert.equal(collectorInstallOutcome({ state: "ready" }).failed, false);
});

test("unsaved model input typed in the wizard travels with the AI step like the legacy wizard", () => {
  const payload = aiSetupPayload(["Codex CLI"], {}, { customApi: "https://api.deepseek.com/v1/", model: " deepseek-chat " });
  assert.equal(payload.builtin_provider, "OpenAI 兼容");
  assert.equal(payload.provider, "OpenAI 兼容");
  assert.equal(payload.builtin_model, "deepseek-chat");
  assert.equal(payload.custom_api, "https://api.deepseek.com/v1");
  assert.deepEqual(payload.selected, ["Codex CLI"]);
});
