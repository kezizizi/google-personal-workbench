import assert from "node:assert/strict";
import { test } from "node:test";
import stylelint from "stylelint";
import config from "../../stylelint.config.mjs";

async function warnings(code, codeFilename) {
  const result = await stylelint.lint({ code, codeFilename, config });
  return result.results[0].warnings.filter((w) => w.rule === "selector-disallowed-list");
}

const PAGE = "src/styles/next-board.css";

test("page-level CSS may not redefine shared next-ui classes", async () => {
  for (const selector of [
    ".next-btn",
    ".foo .next-btn",
    ".ui-board-next .next-btn-sm",
    ".ui-dispatch-next .next-btn-icon:hover",
    ".a.next-switch-track",
    "dialog.next-modal-dialog::backdrop",
    ".next-menu-item",
    ".x > .next-disclosure-summary",
    ".next-toast.is-danger",
    ".next-time-input",
  ]) {
    const found = await warnings(`${selector} { color: red; }`, PAGE);
    assert.equal(found.length, 1, `${selector} should be rejected`);
  }
});

test("page-specific classes and next-ui.css itself are allowed", async () => {
  for (const selector of [".next-dispatch-run-btn", ".next-dialog-form", ".next-card-action-btn", ".next-timeline-row", ".ui-board-next"]) {
    assert.equal((await warnings(`${selector} { color: red; }`, PAGE)).length, 0, selector);
  }
  assert.equal((await warnings(".next-btn { color: red; }", "src/styles/next-ui.css")).length, 0);
});
