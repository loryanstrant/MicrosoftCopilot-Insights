// The working-day dropdowns say times people recognise.
//
// Run with `npm test` from `frontend/`. The formatter this covers replaced one
// that did integer arithmetic, so it rendered the new half hours as "8.5am" —
// a string that is wrong in a way nothing else would have caught, because the
// value it came from was perfectly valid.
import assert from "node:assert/strict";
import { test } from "node:test";

import { END_HOURS, HALF_HOURS, START_HOURS, fmtHour } from "./workingHours.ts";

test("every half hour of the day is offered, once", () => {
  assert.equal(HALF_HOURS.length, 49);
  assert.equal(HALF_HOURS[0], 0);
  assert.equal(HALF_HOURS[1], 0.5);
  assert.equal(HALF_HOURS[HALF_HOURS.length - 1], 24);
  assert.equal(new Set(HALF_HOURS).size, HALF_HOURS.length);
});

test("a day cannot start at the last step or end at the first", () => {
  assert.equal(START_HOURS[START_HOURS.length - 1], 23.5);
  assert.equal(END_HOURS[0], 0.5);
  assert.equal(END_HOURS[END_HOURS.length - 1], 24);
});

test("half hours read as times, not as decimals", () => {
  assert.equal(fmtHour(8.5), "8:30am");
  assert.equal(fmtHour(17.5), "5:30pm");
  assert.equal(fmtHour(12.5), "12:30pm");
  assert.equal(fmtHour(0.5), "12:30am");
  assert.equal(fmtHour(23.5), "11:30pm");
});

test("whole hours keep their meaning either side of noon and midnight", () => {
  assert.equal(fmtHour(0), "12:00am");
  assert.equal(fmtHour(8), "8:00am");
  assert.equal(fmtHour(11), "11:00am");
  assert.equal(fmtHour(12), "12:00pm");
  assert.equal(fmtHour(13), "1:00pm");
  assert.equal(fmtHour(18), "6:00pm");
  // The end of the day, which is the same clock reading as its start.
  assert.equal(fmtHour(24), "12:00am");
});

test("no option anywhere in the day formats as a decimal", () => {
  for (const h of HALF_HOURS) {
    const label = fmtHour(h);
    assert.match(label, /^(1[0-2]|[1-9]):[0-5][0-9](am|pm)$/, `${h} rendered as ${label}`);
  }
});
