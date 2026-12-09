import assert from "node:assert/strict";
import { test } from "node:test";
import { dragRange, dragSpan, isRepeating, localStamp, monthWeeks, shiftMonth, snapMinute } from "./calendarWeek.ts";

test("month arithmetic clamps and the grid covers whole weeks", () => {
  assert.equal(shiftMonth("2031-01-31", 1), "2031-02-28");
  assert.equal(shiftMonth("2031-01-15", -1), "2030-12-15");
  const weeks = monthWeeks("2031-05-08");
  assert.equal(weeks[0][0], "2031-04-28");
  assert.equal(weeks.at(-1)?.[6], "2031-06-01");
  assert.ok(weeks.every(week => week.length === 7));
});

test("drag geometry snaps to 15 minutes and stays inside the day", () => {
  assert.equal(snapMinute(7), 0);
  assert.equal(snapMinute(8), 15);
  assert.deepEqual(dragRange("create", { start: 0, end: 0 }, 601, 725), { start: 600, end: 720 });
  assert.deepEqual(dragRange("create", { start: 0, end: 0 }, 725, 601), { start: 600, end: 720 });
  assert.deepEqual(dragRange("move", { start: 600, end: 660 }, 610, 680), { start: 675, end: 735 });
  assert.deepEqual(dragRange("move", { start: 1380, end: 1440 }, 1400, 1430), { start: 1380, end: 1440 });
  assert.deepEqual(dragRange("resize", { start: 600, end: 660 }, 0, 601), { start: 600, end: 615 });
  assert.deepEqual(dragRange("resize", { start: 600, end: 660 }, 0, 9999), { start: 600, end: 1440 });
  assert.equal(localStamp("2031-05-08", 1440), "2031-05-09T00:00");
  assert.equal(localStamp("2031-05-08", 585), "2031-05-08T09:45");
});

test("only single-day timed non-repeating events are draggable", () => {
  const base = { id: "a", revision: 1, kind: "event", title: "t", category: "", start_at: "2031-05-08T10:00", end_at: "2031-05-08T11:00",
    due_at: "", all_day: false, location: "", notes: "", status: "open" };
  assert.deepEqual(dragSpan(base), { day: "2031-05-08", start: 600, end: 660, hasEnd: true });
  assert.equal(dragSpan({ ...base, end_at: "2031-05-09T01:00" }), undefined);
  assert.equal(dragSpan({ ...base, all_day: true }), undefined);
  assert.equal(dragSpan({ ...base, kind: "todo" }), undefined);
  assert.equal(isRepeating(base), false);
  assert.equal(isRepeating({ ...base, recurrence: { frequency: "daily" } }), true);
});
