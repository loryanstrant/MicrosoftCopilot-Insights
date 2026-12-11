import assert from "node:assert/strict";
import { test } from "node:test";
import { rankedBarData } from "./rankedBarData.ts";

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
