import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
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

test("defaults all units to next, respects stored legacy and falls back when storage fails or is corrupt", () => {
  const allNext = {
    shell: "next",
    board: "next",
    card: "next",
    dispatch: "next",
    calendar: "next",
    inbox: "next",
    settings: "next",
  };
  assert.deepEqual(readPageVersions(makeMemoryStorage()), allNext);

  const brokenStorage = {
    getItem() { throw new Error("SecurityError"); },
    setItem() { throw new Error("QuotaExceededError"); },
  };
  assert.equal(readPageVersions(brokenStorage).board, "next");
  assert.equal(writePageVersion("board", "legacy", brokenStorage), false);

  const corruptStorage = makeMemoryStorage({
    "workbench.ui.pageVersions": "{not-valid-json",
  });
  assert.deepEqual(readPageVersions(corruptStorage), allNext);

  const weirdValueStorage = makeMemoryStorage({
    "workbench.ui.pageVersions": JSON.stringify({ board: "beta", inbox: "legacy", card: "next" }),
  });
  const parsed = readPageVersions(weirdValueStorage);
  assert.equal(parsed.board, "next");
  assert.equal(parsed.inbox, "legacy");
  assert.equal(parsed.card, "next");
  assert.equal(parsed.calendar, "next");
});

test("persists and restores page version switches", () => {
  const storage = makeMemoryStorage();
  assert.equal(writePageVersion("board", "legacy", storage), true);
  assert.equal(readPageVersions(storage).board, "legacy");
  assert.equal(readPageVersions(storage).calendar, "next");

  assert.equal(writePageVersion("board", "next", storage), true);
  assert.equal(readPageVersions(storage).board, "next");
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

test("every unit registers a next page and the panel shows the version that actually renders", () => {
  const dir = new URL("../components/", import.meta.url);
  const sources = ["NextShell", "NextBoard", "NextCardPage", "NextDispatchDesk", "NextCalendar", "NextInbox", "NextSettings"]
    .map(name => readFileSync(new URL(`${name}.tsx`, dir), "utf8")).join("\n");
  for (const item of PAGE_SWITCH_ITEMS) {
    const matches = sources.match(new RegExp(`registerNextPage\\("${item.id}",`, "g")) ?? [];
    assert.equal(matches.length, 1, `${item.id} must register exactly one next page`);
  }
  const panel = readFileSync(new URL("InterfaceVersionPanel.tsx", dir), "utf8");
  assert.match(panel, /resolvePageVersion\(item\.id, versions\)/, "panel must show resolvePageVersion, not the raw stored value");

  clearNextPages();
  const versions = readPageVersions(makeMemoryStorage());
  for (const item of PAGE_SWITCH_ITEMS) {
    assert.equal(versions[item.id], "next");
    assert.equal(resolvePageVersion(item.id, versions), "legacy", `${item.id} without registration falls back to legacy`);
    registerNextPage(item.id, () => null);
    assert.equal(resolvePageVersion(item.id, versions), "next");
  }
  clearNextPages();
});
