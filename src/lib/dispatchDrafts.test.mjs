import assert from "node:assert/strict";
import { test } from "node:test";
import {
  cancelDispatchGeneration, clearDispatchDraft, generateDispatchDraft, getDispatchDraft,
  selectionContext, stepAgentNames, stepRecipientsToApply, syncBriefFieldsInPrompt, updateDispatchDraft,
} from "./dispatchDrafts.ts";

const saved = new Map();
Object.defineProperty(globalThis, "localStorage", {
  value: {
    getItem: key => saved.get(key),
    setItem: (key, value) => saved.set(key, value),
    removeItem: key => saved.delete(key),
  },
});

test("a card draft saves edits and selected skills, and completion clears only that card", () => {
  updateDispatchDraft("first", { prompt: "edited", manualSkills: ["review"], selected: ["step-1"] });
  updateDispatchDraft("second", { prompt: "other" });
  const persisted = JSON.parse(saved.get("workbench.dispatchDraft.v1.first"));
  assert.equal(persisted.prompt, "edited");
  assert.deepEqual(persisted.manualSkills, ["review"]);
  assert.deepEqual(persisted.selected, ["step-1"]);
  clearDispatchDraft("first");
  assert.equal(saved.has("workbench.dispatchDraft.v1.first"), false);
  assert.equal(getDispatchDraft("first").prompt, "");
  assert.equal(getDispatchDraft("second").prompt, "other");
});

test("cancel preserves old text and a late response cannot overwrite the next generation", async () => {
  updateDispatchDraft("cancel", { prompt: "existing" });
  let finish;
  let signal;
  const pending = generateDispatchDraft("cancel", value => {
    signal = value;
    return new Promise(resolve => { finish = resolve; });
  });
  assert.ok(getDispatchDraft("cancel").controller);
  cancelDispatchGeneration("cancel");
  assert.equal(signal.aborted, true);
  assert.equal(getDispatchDraft("cancel").prompt, "existing");
  await generateDispatchDraft("cancel", async () => ({ prompt: "new", notice: "local template" }));
  finish({ prompt: "late" });
  await pending;
  assert.equal(getDispatchDraft("cancel").prompt, "new");
  assert.equal(getDispatchDraft("cancel").notice, "local template");
  assert.equal(getDispatchDraft("cancel").controller, undefined);
});

test("without an open card the response still saves the generated draft", async () => {
  await generateDispatchDraft("background", async () => ({
    prompt: "finished in background", promptScope: "scope",
  }));
  const persisted = JSON.parse(saved.get("workbench.dispatchDraft.v1.background"));
  assert.equal(persisted.prompt, "finished in background");
  assert.equal(persisted.promptScope, "scope");
  assert.equal("controller" in persisted, false);
});

test("syncBriefFieldsInPrompt updates goal and completion_criteria lines in rendered brief", () => {
  const rendered = [
    "【任务派单｜C1 测试】",
    "- 首发助手：Claude",
    "",
    "一、核心目标",
    "- 目标：",
    "- 完成标准：",
    "- 截止时间：未设置",
  ].join("\n");
  const updated = syncBriefFieldsInPrompt(rendered, "完成重构", "单测全绿\n无类型错误");
  assert.match(updated, /- 目标：完成重构\n- 完成标准：单测全绿\n无类型错误\n- 截止时间：未设置/);
});

const nodes = [
  { id: "a", agents: ["Codex CLI"] },
  { id: "b", agents: ["Claude Code"] },
  { id: "c", agents: ["Gone Agent"] },
  { id: "d" },
  { id: "e", agents: ["Codex CLI", "Claude Code"] },
];
const available = ["Codex CLI", "Claude Code", "Gemini CLI"];

test("step agents: selected steps union, else whole card union, unmapped ignored", () => {
  assert.deepEqual(stepAgentNames(nodes, ["a", "b"], available), ["Codex CLI", "Claude Code"]);
  assert.deepEqual(stepAgentNames(nodes, ["b"], available), ["Claude Code"]);
  assert.deepEqual(stepAgentNames(nodes, [], available), ["Codex CLI", "Claude Code"]);
  assert.deepEqual(stepAgentNames(nodes, ["c", "d"], available), []);
  assert.equal(selectionContext(["b", "a"]), selectionContext(["a", "b"]));
});

test("recipient priority: manual draft > step agents; preference only fills when nothing else", () => {
  const base = { touched: false, auto: false, contextChanged: false, recipients: [], stepAgents: ["Codex CLI"] };
  // 空选择：步骤助手预选
  assert.deepEqual(stepRecipientsToApply(base), ["Codex CLI"]);
  // 没有步骤助手：不动，留给分类偏好
  assert.equal(stepRecipientsToApply({ ...base, stepAgents: [] }), undefined);
  // 分类偏好预选过的（auto）会被步骤助手替换
  assert.deepEqual(stepRecipientsToApply({ ...base, auto: true, recipients: ["Gemini CLI"] }), ["Codex CLI"]);
  // 用户手动改过的草稿同一选择上下文内不被覆盖
  assert.equal(stepRecipientsToApply({ ...base, touched: true, recipients: ["Gemini CLI"] }), undefined);
  // 没有标记的非空旧草稿视为用户的选择
  assert.equal(stepRecipientsToApply({ ...base, recipients: ["Gemini CLI"] }), undefined);
  // 用户换了选中的步骤（上下文变化）后重新按步骤预选
  assert.deepEqual(stepRecipientsToApply({ ...base, touched: true, contextChanged: true, recipients: ["Gemini CLI"] }), ["Codex CLI"]);
  // 已一致时不重复写入
  assert.equal(stepRecipientsToApply({ ...base, auto: true, recipients: ["Codex CLI"] }), undefined);
});
