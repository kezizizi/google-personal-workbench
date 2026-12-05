import assert from "node:assert/strict";
import { test } from "node:test";
import {
  cancelDispatchGeneration, clearDispatchDraft, generateDispatchDraft, getDispatchDraft, updateDispatchDraft,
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

test("without an open card the response still saves the generated draft and assignments", async () => {
  await generateDispatchDraft("background", async () => ({
    prompt: "finished in background", assignments: { Codex: "review" }, promptScope: "scope",
  }));
  const persisted = JSON.parse(saved.get("workbench.dispatchDraft.v1.background"));
  assert.equal(persisted.prompt, "finished in background");
  assert.deepEqual(persisted.assignments, { Codex: "review" });
  assert.equal(persisted.promptScope, "scope");
  assert.equal("controller" in persisted, false);
});
