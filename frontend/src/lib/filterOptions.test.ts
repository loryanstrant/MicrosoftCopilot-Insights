import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import { namedOptions } from "./filterOptions.ts";
const source = (name: string) => readFileSync(new URL(name, import.meta.url), "utf8");

test("person and manager choices use names only, sort A-Z and preserve IDs and inputs", () => {
  const people = Object.freeze([
    Object.freeze({ id: "z", name: "zoe Strant", department: "Engineering", job_title: "Manager" }),
    Object.freeze({ id: "b", name: "Alex Strant", department: "Finance" }),
    Object.freeze({ id: "a", name: "Alex Strant", department: "Operations" }),
    Object.freeze({ id: "c", name: "blair Strant", department: "Operations" }),
  ]);
  assert.deepEqual(namedOptions(people), [
    { value: "a", label: "Alex Strant" }, { value: "b", label: "Alex Strant" },
    { value: "c", label: "blair Strant" }, { value: "z", label: "zoe Strant" },
  ]);
  assert.equal(people[0].id, "z");
  assert.deepEqual(namedOptions([]), []);
});

test("every Person and Manager slicer uses the shared named ordering", () => {
  const bar = source("../components/FilterBar.tsx");
  assert.match(bar, /namedOptions\(o\?\.users \?\? \[\]\)/);
  assert.match(bar, /namedOptions\(o\?\.managers \?\? \[\]\)/);
  assert.doesNotMatch(bar, /u\.department|u\.job_title/);
  assert.match(source("../components/LocationToolbar.tsx"), /namedOptions\(directory\?\.managers \?\? \[\]\)/);
});

test("test activity has no report checkbox and stays excluded by default", () => {
  for (const name of ["../components/FilterBar.tsx", "../pages/SettingsPage.tsx", "../pages/SetupGuidePage.tsx"])
    assert.doesNotMatch(source(name), /Include test activity/);
  assert.match(source("../filters/FiltersContext.tsx"), /includeExcluded: false/);
});

test("folded controls remain accessible and reset includes page-specific selections", () => {
  const component = source("../components/ReportFilters.tsx");
  assert.match(component, /aria-expanded=\{open\}/);
  assert.match(component, /aria-controls=\{panelId\}/);
  assert.match(component, /hidden=\{!open\}/);
  assert.match(component, /hiddenCount > 0/);
  const bar = source("../components/FilterBar.tsx");
  assert.match(bar, /f\.reset\(\); onResetExtra\?\.\(\)/);
  assert.match(bar, /extraFilters \? extraActiveCount : 0/);
  const panel = bar.slice(bar.indexOf("const extra ="), bar.indexOf("const hasExtra"));
  for (const label of ["Person", "Manager", "Country", "Copilot app", "Task type"]) {
    assert.ok(panel.includes(`label="${label}"`));
    assert.ok(bar.includes(`${label}: `));
  }
  assert.ok(!panel.includes('label="Department"'));
  assert.match(bar, /notes=\{<>[\s\S]*\{summary\}/);
});

test("long dropdown lists are searchable and labels are not cut off", () => {
  const component = source("../components/MultiSelect.tsx");
  assert.match(component, /options\.length > 8/);
  assert.match(component, /No matching choices/);
  assert.match(component, /min-w-0 break-words/);
  assert.match(component, /e\.key === "Escape"/);
  assert.match(component, /title=\{summary\}/);
});


test("the viewport shell clips without a hidden scroll container while reports and navigation scroll", () => {
  const shell = source("../components/Layout.tsx");
  assert.match(shell, /relative flex h-dvh min-h-0 flex-col overflow-clip/);
  assert.doesNotMatch(shell, /relative flex h-dvh min-h-0 flex-col overflow-hidden/);
  assert.match(shell, /min-h-0 min-w-0 flex-1 overflow-auto/);
  assert.match(shell, /main.scrollTop = 0/);
  assert.match(source("../components/DataTable.tsx"), /className="overflow-auto"/);
});


test("dropdowns align against the report boundary rather than clipping leftmost choices", () => {
  const menu = source("../components/MultiSelect.tsx");
  assert.match(menu, /closest\("main"\)/);
  assert.match(menu, /rect.left \+ 256 > edge - 16/);
  assert.match(menu, /alignRight \? "right-0" : "left-0"/);
});


test("compact native date controls use the matching dark colour scheme", () => {
  for (const name of ["FilterBar", "LocationToolbar"])
    assert.match(source(`../components/${name}.tsx`), /dark:\[color-scheme:dark\]/);
});
