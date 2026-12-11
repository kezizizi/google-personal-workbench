import assert from "node:assert/strict";
import { test } from "node:test";
import {
  OVERDUE_LOOKBACK_DAYS, addMinutesLocal, categoryColors, entryColor, hiddenCount, isHiddenEntry, joinDateTime,
  overdueItems, pickOccurrence, splitDateTime, weekdayIndex,
} from "./nextCalendar.ts";

const todo = (extra) => ({ id: "t", revision: 1, kind: "todo", title: "待办", category: "", start_at: "", end_at: "", due_at: "2031-05-05",
  all_day: false, location: "", notes: "", status: "open", ...extra });

test("category colors follow the board palette and uncategorized stays neutral", () => {
  const colors = categoryColors([{ id: "a", name: "甲", color: "teal" }, { id: "b", name: "乙", color: "sage" }, { id: "c", name: "丙" }]);
  assert.equal(entryColor(colors, "a"), "var(--next-cat-teal)");
  assert.equal(entryColor(colors, "b"), "var(--next-cat-teal)"); // legacy sage maps to teal, same as the board
  assert.equal(entryColor(colors, "c"), "var(--next-cat-sky)"); // no color: fallback by index, same as the board
  assert.equal(entryColor(colors, ""), "var(--next-text-muted)");
  assert.equal(entryColor(colors, "gone"), "var(--next-text-muted)");
});

test("hidden filtering treats unknown categories as uncategorized", () => {
  const known = new Set(["", "a"]);
  assert.equal(isHiddenEntry(["a"], known, "a"), true);
  assert.equal(isHiddenEntry(["a"], known, "b"), false);
  assert.equal(isHiddenEntry([""], known, "gone"), true);
  assert.equal(hiddenCount(["a", "zzz"], known), 1);
});

test("overdue list merges plain todos and overdue occurrences of recurring todos", () => {
  const entries = [
    todo({ id: "p1", title: "普通逾期", due_at: "2031-05-01" }),
    todo({ id: "p2", title: "今天到期", due_at: "2031-05-08" }),
    todo({ id: "p3", title: "已完成", due_at: "2031-05-01", status: "done" }),
    todo({ id: "r1", title: "重复", due_at: "2031-05-05", recurrence: { frequency: "daily" } }),
    todo({ id: "p4", title: "隐藏分类", due_at: "2031-05-01", category: "h" }),
  ];
  const occurrences = [
    todo({ id: "r1", title: "重复", occurrence_id: "r1:2031-05-06", occurrence_date: "2031-05-06", due_at: "2031-05-06" }),
    todo({ id: "r1", title: "重复", occurrence_id: "r1:2031-05-07", occurrence_date: "2031-05-07", due_at: "2031-05-07" }),
    todo({ id: "r1", title: "重复", occurrence_id: "r1:2031-05-04", occurrence_date: "2031-05-04", due_at: "2031-05-04", status: "done" }),
    todo({ id: "r1", title: "重复", occurrence_id: "r1:2031-05-08", occurrence_date: "2031-05-08", due_at: "2031-05-08" }),
    { ...todo({ id: "e", title: "活动" }), kind: "event" },
  ];
  const items = overdueItems({ entries, occurrences, today: "2031-05-08", hidden: ["h"], known: new Set(["", "h"]) });
  assert.deepEqual(items.map(item => [item.entry.title, item.overdueDays, item.day]), [
    ["普通逾期", 7, "2031-05-01"], ["重复", 2, "2031-05-06"], ["重复", 1, "2031-05-07"],
  ]);
  assert.equal(items[1].entry.occurrence_id, "r1:2031-05-06");
  assert.equal(OVERDUE_LOOKBACK_DAYS, 60);
});

test("locating a recurring todo picks the latest open occurrence up to today, else the next one", () => {
  const occ = (day, status = "open") => ({ ...todo({ id: "r", status, due_at: day }), occurrence_id: `r:${day}`, occurrence_date: day });
  const list = [occ("2031-05-05", "done"), occ("2031-05-06"), occ("2031-05-07"), occ("2031-05-09"), { ...occ("2031-05-08"), id: "other" }];
  assert.equal(pickOccurrence(list, "r", "2031-05-08")?.occurrence_date, "2031-05-07");
  assert.equal(pickOccurrence([occ("2031-05-09"), occ("2031-05-10")], "r", "2031-05-08")?.occurrence_date, "2031-05-09");
  assert.equal(pickOccurrence([occ("2031-05-05", "done")], "r", "2031-05-08"), undefined);
});

test("date-time helpers", () => {
  assert.deepEqual(splitDateTime("2031-05-08T09:30"), { date: "2031-05-08", time: "09:30" });
  assert.deepEqual(splitDateTime("2031-05-08"), { date: "2031-05-08", time: "" });
  assert.equal(joinDateTime("2031-05-08", "09:30"), "2031-05-08T09:30");
  assert.equal(joinDateTime("2031-05-08", ""), "2031-05-08");
  assert.equal(addMinutesLocal("2031-05-08T23:30", 60), "2031-05-09T00:30");
  assert.equal(addMinutesLocal("bad", 60), "");
  assert.equal(weekdayIndex("2031-05-08"), 3); // Thursday, Monday = 0
});
