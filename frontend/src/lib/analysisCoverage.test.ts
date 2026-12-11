import assert from "node:assert/strict";
import { test } from "node:test";
import { coveragePercent, lastRunBacklog } from "./analysisCoverage.ts";

test("non-zero analysis coverage never reads as zero", () => {
  assert.equal(coveragePercent(300, 635352), "Under 1%");
  assert.equal(coveragePercent(1, 10000000), "Under 1%");
  assert.equal(coveragePercent(0, 10), "0%");
  assert.equal(coveragePercent(1, 99), "1%");
  assert.equal(coveragePercent(7, 3), "70%");
  assert.equal(coveragePercent(10, 0), "100%");
  assert.equal(coveragePercent(0, 0), "—");
});

test("recorded backlog names its time and organisation-wide population", () => {
  const text = lastRunBacklog(635372, 0)!;
  assert.match(text, /At the end of the last analysis run/);
  assert.match(text, /635,372 conversations were/);
  assert.match(text, /across the organisation/);
  assert.match(text, /not the current waiting count for this selection/);
  assert.doesNotMatch(text, /still owed|will be scored/);
  assert.equal(lastRunBacklog(0, 0), null);
  assert.match(lastRunBacklog(1, 0)!, /1 conversation was/);
});

test("quota is historical too and is part of the total, not a second backlog", () => {
  const text = lastRunBacklog(30, 5)!;
  assert.match(text, /30 conversations/);
  assert.match(text, /Some were deferred/);
  assert.doesNotMatch(text, /5 conversations/);
  assert.match(lastRunBacklog(0, 5)!, /5 conversations/);
});
