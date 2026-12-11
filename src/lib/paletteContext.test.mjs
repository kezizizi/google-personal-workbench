import assert from "node:assert/strict";
import { test } from "node:test";
import { paletteShortcuts, publishSettingsTab, readSettingsTab } from "./paletteContext.ts";

test("legacy shell keeps the original shortcut rules", () => {
  assert.deepEqual(paletteShortcuts("settings", undefined, "models", false), { identity: true, scope: true, dispatch: false });
  assert.deepEqual(paletteShortcuts("calendar", undefined, "messages", false), { identity: false, scope: true, dispatch: false });
  assert.deepEqual(paletteShortcuts("board", "c1", "messages", false), { identity: false, scope: false, dispatch: true });
});

test("next shell shows identity only on the identity tab", () => {
  assert.equal(paletteShortcuts("settings", undefined, "identity", true).identity, true);
  assert.equal(paletteShortcuts("settings", undefined, "models", true).identity, false);
  assert.equal(paletteShortcuts("board", undefined, "identity", true).identity, false);
});

test("next shell shows the WeChat scope shortcut only on message sources and the inbox", () => {
  assert.equal(paletteShortcuts("settings", undefined, "messages", true).scope, true);
  assert.equal(paletteShortcuts("inbox", undefined, "messages", true).scope, true);
  for (const [view, tab] of [["settings", "identity"], ["calendar", "messages"], ["dispatch", "messages"], ["board", "messages"]]) {
    assert.equal(paletteShortcuts(view, undefined, tab, true).scope, false, `${view}/${tab}`);
  }
  assert.equal(paletteShortcuts("inbox", "c1", "messages", true).scope, false);
});

test("settings tab prefers the published tab, then the route, then messages", () => {
  publishSettingsTab();
  assert.equal(readSettingsTab(), "messages");
  assert.equal(readSettingsTab("identity"), "identity");
  publishSettingsTab("models");
  assert.equal(readSettingsTab("identity"), "models");
  publishSettingsTab();
});
