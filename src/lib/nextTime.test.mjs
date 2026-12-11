import assert from "node:assert/strict";
import { test } from "node:test";
import {
  TIME_STEP_MINUTES,
  addMinutesToTime,
  buildTimeOptions,
  formatMinutes,
  parseTimeInput,
  stepTime,
} from "./nextTime.ts";

test("parseTimeInput accepts common typed forms", () => {
  assert.equal(parseTimeInput("9:5"), "09:05");
  assert.equal(parseTimeInput("0930"), "09:30");
  assert.equal(parseTimeInput("930"), "09:30");
  assert.equal(parseTimeInput("14"), "14:00");
  assert.equal(parseTimeInput("14:30"), "14:30");
  assert.equal(parseTimeInput("14：30"), "14:30");
  assert.equal(parseTimeInput("  8.15 "), "08:15");
  assert.equal(parseTimeInput("23:59"), "23:59");
});

test("parseTimeInput rejects invalid values", () => {
  for (const bad of ["", "abc", "24:00", "25:00", "12:60", "24:30", "1:2:3", "-1:00"]) {
    assert.equal(parseTimeInput(bad), undefined, bad);
  }
});

test("a parsed time never reaches 24:00, so stepping and offsets never move earlier", () => {
  assert.equal(stepTime("23:59", 1), "23:59");
  assert.equal(addMinutesToTime("23:45", 30), "23:59");
  assert.equal(addMinutesToTime("23:59", 30), "23:59");
});

test("formatMinutes and step size", () => {
  assert.equal(TIME_STEP_MINUTES, 15);
  assert.equal(formatMinutes(0), "00:00");
  assert.equal(formatMinutes(90), "01:30");
});

test("buildTimeOptions lists 15 minute slots", () => {
  const options = buildTimeOptions();
  assert.equal(options.length, 96);
  assert.equal(options[0], "00:00");
  assert.equal(options[1], "00:15");
  assert.equal(options[95], "23:45");
});

test("stepTime moves to the next or previous 15 minute slot", () => {
  assert.equal(stepTime("09:05", 1), "09:15");
  assert.equal(stepTime("09:15", 1), "09:30");
  assert.equal(stepTime("09:15", -1), "09:00");
  assert.equal(stepTime("09:05", -1), "09:00");
  assert.equal(stepTime("23:45", 1), "23:45");
  assert.equal(stepTime("00:00", -1), "00:00");
  assert.equal(stepTime("", 1), "00:15");
});

test("addMinutesToTime offsets and clamps within the day", () => {
  assert.equal(addMinutesToTime("09:00", 30), "09:30");
  assert.equal(addMinutesToTime("09:15", 60), "10:15");
  assert.equal(addMinutesToTime("23:00", 120), "23:59");
  assert.equal(addMinutesToTime("", 60), undefined);
});
