import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { nextVisit, permittedReports, reportScope, resolveVisit } from "./reportScope.ts";

const empty = {
  dateFrom: "", dateTo: "", users: [], managers: [], countries: [], departments: [],
  apps: [], kinds: [], offices: [], chatTypes: [], includeExcluded: false,
};
const chosen = {
  ...empty, dateFrom: "2026-01-01", users: ["u1"], managers: ["m1"], departments: ["Operations"],
  countries: ["AU"], apps: ["Word"], kinds: ["typed"], offices: ["North"], chatTypes: ["Web"],
};

test("executive endpoints cannot inherit directory selections even for an organisation reader", () => {
  for (const path of ["/ADOPTION/", "/cost-summary", "/briefing"]) {
    const { applied, paused, activeCount } = reportScope(path, true, chosen, empty);
    assert.deepEqual(applied, { ...empty, dateFrom: chosen.dateFrom, kinds: chosen.kinds,
      apps: path === "/briefing" ? chosen.apps : [] });
    assert.ok(paused.includes("Person"));
    assert.equal(activeCount, path === "/briefing" ? 3 : 2);
  }
  assert.deepEqual(reportScope("/overview", false, chosen, empty).applied.users, []);
  assert.deepEqual(reportScope("/overview", true, chosen, empty).applied.users, ["u1"]);
});

test("reset clears only effective choices; unsupported choices can resume", () => {
  for (const path of ["/schedules", "/wastage"]) {
    const scope = reportScope(path, true, chosen, empty);
    assert.deepEqual(scope.paused, ["Task type", "Copilot app", "Office", "Chat type"]);
    assert.equal(scope.activeCount, 5);
    const reset = { ...chosen, ...scope.resetPatch };
    assert.equal(reportScope(path, true, reset, empty).activeCount, 0);
    assert.equal(reportScope("/usage", true, reset, empty).activeCount, 4);
  }
  for (const path of ["/people-coaching", "/users", "/opportunities", "/outcomes"])
    assert.equal(reportScope(path, true, chosen, empty).activeCount, 0);
});

test("specialist queries keep compatible dimensions only", () => {
  assert.deepEqual(reportScope("/source-comparison", true, chosen, empty).paused, ["Task type", "Chat type"]);
  assert.deepEqual(reportScope("/where-used", true, chosen, empty).paused, ["Person", "Country", "Task type"]);
  assert.deepEqual(reportScope("/coaching-pairs", true, chosen, empty).paused, ["Chat type"]);
});

test("drills fork the selection and Back/Forward restore separate local controls and people", () => {
  const source = nextVisit("/usage", chosen);
  source.local.set("measure", "prompts");
  const drill = nextVisit("/conversations", source.selection, source.path, { users: ["u2"] });
  const target = resolveVisit("/conversations", "PUSH", source, empty, undefined, drill);
  assert.deepEqual(target.selection.users, ["u2"]);
  assert.equal(target.selection.dateFrom, chosen.dateFrom);
  assert.equal(target.local.size, 0);
  const back = resolveVisit("/usage", "POP", target, empty, source);
  assert.equal(back.local.get("measure"), "prompts");
  assert.deepEqual(back.selection.users, ["u1"]);
  assert.equal(resolveVisit(target.path, "POP", back, empty, target), target);
  const first = nextVisit("/people-coaching", chosen, target.path, undefined, "u1");
  const second = nextVisit(first.path, chosen, first.path, undefined, "u2");
  assert.equal(resolveVisit(first.path, "POP", second, empty, first).person, "u1");
  assert.deepEqual(resolveVisit(first.path, "POP", second, empty).selection, empty);
});

test("drills allow only role-visible static report paths, never personal query strings or storage", () => {
  const exec = { canViewExec: true, canViewOrg: false, hasPersonal: true, isAdmin: false };
  const reports = permittedReports(exec);
  assert.ok(reports.has("/adoption"));
  assert.ok(!reports.has("/usage") && !reports.has("/people-coaching"));
  assert.equal(permittedReports({ ...exec, canViewExec: false }).size, 0);
  const org = permittedReports({ ...exec, canViewOrg: true });
  assert.ok(org.has("/people-coaching"));
  assert.ok(!org.has("/people-coaching?person=u1"));
  for (const path of ["./FiltersContext.tsx", "./ReportNavigation.tsx", "../pages/PeopleCoachingPage.tsx"]) {
    const source = readFileSync(new URL(path, import.meta.url), "utf8");
    assert.doesNotMatch(source, /localStorage|sessionStorage|pushState|replaceState|useSearchParams|\?person=/);
  }
});
