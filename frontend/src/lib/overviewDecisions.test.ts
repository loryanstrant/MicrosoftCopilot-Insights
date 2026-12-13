import assert from "node:assert/strict";
import { test } from "node:test";
import { difference, monthlyPoints, periodPoint, previousPeriod } from "./overviewDecisions.ts";

test("preceding inclusive UTC window crosses leap days without sharing a day", () => {
  assert.deepEqual(previousPeriod("2024-03-01", "2024-03-02"), {
    dateFrom: "2024-02-28", dateTo: "2024-02-29",
  });
  assert.equal(previousPeriod("", "2024-03-02"), null);
  assert.equal(previousPeriod("2024-03-02", "2024-03-01"), null);
});

test("unverified empty months stay gaps while complete zeros and partial activity survive", () => {
  const report = {
    monthly: [
      { month: "2026-01", people: 0, conversations: 0 },
      { month: "2026-02", people: 0, conversations: 0 },
      { month: "2026-03", people: 4, conversations: 6 },
    ],
    monthly_coverage: [{ month: "2026-02", state: "complete", selection_partial: false }],
    summary: { people: 4, conversations: 6, adoption_pct: null },
  };
  assert.deepEqual(monthlyPoints(report).map(row => row.people), [null, 0, 4]);
  assert.equal(periodPoint(report, "2026-01-01", "2026-03-31").adoption, null);
  assert.equal(periodPoint(null, "2026-01-01", "2026-03-31").people, null);
});

test("percentage point changes retain scale, sign and missing baselines", () => {
  assert.equal(difference(0.8, 0.5, true), "+0.3 pp");
  assert.equal(difference(48, 50, true), "-2 pp");
  assert.equal(difference(0, null), "—");
  assert.equal(difference(3, 0), "+3");
});
