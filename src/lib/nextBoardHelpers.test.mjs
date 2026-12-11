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

test("pendingSummaryData counts needs_verification cards and candidates", () => {
  const projects = [
    { id: "1", name: "A", category: "", status: "needs_verification" },
    { id: "2", name: "B", category: "", status: "in_progress" },
    { id: "3", name: "C", category: "", status: "needs_verification" },
  ];
  assert.deepEqual(pendingSummaryData(projects, 3), {
    total: 5,
    verificationCount: 2,
    candidateCount: 3,
    parts: ["2 条待核验", "3 条候选卡"],
  });
  assert.deepEqual(pendingSummaryData([projects[1]], 0), {
    total: 0,
    verificationCount: 0,
    candidateCount: 0,
    parts: [],
  });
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
