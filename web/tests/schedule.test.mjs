// The time picker: cron text to a plan and back, and what it refuses to guess. Invented data.
import { test } from "node:test";
import assert from "node:assert/strict";

import { buildCron, dayName, describe, parseCron } from "../lib/schedule.ts";

test("the defaults of every job read as a plan", () => {
  assert.deepEqual(parseCron("0 7 * * *"), { kind: "daily", time: "07:00" });
  assert.deepEqual(parseCron("30 7 * * *"), { kind: "daily", time: "07:30" });
  assert.deepEqual(parseCron("0 9 * * 1"), { kind: "weekly", time: "09:00", days: [1] });
  assert.deepEqual(parseCron("0 8 1 * *"), { kind: "monthly", time: "08:00", day: 1 });
});

test("weekdays: lists, ranges, Sunday as 0 or 7, all seven are every day", () => {
  assert.deepEqual(parseCron("15 6 * * 1-5"), { kind: "weekly", time: "06:15", days: [1, 2, 3, 4, 5] });
  assert.deepEqual(parseCron("0 6 * * 1,3,5"), { kind: "weekly", time: "06:00", days: [1, 3, 5] });
  assert.deepEqual(parseCron("0 6 * * 7"), { kind: "weekly", time: "06:00", days: [0] });
  assert.deepEqual(parseCron("0 6 * * 0-6"), { kind: "daily", time: "06:00" });
});

test("what the picker cannot say is custom, with the text kept", () => {
  for (const cron of ["*/15 * * * *", "0 7,19 * * *", "0 7 * 6 *", "0 7 29 * *", "0 7 1 * 1", "0 7 * * mon", "0 7 * *",
    "60 7 * * *", "0 24 * * *", "0 7 * * 8", "0 7 5-9 * *", "", "every day"]) {
    assert.deepEqual(parseCron(cron), { kind: "custom", cron }, cron);
  }
});

test("a plan builds the text it was read from, in the form we write", () => {
  for (const cron of ["0 7 * * *", "30 7 * * *", "0 9 * * 1", "0 8 1 * *", "15 6 * * 1,2,3,4,5", "0 6 * * 0,6", "5 23 28 * *"]) {
    assert.equal(buildCron(parseCron(cron)), cron);
  }
  assert.equal(buildCron({ kind: "weekly", time: "06:00", days: [6, 1, 1] }), "0 6 * * 1,6");
  assert.equal(buildCron({ kind: "weekly", time: "06:00", days: [0, 1, 2, 3, 4, 5, 6] }), "0 6 * * *");
  assert.equal(buildCron({ kind: "custom", cron: "  */5 * * * * " }), "*/5 * * * *");
});

test("an incomplete plan builds nothing", () => {
  assert.equal(buildCron({ kind: "daily", time: "" }), null);
  assert.equal(buildCron({ kind: "daily", time: "7:00" }), null);
  assert.equal(buildCron({ kind: "daily", time: "24:00" }), null);
  assert.equal(buildCron({ kind: "weekly", time: "07:00", days: [] }), null);
  assert.equal(buildCron({ kind: "monthly", time: "07:00", day: 31 }), null);
  assert.equal(buildCron({ kind: "custom", cron: "  " }), null);
});

test("in words, in both languages", () => {
  assert.equal(describe(parseCron("0 7 * * *"), "en"), "Every day at 07:00");
  assert.equal(describe(parseCron("0 7 * * *"), "it"), "Ogni giorno alle 07:00");
  assert.equal(describe(parseCron("0 9 * * 1,4"), "en"), "Every Monday and Thursday at 09:00");
  assert.equal(describe(parseCron("0 9 * * 1,4"), "it"), "Ogni lunedì e giovedì alle 09:00");
  assert.equal(describe(parseCron("0 8 1 * *"), "en"), "On day 1 of every month at 08:00");
  assert.equal(describe(parseCron("0 8 1 * *"), "it"), "Il giorno 1 di ogni mese alle 08:00");
  assert.match(describe(parseCron("*/5 * * * *"), "en"), /\*\/5 \* \* \* \*/);
  assert.equal(dayName(0, "en"), "Sunday");
  assert.equal(dayName(3, "it"), "mercoledì");
});
