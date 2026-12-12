import assert from "node:assert/strict";
import { test } from "node:test";
import {
  SETTINGS_GROUPS,
  contentKey,
  messagesDefaults,
  timeDefaults,
  formatDateTime,
  formatMigrationAction,
  formatMigrationFailure,
  groupOfTab,
  legacyTabVisible,
  resolveSettingsTab,
  settingsTabs,
} from "./nextSettings.ts";

test("groups keep the nine tabs under the four decided groups", () => {
  assert.deepEqual(SETTINGS_GROUPS.map(group => group.label), ["消息与采集", "模型与助手", "我", "系统"]);
  assert.deepEqual(SETTINGS_GROUPS[0].tabs.map(tab => tab.id), ["messages"]);
  assert.deepEqual(SETTINGS_GROUPS[1].tabs.map(tab => tab.id), ["models", "assistants", "preferences"]);
  assert.deepEqual(SETTINGS_GROUPS[2].tabs.map(tab => tab.id), ["identity"]);
  assert.deepEqual(SETTINGS_GROUPS[3].tabs.map(tab => tab.id), ["time", "interface", "legacy", "diagnostics"]);
  assert.equal(settingsTabs().length, 9);
  assert.equal(groupOfTab("assistants"), "models-assistants");
});

test("legacy tab and its entry button share one condition", () => {
  assert.equal(legacyTabVisible(false, false), false);
  assert.equal(legacyTabVisible(true, false), true);
  assert.equal(legacyTabVisible(false, true), true);
  assert.equal(settingsTabs(false).some(tab => tab.id === "legacy"), false);
  assert.equal(settingsTabs(true).some(tab => tab.id === "legacy"), true);
});

test("resolveSettingsTab falls back to messages for unknown or hidden tabs", () => {
  assert.equal(resolveSettingsTab("identity", false), "identity");
  assert.equal(resolveSettingsTab("legacy", false), "messages");
  assert.equal(resolveSettingsTab("legacy", true), "legacy");
  assert.equal(resolveSettingsTab("nope", true), "messages");
  assert.equal(resolveSettingsTab(undefined, true), "messages");
});

test("migration actions render as 类型：说明 and never leak paths or unknown fields", () => {
  const line = formatMigrationAction({ source: "X:/legacy/onboarding.json", target: "Y:/data/onboarding.json", action: "merge_onboarding", extra: "secret" });
  assert.equal(line, "合并配置：onboarding.json");
  assert.ok(!line.includes("C:") && !line.includes("secret") && !line.includes("{"));
  assert.equal(formatMigrationAction("复制日程"), "复制日程");
  assert.equal(formatMigrationAction({ kind: "config" }), "迁移项");
  assert.equal(formatMigrationAction({ action: "copy_calendar", target: "/x/y/calendar.json" }), "复制：calendar.json");
  assert.equal(formatMigrationFailure({ action: "merge_wechat", source: "/a/b/wechat.json", error: "拒绝访问" }), "合并配置：wechat.json 失败（拒绝访问）");
  assert.equal(formatMigrationFailure("出错了"), "出错了");
});

test("formatDateTime uses a 24-hour zh-CN layout", () => {
  assert.equal(formatDateTime(new Date(2026, 11, 5, 22, 46, 40)), "2026-12-05 22:46");
  assert.equal(formatDateTime(new Date(2026, 11, 5, 7, 5, 0)), "2026-12-05 07:05");
  assert.equal(formatDateTime(undefined), "未知");
  assert.equal(formatDateTime("not a date"), "未知");
  assert.equal(formatDateTime(new Date(2026, 0, 2, 0, 0, 0).getTime() / 1000, "seconds"), "2026-01-02 00:00");
});

test("fileName handles Windows backslash paths", () => {
  const line = formatMigrationAction({ action: "merge_onboarding", target: "X:\\legacy\\data\\onboarding.json" });
  assert.equal(line, "合并配置：onboarding.json");
  assert.ok(!line.includes("legacy"));
  assert.equal(formatMigrationFailure({ action: "copy_x", source: "X:\\a\\b.json", error: "拒绝" }), "复制：b.json 失败（拒绝）");
});

test("contentKey ignores array identity, notices real changes", () => {
  assert.equal(contentKey([{ a: 1 }]), contentKey([{ a: 1 }]));
  assert.notEqual(contentKey([{ a: 1 }]), contentKey([{ a: 2 }]));
  assert.equal(contentKey(undefined), contentKey(null));
});

test("form defaults fall back safely before setup arrives and read saved values after", () => {
  assert.deepEqual(messagesDefaults(undefined), { wechat: false, scheduleMode: "manual", intervalHours: "2", fixedTimes: ["09:00", "21:00"] });
  const saved = messagesDefaults({ settings: { wechat: true, wechat_schedule_mode: "fixed_times", fixed_times: ["07:30"] } });
  assert.equal(saved.wechat, true);
  assert.deepEqual(saved.fixedTimes, ["07:30"]);
  assert.deepEqual(timeDefaults(undefined), { timezone: "auto", briefMode: "daily", briefTime: "09:00" });
  assert.deepEqual(timeDefaults({ settings: { time_zone: "Asia/Tokyo", brief_time: "08:05", brief_mode: "off" } }), { timezone: "Asia/Tokyo", briefMode: "off", briefTime: "08:05" });
});
