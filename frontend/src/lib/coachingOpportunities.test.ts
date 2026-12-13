import assert from "node:assert/strict";
import { test } from "node:test";
import type { LeverSummary } from "../api/types";
import { examples, previousCount, previousDates, rankOpportunities } from "./coachingOpportunities.ts";

const levers: LeverSummary[] = [
  { lever: "goal", average: 0, weakest: 2, needed_pct: 100 },
  { lever: "context", average: 1, weakest: 3, needed_pct: 50 },
  { lever: "sources", average: 3, weakest: 0, needed_pct: 20 },
  { lever: "guardrails", average: null, weakest: 0, needed_pct: 0 },
];
const report = { levers, scored: 10, framework_versions: [1] };

test("rank weakest counts, including zero ratings, against all scored briefs without reordering the report", () => {
  const rows = rankOpportunities(report);
  assert.deepEqual(rows.map(row => [row.lever, row.percent]), [["context", 30], ["goal", 20]]);
  assert.equal(levers[0].lever, "goal");
  assert.deepEqual(rankOpportunities({ ...report, scored: 0 }), []);
  assert.deepEqual(rankOpportunities({ ...report, levers: levers.slice(2) }), []);
});

test("compare inclusive calendar windows only for complete date filters", () => {
  assert.deepEqual(previousDates("2026-11-02", "2026-11-29"), { dateFrom: "2026-10-05", dateTo: "2026-11-01" });
  assert.deepEqual(previousDates("2024-03-01", "2024-03-01"), { dateFrom: "2024-02-29", dateTo: "2024-02-29" });
  assert.equal(previousDates("", "2026-11-29"), null);
  assert.equal(previousDates("2026-11-29", "2026-11-02"), null);
});

test("distinguish measured zero from an inapplicable or incomparable prior rating", () => {
  assert.equal(previousCount(report, report, "sources"), 0);
  assert.equal(previousCount(report, report, "guardrails"), null);
  assert.equal(previousCount(report, null, "context"), null);
  for (const framework_versions of [[], [2], [1, 2]]) {
    assert.equal(previousCount(report, { ...report, framework_versions }, "goal"), null);
    assert.equal(previousCount({ ...report, framework_versions }, report, "goal"), null);
  }
});

test("each coaching example pairs a short request with a distinct alternative", () => {
  assert.equal(Object.keys(examples).length, 7);
  for (const example of Object.values(examples)) {
    assert.ok(example.before && example.after && example.scenario);
    assert.notEqual(example.before, example.after);
  }
});
