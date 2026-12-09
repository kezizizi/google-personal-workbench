import assert from "node:assert/strict";
import { test } from "node:test";
import { parseRoute, routeHash } from "./routes.ts";

test("parses the five fixed regions and the card detail page", () => {
  assert.deepEqual(parseRoute(""), { region: "board" });
  assert.deepEqual(parseRoute("#/"), { region: "board" });
  assert.deepEqual(parseRoute("#/calendar"), { region: "calendar" });
  assert.deepEqual(parseRoute("#/inbox"), { region: "inbox" });
  assert.deepEqual(parseRoute("#/settings/time"), { region: "settings", tab: "time" });
  assert.deepEqual(parseRoute("#/card/A%2FB?dispatch"), { region: "board", cardId: "A/B", dispatch: true });
  assert.deepEqual(parseRoute("#/dispatch/C1/S1"), { region: "dispatch", cardId: "C1", sessionId: "S1" });
});

test("keeps the legacy workspace address as a dispatch alias", () => {
  assert.deepEqual(parseRoute("#/workspace/C1"), { region: "dispatch", cardId: "C1", sessionId: "" });
  assert.deepEqual(parseRoute("#/unknown"), { region: "board" });
  assert.deepEqual(parseRoute("#/card/%E0%A4%A"), { region: "board", cardId: "", dispatch: false });
});

test("formats routes back to hashes", () => {
  assert.equal(routeHash({ region: "board", cardId: "A/B", dispatch: true }), "#/card/A%2FB?dispatch");
  assert.equal(routeHash({ region: "dispatch", cardId: "C1", sessionId: "S1" }), "#/dispatch/C1/S1");
  assert.equal(routeHash({ region: "dispatch" }), "#/dispatch");
  assert.equal(routeHash({ region: "settings", tab: "google" }), "#/settings/google");
  assert.equal(routeHash({ region: "inbox" }), "#/inbox");
});
