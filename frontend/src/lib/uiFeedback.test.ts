import assert from "node:assert/strict";
import {readFileSync} from "node:fs";
import {test} from "node:test";
const source = (path: string) => readFileSync(new URL(path, import.meta.url), "utf8");

test("the redundant organisation banner is removed from Your coaching", () => {
  assert.doesNotMatch(source("../pages/PersonalPage.tsx"), /Looking for everyone else|OrgViewBanner/);
});

test("primary links stay visible and secondary links are indented and scrollable", () => {
  const layout = source("../components/Layout.tsx");
  assert.match(layout, /section.id === "organisation" \|\| section.items.length === 1/);
  assert.match(layout, /space-y-1 pb-1 pl-5 pt-1/);
  assert.match(layout, /navClass\(state, true\)/);
  assert.match(layout, /flex-1 space-y-1 overflow-y-auto/);
  assert.match(layout, /mobileNavOpen \? "visible" : "invisible"/);
  assert.match(layout, /aria-keyshortcuts="Control\+k Meta\+k"/);
  assert.match(layout, /searchReports\(sections, query\)/);
});

test("report app selectors share one display and icon adapter", () => {
  for (const path of ["../components/FilterBar.tsx", "../components/LocationToolbar.tsx"]) assert.match(source(path), /copilotAppOptions/);
});
