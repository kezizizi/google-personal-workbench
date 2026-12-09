import assert from "node:assert/strict";
import { test } from "node:test";
import { overlayDefinition } from "./overlays.ts";

test("resolves the registered drawer and dialog presentations", () => {
  assert.deepEqual(overlayDefinition("brief", {}), { title: "每日简报", kind: "sheet" });
  assert.deepEqual(overlayDefinition("setup", {}), { title: "开始使用个人工作台", kind: "dialog", wide: true });
  assert.equal(overlayDefinition(undefined, {}), undefined);
});

test("pages are not overlays", () => {
  for (const id of ["settings", "candidates", "import", "sync", "schedule"]) assert.equal(overlayDefinition(id, { overview: true }), undefined);
});

test("only resolves an overlay when its required data is available", () => {
  for (const id of ["create", "category"]) {
    assert.equal(overlayDefinition(id, {}), undefined);
    assert.equal(overlayDefinition(id, { overview: true }).kind, "dialog");
  }
});
