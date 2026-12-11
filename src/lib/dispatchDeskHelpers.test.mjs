import assert from "node:assert/strict";
import test from "node:test";
import {
  disabledSendReason,
  filterDispatchedWorkspaces,
  groupWorkspaces,
  isDuplicateAssignmentPrompt,
  orderRuns,
} from "./dispatchDeskHelpers.ts";

test("orderRuns places lead runs before their assignment children", () => {
  const runs = [
    { id: "run-assign-2", role: "assignment", parent_run_id: "run-lead", created_at: "2026-12-11T10:02:00Z" },
    { id: "run-solo", role: "solo", created_at: "2026-12-11T10:00:00Z" },
    { id: "run-lead", role: "lead", created_at: "2026-12-11T10:01:00Z" },
    { id: "run-assign-1", role: "assignment", parent_run_id: "run-lead", created_at: "2026-12-11T10:01:30Z" },
  ];
  const ordered = orderRuns(runs);
  assert.deepEqual(
    ordered.map((r) => r.id),
    ["run-solo", "run-lead", "run-assign-1", "run-assign-2"],
  );
});

test("filterDispatchedWorkspaces excludes cards without runs", () => {
  const projects = [
    { id: "CARD-1", name: "已派单卡", status: "in_progress" },
    { id: "CARD-2", name: "未派单卡", status: "pending" },
    { id: "CARD-3", name: "已归档已派单", status: "done" },
    { id: "CARD-4", name: "已归档未派单", status: "archived" },
  ];
  const runs = [
    { id: "run-1", card_id: "CARD-1", created_at: "2026-12-11T10:00:00Z" },
    { id: "run-2", card_id: "CARD-3", created_at: "2026-12-11T09:00:00Z" },
    { id: "run-deleted", card_id: "CARD-MISSING", created_at: "2026-12-11T08:00:00Z" },
  ];
  const grouped = groupWorkspaces(projects, runs);
  const active = filterDispatchedWorkspaces(grouped, false);
  const archived = filterDispatchedWorkspaces(grouped, true);

  assert.deepEqual(active.map((w) => w.id), ["CARD-1"]);
  assert.deepEqual(archived.map((w) => w.id), ["CARD-3", "CARD-MISSING"]);
});

test("isDuplicateAssignmentPrompt detects duplicate prompt on assignment sub-run", () => {
  const assignmentRun = { role: "assignment", instruction: "  请检查测试结果  " };
  const soloRun = { role: "solo", instruction: "请检查测试结果" };

  assert.equal(
    isDuplicateAssignmentPrompt(assignmentRun, { kind: "user_message", prompt: true, text: "请检查测试结果" }),
    true,
  );
  assert.equal(
    isDuplicateAssignmentPrompt(assignmentRun, { kind: "user_message", prompt: false, text: "请检查测试结果" }),
    false,
  );
  assert.equal(
    isDuplicateAssignmentPrompt(soloRun, { kind: "user_message", prompt: true, text: "请检查测试结果" }),
    false,
  );
});

test("groupWorkspaces uses safe placeholder name for deleted cards", () => {
  const grouped = groupWorkspaces([], [{ id: "run-del", card_id: "CARD-DELETED-99", created_at: "2026-12-11T10:00:00Z" }]);
  const ws = grouped.get("CARD-DELETED-99");
  assert.equal(ws?.name, "已删除的行动卡");
  assert.equal(ws?.archived, true);
});

test("disabledSendReason explains why send is disabled", () => {
  assert.equal(disabledSendReason("send", "hello", { state: "running" }, false), "正在发送…");
  assert.equal(disabledSendReason("interrupt", "hello", { state: "running" }, false), "正在中断…");
  assert.equal(disabledSendReason("resume", "hello", { state: "done" }, true), "正在恢复…");
  assert.equal(disabledSendReason(false, "hello", { state: "queued" }, false), "排队中，开始运行后可发送");
  assert.equal(disabledSendReason(false, "hello", { state: "done" }, false), "当前运行已结束且不支持继续");
  assert.equal(disabledSendReason(false, "   ", { state: "running" }, true), "输入内容后可发送");
  assert.equal(disabledSendReason(false, "继续", { state: "running" }, false), "");
  assert.equal(disabledSendReason(false, "继续", { state: "done" }, true), "");
});

test("stepLabels shows step text and keeps ids for the details fold", async () => {
  const { stepLabels } = await import("./dispatchDeskHelpers.ts");
  const card = { action_graph: { version: 1, nodes: [{ id: "s_4fbd16d4", text: "实现三层精简卡片" }], edges: [] } };
  assert.deepEqual(stepLabels(card, ["s_4fbd16d4", "s_gone"]), [
    { id: "s_4fbd16d4", label: "实现三层精简卡片" },
    { id: "s_gone", label: "已删除的步骤" },
  ]);
  assert.deepEqual(stepLabels(undefined, ["s_1"]), [{ id: "s_1", label: "已删除的步骤" }]);
});
