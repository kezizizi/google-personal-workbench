import assert from "node:assert/strict";
import { test } from "node:test";
import { describeActivity } from "./cardActivity.ts";

const entry = (over) => ({
  id: "a1", at: "2026-12-11T10:00:00", card_id: "c1", entity: "card", entity_id: "c1", action: "updated", revision: 1,
  actor: { kind: "user", name: "", dispatch_id: "", candidate_id: "", source: "ui" }, changes: {}, ...over,
});

test("known event types and sources are shown in Chinese", () => {
  const proposed = describeActivity(entry({ entity: "proposal", action: "proposed", actor: { kind: "assistant", name: "内置助手", dispatch_id: "", candidate_id: "", source: "palette" } }));
  assert.equal(proposed.what, "提交了提案");
  assert.equal(proposed.source, "命令面板");
  assert.equal(describeActivity(entry({ entity: "dispatch", action: "dispatched" })).what, "发起了派单");
  assert.equal(describeActivity(entry({ actor: { kind: "user", name: "", dispatch_id: "", candidate_id: "", source: "fixture" } })).source, "示例数据");
});

test("unknown event types and source codes fall back to 系统记录", () => {
  const view = describeActivity(entry({ entity: "widget", action: "frobnicated", actor: { kind: "system", name: "", dispatch_id: "", candidate_id: "", source: "some_internal_code" } }));
  assert.equal(view.what, "系统记录");
  assert.equal(view.source, "系统记录");
  assert.doesNotMatch(`${view.what}${view.source}`, /[a-z]{4,}/);
});
