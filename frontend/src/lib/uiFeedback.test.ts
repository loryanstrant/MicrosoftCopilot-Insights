import assert from "node:assert/strict";
import {readFileSync} from "node:fs";
import {test} from "node:test";
const source = (path: string) => readFileSync(new URL(path, import.meta.url), "utf8");

test("the redundant organisation banner is removed from Your coaching", () => {
  assert.doesNotMatch(source("../pages/PersonalPage.tsx"), /Looking for everyone else|OrgViewBanner/);
});

test("boxed section headings remain stronger than indented page links", () => {
  const layout = source("../components/Layout.tsx");
  assert.match(layout, /border-slate-200 bg-slate-100 text-left text-sm font-semibold/);
  assert.match(layout, /space-y-1 pb-1 pl-5 pt-1/);
  assert.match(layout, /navClass\(state, true\)/);
  assert.match(layout, /min-h-0 flex-1 space-y-1 overflow-y-auto/);
});

test("report app selectors share one display and icon adapter", () => {
  for (const path of ["../components/FilterBar.tsx", "../components/LocationToolbar.tsx"]) assert.match(source(path), /copilotAppOptions/);
});
