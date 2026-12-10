import assert from "node:assert/strict";
import { test } from "node:test";
import {
  PAGE_SWITCH_ITEMS,
  clearNextPages,
  getNextPage,
  readPageVersions,
  registerNextPage,
  resolvePageVersion,
  writePageVersion,
} from "./pageSwitch.ts";

function makeMemoryStorage(initial = {}) {
  const map = new Map(Object.entries(initial));
  return {
    getItem(key) { return map.has(key) ? map.get(key) : null; },
    setItem(key, value) { map.set(key, String(value)); },
  };
}

test("defines the seven switch units in workflow order", () => {
  assert.deepEqual(
    PAGE_SWITCH_ITEMS.map(item => item.id),
    ["shell", "board", "card", "dispatch", "calendar", "inbox", "settings"],
  );
  assert.deepEqual(
    PAGE_SWITCH_ITEMS.map(item => item.label),
    ["导航框架", "看板", "行动卡", "派单", "日历", "收件箱", "设置"],
  );
});

test("defaults all units to legacy and falls back when storage fails or is corrupt", () => {
  assert.deepEqual(readPageVersions(makeMemoryStorage()), {
    shell: "legacy",
    board: "legacy",
    card: "legacy",
    dispatch: "legacy",
    calendar: "legacy",
    inbox: "legacy",
    settings: "legacy",
  });

  const brokenStorage = {
    getItem() { throw new Error("SecurityError"); },
    setItem() { throw new Error("QuotaExceededError"); },
  };
  assert.equal(readPageVersions(brokenStorage).board, "legacy");
  assert.equal(writePageVersion("board", "next", brokenStorage), false);

  const corruptStorage = makeMemoryStorage({
    "workbench.ui.pageVersions": "{not-valid-json",
  });
  assert.equal(readPageVersions(corruptStorage).calendar, "legacy");

  const weirdValueStorage = makeMemoryStorage({
    "workbench.ui.pageVersions": JSON.stringify({ board: "beta", inbox: "next" }),
  });
  const parsed = readPageVersions(weirdValueStorage);
  assert.equal(parsed.board, "legacy");
  assert.equal(parsed.inbox, "next");
});

test("persists and restores page version switches", () => {
  const storage = makeMemoryStorage();
  assert.equal(writePageVersion("board", "next", storage), true);
  assert.equal(readPageVersions(storage).board, "next");
  assert.equal(readPageVersions(storage).calendar, "legacy");

  assert.equal(writePageVersion("board", "legacy", storage), true);
  assert.equal(readPageVersions(storage).board, "legacy");
});

test("resolves to next only when a new component is registered", () => {
  clearNextPages();
  const versions = { ...readPageVersions(makeMemoryStorage()), board: "next" };
  assert.equal(resolvePageVersion("board", versions), "legacy");

  const FakeNextBoard = () => null;
  registerNextPage("board", FakeNextBoard);
  assert.equal(getNextPage("board"), FakeNextBoard);
  assert.equal(resolvePageVersion("board", versions), "next");

  clearNextPages();
  assert.equal(resolvePageVersion("board", versions), "legacy");
});
