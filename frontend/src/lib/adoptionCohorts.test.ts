import { test } from "node:test";
import assert from "node:assert/strict";
import { bands, comparisonNote, ranked } from "./adoptionCohorts.ts";

test("missing evidence is explained, not displayed as zero change", () => {
  assert.match(comparisonNote("no_previous_snapshot"), /previous period/);
  assert.match(comparisonNote("insufficient_coverage"), /56 days/);
  assert.match(comparisonNote(), /unavailable/);
});

test("bands partition assignments and departments rank by regular / active, not assigned", () => {
  const a = { department: "A", assigned: 90, active: 10, regular: 9 };
  const b = { department: "B", assigned: 50, active: 40, regular: 16 };
  const c = { department: "C", assigned: 20, active: 0, regular: 0 };
  assert.deepEqual(ranked([a, c, b]), [b, a, c]);
  assert.deepEqual(bands(b).map(band => band.count), [16, 24, 10]);
  assert.deepEqual(bands(c).map(band => band.count), [0, 0, 20]);
});
