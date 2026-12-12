import assert from "node:assert/strict";
import { test } from "node:test";
import {
  NEXT_CATEGORY_COLORS,
  filterAndGroupBoardCards,
  nextCategoryColorVar,
  nextGreeting,
  pendingSummaryData,
  resolveNextCategoryColorId,
} from "./nextBoardHelpers.ts";

test("nextGreeting selects time-of-day greeting", () => {
  assert.equal(nextGreeting(2), "夜深了。");
  assert.equal(nextGreeting(9), "早上好。");
  assert.equal(nextGreeting(15), "下午好。");
  assert.equal(nextGreeting(21), "晚上好。");
});

test("pendingSummaryData follows inbox types, not needs_verification cards", () => {
  const types = [
    { type: "candidate", label: "候选卡", count: 3 },
    { type: "verification", label: "待核验", count: 2 },
    { type: "proposal", label: "未答复提议", count: 1 },
    { type: "review", label: "派单回顾", count: 0 },
  ];
  assert.deepEqual(pendingSummaryData(types, 6), {
    total: 6,
    verificationCount: 2,
    candidateCount: 3,
    parts: ["2 条待核验", "3 条候选卡", "1 条未答复提议"],
  });
  // 总数与侧栏徽标（各类型之和）一致；处理完一条后立即少一条
  assert.equal(pendingSummaryData(types.map((row) => row.type === "candidate" ? { ...row, count: 2 } : row)).total, 5);
  assert.deepEqual(pendingSummaryData([], 0), { total: 0, verificationCount: 0, candidateCount: 0, parts: [] });
  assert.deepEqual(pendingSummaryData(undefined, 4), { total: 4, verificationCount: 0, candidateCount: 0, parts: ["4 条待处理"] });
});

test("resolveNextCategoryColorId maps v1.1 and legacy category colors", () => {
  assert.equal(NEXT_CATEGORY_COLORS.length, 8);
  assert.equal(resolveNextCategoryColorId("teal"), "teal");
  assert.equal(resolveNextCategoryColorId("sage"), "teal");
  assert.equal(resolveNextCategoryColorId("lavender"), "indigo");
  assert.equal(resolveNextCategoryColorId(undefined, 2), "sky");
  assert.equal(nextCategoryColorVar("plum"), "var(--next-cat-plum)");
});

test("filterAndGroupBoardCards caps pins at 3, excludes done from pins, and respects @done", () => {
  const categories = [{ id: "c1", name: "工作", color: "sky" }];
  const projects = [
    { id: "p1", name: "Card 1", category: "c1", status: "in_progress", goal: "Goal 1" },
    { id: "p2", name: "Card 2", category: "c1", status: "pending", goal: "Goal 2" },
    { id: "p3", name: "Card 3", category: "", status: "blocked", goal: "Goal 3" },
    { id: "p4", name: "Card 4", category: "c1", status: "in_progress", goal: "Goal 4" },
    { id: "p5", name: "Done Card", category: "c1", status: "done", goal: "Goal 5" },
  ];

  const allView = filterAndGroupBoardCards({
    projects,
    categories,
    pins: ["p2", "p1", "p3", "p4", "p5"],
    ongoingOrdering: ["p4"],
    category: "@all",
    status: "",
    query: "",
  });
  assert.deepEqual(allView.activePins.map((c) => c.id), ["p2", "p1", "p3"]);
  assert.deepEqual(allView.ongoingList.map((c) => c.id), ["p4"]);

  const doneView = filterAndGroupBoardCards({
    projects,
    categories,
    pins: ["p1", "p5"],
    ongoingOrdering: [],
    category: "@done",
    status: "",
    query: "",
  });
  assert.equal(doneView.activePins.length, 0);
  assert.deepEqual(doneView.ongoingList.map((c) => c.id), ["p5"]);
});
