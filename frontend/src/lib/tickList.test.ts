import assert from "node:assert/strict";
import { readdirSync, readFileSync } from "node:fs";
import { test } from "node:test";
import { bulkChange, bulkLabel, isTicked, toggleChange } from "./tickList.ts";

const all = ["a", "b", "c"];
const everything = { selected: [], cleared: false };
const source = (name: string) => readFileSync(new URL(name, import.meta.url), "utf8");

test("the button says Unselect all only when everything is ticked", () => {
  assert.equal(bulkLabel(everything, all), "Unselect all");
  assert.equal(bulkLabel({ selected: ["a"], cleared: false }, all), "Select all");
  assert.equal(bulkLabel({ selected: [], cleared: true }, all), "Select all");
  assert.equal(bulkLabel({ selected: ["a"], cleared: true }, all), "Select all");
});

test("a link that selects every choice by name counts as everything ticked", () => {
  const linked = { selected: ["a"], cleared: false };
  assert.equal(bulkLabel(linked, ["a"]), "Unselect all");
  assert.deepEqual(bulkChange(linked, ["a"]), { cleared: true });
  assert.equal(bulkLabel(linked, all), "Select all");
});

test("Unselect all clears every tick without changing the report", () => {
  const change = bulkChange(everything, all);
  assert.deepEqual(change, { cleared: true });
  assert.ok(all.every((v) => isTicked(everything, v)));
  assert.ok(all.every((v) => !isTicked({ selected: [], cleared: change.cleared }, v)));
});

test("the first tick after clearing filters to that one choice", () => {
  assert.deepEqual(toggleChange({ selected: [], cleared: true }, "b", all), { cleared: false, selected: ["b"] });
  // The old filter is replaced, not added to.
  assert.deepEqual(toggleChange({ selected: ["a"], cleared: true }, "b", all), { cleared: false, selected: ["b"] });
  // With one choice in the list, ticking it is everything.
  assert.deepEqual(toggleChange({ selected: [], cleared: true }, "a", ["a"]), { cleared: false, selected: [] });
});

test("unticking the last choice clears the list instead of ticking everything", () => {
  assert.deepEqual(toggleChange({ selected: ["a"], cleared: false }, "a", all), { cleared: true });
  assert.deepEqual(toggleChange(everything, "a", ["a"]), { cleared: true });
});

test("Select all brings everything back from a partial or cleared list", () => {
  for (const state of [{ selected: ["a"], cleared: false }, { selected: ["a"], cleared: true }, { selected: [], cleared: true }])
    assert.deepEqual(bulkChange(state, all), { cleared: false, selected: [] });
});

test("ordinary ticking keeps its rules", () => {
  assert.deepEqual(toggleChange(everything, "a", all), { cleared: false, selected: ["b", "c"] });
  assert.deepEqual(toggleChange({ selected: ["a"], cleared: false }, "b", all), { cleared: false, selected: ["a", "b"] });
  assert.deepEqual(toggleChange({ selected: ["a", "b"], cleared: false }, "c", all), { cleared: false, selected: [] });
  // A saved choice that has left the list does not count towards "everything".
  assert.deepEqual(toggleChange({ selected: ["gone", "a"], cleared: false }, "b", all),
    { cleared: false, selected: ["gone", "a", "b"] });
});

test("the shared list uses these rules and forgets a cleared list when it closes", () => {
  const component = source("../components/MultiSelect.tsx");
  assert.match(component, /apply\(bulkChange\(ticks, allValues\)\)/);
  assert.match(component, /apply\(toggleChange\(ticks, o\.value, allValues\)\)/);
  assert.match(component, /\{bulkLabel\(ticks, allValues\)\}/);
  assert.match(component, /if \(!open\) setCleared\(false\)/);
  assert.match(component, /if \(change\.selected\) onChange\(change\.selected\)/);
  assert.match(component, /role="status"/);
  // Focus moving to an element around the list must not count as leaving.
  assert.match(component, /!to\.contains\(e\.currentTarget\)/);
  assert.match(component, /options\.length > 0 && <button/);
});

test("no other component builds its own Select all list", () => {
  for (const folder of ["../components/", "../pages/"])
    for (const name of readdirSync(new URL(folder, import.meta.url)))
      if (name.endsWith(".tsx")) assert.doesNotMatch(source(folder + name), />\s*(Select|Unselect) all\s*</, name);
});
