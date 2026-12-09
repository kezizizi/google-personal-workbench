import assert from "node:assert/strict";
import { test } from "node:test";
import { overlayDefinition } from "./overlays.ts";

test("resolves the registered drawer and dialog presentations", () => {
  assert.deepEqual(overlayDefinition("brief", {}), { title: "每日简报", kind: "sheet" });
  assert.deepEqual(overlayDefinition("settings", {}), { title: "设置", kind: "dialog", wide: true });
  assert.equal(overlayDefinition(undefined, {}), undefined);
});

test("only resolves an overlay when its required data is available", () => {
  for (const id of ["create", "category", "schedule"]) {
    assert.equal(overlayDefinition(id, {}), undefined);
    assert.equal(overlayDefinition(id, { overview: true }).kind, "dialog");
  }
  assert.equal(overlayDefinition("terminal", { overview: true }), undefined);
  assert.equal(overlayDefinition("terminal", { terminal: true }).title, "助手终端");
  assert.equal(overlayDefinition("setup", {}).title, "开始使用个人工作台");
});
