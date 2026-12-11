import assert from "node:assert/strict";
import { test } from "node:test";
import {
  collectionResultLine, currentStageSentence, failureSentence, formatMoment, friendlyWechatError, lastRunLine, overallPercent,
  sourceLabel, stalledHint, toolLabel, visibleTypes,
} from "./nextInbox.ts";

const run = (patch = {}) => ({ state: "running", stage: "history", elapsed_seconds: 12, stages: [], ...patch });

test("内部词换成大白话", () => {
  assert.equal(sourceLabel("wechat"), "微信");
  assert.equal(sourceLabel(""), "手动");
  assert.equal(toolLabel("create_calendar_entry"), "新建日程");
  assert.equal(toolLabel("some_internal_tool"), "助手建议");
});

test("总体进度按阶段推算，不展示逐阶段列表", () => {
  assert.equal(overallPercent(run({ stage: "prepare" })), 0);
  assert.equal(overallPercent(run({ stage: "history" })), 20);
  assert.equal(overallPercent(run({ stage: "history", progress: { completed: 1, total: 2 } })), 25);
  assert.equal(overallPercent(run({ stage: "brief" })), 90);
  assert.equal(currentStageSentence(run({ stage: "binding" })), "当前阶段：整理附件");
  assert.ok(!currentStageSentence(run({ stage: "binding" })).includes("绑定"));
});

test("失败只写一次失败阶段与原因", () => {
  const failed = run({ state: "failed", stage: "history", stages: [
    { stage: "discover", state: "success" }, { stage: "history", state: "failed", error_detail: "读取超时" }] });
  assert.equal(failureSentence(failed), "在「读取历史消息」阶段失败：读取超时");
});

test("顶部一行状态与停滞提示", () => {
  assert.equal(lastRunLine(undefined), "还没有采集记录");
  assert.equal(lastRunLine(run({ state: "success", started_at: "2026-12-11T09:30:00", elapsed_seconds: 42 })), "上次采集 2026-12-11 09:30 · 成功 · 耗时 42 秒");
  const now = Date.parse("2026-12-11T10:10:00Z");
  assert.match(stalledHint(run({ last_progress_at: "2026-12-11T10:00:00Z" }), now), /已 10 分钟没有进展.*设置 → 诊断/);
});

test("时间一律 24 小时制", () => {
  assert.equal(formatMoment("2026-12-11T09:30:00"), "2026-12-11 09:30");
});

test("采集结果一句话", () => {
  assert.equal(collectionResultLine({ total_messages: 5, watermark_advanced: false }), "已归档 5 条消息，采集进度没有前移");
  assert.ok(!collectionResultLine({ total_messages: 5, watermark_advanced: true }).includes("水位线"));
});

test("类型筛选：待处理隐藏 0 项，已处理只留有记录的", () => {
  const types = [{ type: "candidate", count: 2 }, { type: "review", count: 0 }, { type: "proposal", count: 0 }];
  assert.deepEqual(visibleTypes(types, "pending", [], "").map(row => row.type), ["candidate"]);
  assert.deepEqual(visibleTypes(types, "pending", [], "review").map(row => row.type), ["candidate", "review"]);
  assert.deepEqual(visibleTypes(types, "handled", ["proposal"], "").map(row => row.type), ["proposal"]);
});

test("带时区的时间按工作台时区换算，不跟浏览器时区", () => {
  const browser = process.env.TZ;
  assert.equal(formatMoment("2026-12-11T01:30:00Z", "Asia/Shanghai"), "2026-12-11 09:30");
  assert.equal(formatMoment("2026-12-11T01:30:00Z", "America/New_York"), "2026-12-10 20:30");
  assert.equal(lastRunLine(run({ state: "success", finished_at: "2026-12-11T01:30:00Z", elapsed_seconds: 1 }), "Asia/Shanghai"), "上次采集 2026-12-11 09:30 · 成功 · 耗时 1 秒");
  assert.ok(browser === undefined || typeof browser === "string");
});

test("后端英文错误换成中文", () => {
  assert.equal(friendlyWechatError("wechat log not found or restricted"), "该归档位于受保护子树，工作台无法分析。");
  assert.equal(friendlyWechatError("模型超时"), "模型超时");
});
