import assert from "node:assert/strict";
import { test } from "node:test";
import { confirmText, connectionBadge, handshakeSummary, installLabel, tokenSummary } from "./connections.ts";

test("each state has a label and the install button follows it", () => {
  assert.deepEqual(["unavailable", "not_installed", "current", "outdated", "broken"].map(state => connectionBadge(state).label),
    ["未检测到助手", "未安装", "已是最新", "需要更新", "已损坏"]);
  assert.equal(installLabel({ state: "not_installed" }), "安装");
  assert.equal(installLabel({ state: "outdated" }), "更新");
  assert.equal(installLabel({ state: "broken" }), "更新");
  assert.equal(installLabel({ state: "current" }), undefined);
  assert.equal(installLabel({ state: "unavailable" }), undefined);
});

test("token summaries only carry times", () => {
  assert.equal(tokenSummary({ state: "none", created_at: 0, last_used_at: 0, revoked_at: 0 }), "尚未生成长期令牌");
  assert.match(tokenSummary({ state: "active", created_at: 1760000000, last_used_at: 0, revoked_at: 0 }), /尚未使用/);
  assert.match(tokenSummary({ state: "active", created_at: 1760000000, last_used_at: 1760000100, revoked_at: 0 }), /最近使用/);
  assert.match(tokenSummary({ state: "revoked", created_at: 1760000000, last_used_at: 0, revoked_at: 1760000200 }), /已于 .* 撤销/);
});

test("handshake and confirmation texts", () => {
  assert.equal(handshakeSummary(null), "");
  assert.match(handshakeSummary({ ok: true, tool_count: 10, error: "" }), /10 个/);
  assert.match(handshakeSummary({ ok: false, tool_count: 0, error: "握手超时" }), /握手失败：握手超时/);
  const row = { name: "Codex", config_path: "C:/x/config.toml" };
  assert.match(confirmText("install", row).join(""), /令牌将保存在这个文件里/);
  assert.match(confirmText("install", row).join(""), /C:\/x\/config.toml/);
  assert.match(confirmText("install", row).join(""), /workbench_manual/);
  assert.match(confirmText("regenerate", row).join(""), /旧令牌立刻失效/);
  assert.match(confirmText("remove", row).join(""), /撤销/);
  assert.match(confirmText("remove_legacy", row).join(""), /personal-workbench/);
});
