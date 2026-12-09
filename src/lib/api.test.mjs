import assert from "node:assert/strict";
import { test } from "node:test";
import { ApiError, api } from "./api.ts";

test("dispatch history serializes filters and forwards cancellation", async t => {
  const signal = new AbortController().signal;
  t.mock.method(globalThis, "fetch", async (path, options) => {
    assert.equal(path, "/api/dispatch/history?project_id=a%2Fb+%26&limit=10");
    assert.equal(options.signal, signal);
    assert.equal(options.cache, "no-store");
    return Response.json({ items: [] });
  });
  assert.deepEqual(await api.dispatchHistory({ project_id: "a/b &", limit: "10" }, signal), { items: [] });
});

test("run actions send a JSON body with CSRF to the runs endpoint", async t => {
  globalThis.document = { querySelector: () => ({ content: "fixture-token" }) };
  t.after(() => { delete globalThis.document; });
  t.mock.method(globalThis, "fetch", async (path, options) => {
    assert.equal(path, "/api/runs");
    assert.equal(options.method, "POST");
    assert.equal(options.headers["X-CSRF-Token"], "fixture-token");
    assert.equal(options.headers["Content-Type"], "application/json");
    assert.deepEqual(JSON.parse(options.body), { action: "start", agent: "Claude", card_id: "C1", workspace_dir: "w",
      prompt: "p", step_ids: [], plan_mode: false, agents: ["Claude", "Codex"], lead_agent: "Claude" });
    return Response.json({ run: { id: "run-1" } });
  });
  const started = await api.startRun({ agent: "Claude", card_id: "C1", workspace_dir: "w", prompt: "p", step_ids: [],
    plan_mode: false, agents: ["Claude", "Codex"], lead_agent: "Claude" });
  assert.deepEqual(started, { run: { id: "run-1" } });
});

test("the client exposes the HTTP status and backend error code", async t => {
  t.mock.method(globalThis, "fetch", async () => Response.json(
    { error: "fixture error", error_code: "fixture_code" }, { status: 409 },
  ));
  await assert.rejects(api.overview(), error =>
    error instanceof ApiError && error.status === 409 && error.code === "fixture_code" && error.message === "fixture error");
});

test("overlapping CSRF failures share one refresh and each POST is retried once", async t => {
  const meta = { content: "expired", isConnected: true };
  globalThis.document = { querySelector: () => meta };
  globalThis.DOMParser = class {
    parseFromString(html) { return { querySelector: () => ({ content: html }) }; }
  };
  t.after(() => { delete globalThis.document; delete globalThis.DOMParser; });
  let refreshes = 0;
  const tokens = [];
  t.mock.method(globalThis, "fetch", async (path, options) => {
    if (path === "/") {
      assert.equal(options.redirect, "error");
      refreshes++;
      return new Response("renewed");
    }
    assert.equal(path, "/api/setup/complete");
    assert.equal(options.body, "{}");
    const token = options.headers["X-CSRF-Token"];
    tokens.push(token);
    return token === "expired"
      ? Response.json({ error: "Invalid CSRF token." }, { status: 403 })
      : Response.json({ ok: true });
  });
  assert.deepEqual(await Promise.all([api.completeSetup(), api.completeSetup()]), [{ ok: true }, { ok: true }]);
  assert.equal(refreshes, 1);
  assert.deepEqual(tokens, ["expired", "expired", "renewed", "renewed"]);
});
