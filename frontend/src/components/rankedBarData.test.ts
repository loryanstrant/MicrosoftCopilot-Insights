import assert from "node:assert/strict";
import { test } from "node:test";
import { comparisonRows, countShare, rankedBarData } from "./rankedBarData.ts";

test("comparisons retain missing scores, zero and ties without changing source order", () => {
  const input = [null, 0, 1.5, 1.5, 3].map((value, i) => ({ id: String(i), name: "Lever", value }));
  const result = comparisonRows(input, 3);
  assert.deepEqual(result.map((r) => r.id), ["4", "2", "3", "1", "0"]);
  assert.deepEqual(result.map((r) => r.width), [100, 50, 50, 0, null]);
  assert.deepEqual(input.map((r) => r.value), [null, 0, 1.5, 1.5, 3]);
  assert.deepEqual(comparisonRows(input, 3, false).map((r) => r.id), input.map((r) => r.id));
});

test("comparison shares use the full denominator and preserve folded membership", () => {
  const rows = comparisonRows([{ id: "a", name: "Other", value: 5, members: ["One", "Two"] }], 20);
  assert.equal(rows[0].width, 25);
  assert.deepEqual(rows[0].members, ["One", "Two"]);
  assert.equal(countShare(5, 20), "5 (25%)");
  assert.equal(countShare(1, 10000), "1 (<0.1%)");
  assert.equal(countShare(0, 0), "0");
});

test("ranked bars use the requested measured count and keep same-name teams separate", () => {
  const groups = [
    { id: "2", name: "A Manager", conversations: 9, prompts: 44 },
    { id: "1", name: "A Manager", conversations: 12, prompts: 22 },
    { id: "3", name: "Other", conversations: 4, prompts: 0 },
  ];
  assert.deepEqual(rankedBarData(groups, (r) => r.name, (r) => r.prompts, 10, (r) => r.id), [
    { id: "2", name: "A Manager", value: 44 },
    { id: "1", name: "A Manager", value: 22 },
  ]);
});

test("unused-licence bars are capped and all-zero selections are left empty", () => {
  const groups = [{ office: "A", unused: 4 }, { office: "B", unused: 1 }, { office: "C", unused: 0 }];
  const chart = (rows: typeof groups) => rankedBarData(rows, (r) => r.office, (r) => r.unused, 1);
  assert.deepEqual(chart(groups), [{ id: "A", name: "A", value: 4 }]);
  assert.deepEqual(chart(groups.slice(2)), []);
  assert.deepEqual(chart([]), []);
});
