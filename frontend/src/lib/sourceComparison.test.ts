import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import { reportEligibilityNote, sourceAppRows, sourceComparisonApps, sourceComparisonQuery, sourceCount, sourceReadLabel, sourceReason } from "./sourceComparison.ts";
import { navSections } from "./navSections.ts";

const rows = [
  { app: "Word", history: 6, audit: 5, both: 4, combined: 7, content_available: 6, history_only: 2, audit_only: 1 },
  { app: "Outlook", history: 0, audit: 3, both: 0, combined: 3, content_available: 0, history_only: 0, audit_only: 3 },
  { app: "Excel", history: 1, audit: 0, both: 0, combined: 1, content_available: 1, history_only: 1, audit_only: 0 },
  { app: "Unknown", history: null, audit: null, both: null, combined: null, content_available: null, history_only: null, audit_only: null },
];

test("unavailable counts never become a measured zero", () => {
  assert.equal(sourceCount(null), "Unavailable");
  assert.equal(sourceCount(undefined), "Unavailable");
  assert.equal(sourceCount(Number.NaN), "Unavailable");
  assert.equal(sourceCount(0), "0");
  assert.equal(sourceCount(1234), "1,234");
});

test("source states have a shape and words", () => {
  assert.equal(sourceReadLabel("complete"), "\u25cf Read in full");
  assert.equal(sourceReadLabel("partial"), "\u25d0 Partial");
  assert.equal(sourceReadLabel("stale"), "\u25d0 Stale");
  assert.equal(sourceReadLabel("unavailable"), "\u25cb Unavailable");
  assert.equal(sourceReadLabel("unverified"), "\u25cb Not verified");
});

test("supported repeated filters and dates survive, unsupported kinds are removed", () => {
  const query = sourceComparisonQuery("?date_from=2026-11-01&date_to=2026-11-30&user=one&user=two&department=Ops&manager=lead&country=AU&app=Word&app=Excel&include_excluded=true&kind=typed&kind=scheduled");
  const p = new URLSearchParams(query);
  assert.deepEqual(p.getAll("user"), ["one", "two"]);
  assert.deepEqual(p.getAll("app"), ["Word", "Excel"]);
  assert.equal(p.get("department"), "Ops");
  assert.equal(p.get("manager"), "lead");
  assert.equal(p.get("country"), "AU");
  assert.equal(p.get("date_from"), "2026-11-01");
  assert.equal(p.get("date_to"), "2026-11-30");
  assert.equal(p.get("include_excluded"), "true");
  assert.ok(!p.has("kind"));
  assert.equal(sourceComparisonQuery(""), "");
});

test("CSV table filters compose with report filters without exporting prompt searches", () => {
  const p = new URLSearchParams(sourceComparisonQuery("?app=Word", "  Office & mail  ", "audit_only"));
  assert.equal(p.get("app"), "Word");
  assert.equal(p.get("search"), "Office & mail");
  assert.equal(p.get("source_status"), "audit_only");
  assert.equal(sourceComparisonQuery("", " ", "all"), "");
});

test("comparison choices include audit-only apps and retain selected apps without duplicates", () => {
  assert.deepEqual(sourceComparisonApps(["Word", "Office", "App not recorded"], ["Word", "Outlook"]), ["Word", "Office", "App not recorded", "Outlook"]);
  assert.deepEqual(sourceComparisonApps([], ["Outlook"]), ["Outlook"]);
  assert.deepEqual(sourceComparisonApps([], []), []);
  const page = readFileSync(new URL("../pages/SourceComparisonPage.tsx", import.meta.url), "utf8");
  assert.match(page, /appOptions=\{sourceComparisonApps\(report\?\.app_options \?\? \[\], filters.apps\)\}/);
});

test("app search is trimmed and case insensitive, and source chips retain complete rows", () => {
  assert.deepEqual(sourceAppRows(rows, "  WORD ", "all"), [rows[0]]);
  assert.deepEqual(sourceAppRows(rows, "", "both"), [rows[0]]);
  assert.deepEqual(sourceAppRows(rows, "", "audit_only"), [rows[0], rows[1]]);
  assert.deepEqual(sourceAppRows(rows, "", "history_only"), [rows[0], rows[2]]);
  assert.deepEqual(sourceAppRows(rows, "Out", "audit_only"), [rows[1]]);
  assert.deepEqual(sourceAppRows(rows, "missing", "all"), []);
  assert.equal(sourceAppRows(rows, "", "all").length, 4);
});

test("Source comparison is organisation-only and immediately follows Where used", () => {
  const all = { hasPersonal: true, canViewExec: true, canViewOrg: true, isAdmin: true };
  const adoption = navSections(all).find((section) => section.id === "adoption")!;
  const index = adoption.items.findIndex((row) => row.to === "/where-used");
  assert.equal(adoption.items[index + 1].to, "/source-comparison");
  for (const audience of [{ ...all, canViewOrg: false }, { ...all, canViewOrg: false, canViewExec: false }]) {
    assert.ok(!navSections(audience).flatMap((section) => section.items).some((row) => row.to === "/source-comparison"));
  }
  const router = readFileSync(new URL("../App.tsx", import.meta.url), "utf8");
  assert.match(router, /path="\/source-comparison" element=\{org\(<SourceComparisonPage \/>\)\}/);
});

test("the report hides unsupported kinds and suppresses obsolete filter responses", () => {
  const page = readFileSync(new URL("../pages/SourceComparisonPage.tsx", import.meta.url), "utf8");
  const bar = readFileSync(new URL("../components/FilterBar.tsx", import.meta.url), "utf8");
  assert.match(page, /subject="observed-prompts"/);
  assert.match(bar, /metadata-only prompts have no task type/);
  assert.match(page, /new AbortController/);
  assert.match(page, /result\?\.key === key/);
  assert.match(page, /if \(!request\.signal\.aborted\)/);
  assert.match(page, /Loading source comparison/);
  assert.match(page, /Could not load source comparison/);
  assert.match(page, /No observed prompts in this selection/);
  assert.match(page, /No apps match your search/);
  assert.match(page, /Validation only/);
  assert.doesNotMatch(page, /dangerouslySetInnerHTML|raw_json|raw_payload|file_url/);
});

test("source explanations supplement approved mode-aware notes on both Usage dashboards", () => {
  const about = readFileSync(new URL("../pages/AboutPage.tsx", import.meta.url), "utf8");
  assert.match(about, /Usage sources and prompt text/);
  assert.match(about, /until validated two-source reporting is activated/);
  assert.match(about, /whether its figures are validation-only or active/);
  assert.doesNotMatch(about, /Two-source reporting is validation-only/);
  assert.match(about, /user\?\.can_view_org && <p><Link to="\/source-comparison"/);
  for (const name of ["UsagePage", "WhereUsedPage"]) {
    const page = readFileSync(new URL(`../pages/${name}.tsx`, import.meta.url), "utf8");
    assert.match(page, /<UsageSourceNote source=/);
    assert.ok(page.indexOf("<UsageSourceNote source=") > page.indexOf("</header>"));
    assert.ok(page.indexOf("<UsageSourceNote source=") < page.indexOf(name === "UsagePage" ? "<FilterBar" : "<LocationToolbar"));
  }
  const note = readFileSync(new URL("../components/UsageSourceNote.tsx", import.meta.url), "utf8");
  assert.match(note, /if \(!source\) return null/);
  assert.match(note, /source.mode === "active"/);
  assert.match(note, /\{source.note\}/);
  assert.match(note, /to="\/source-comparison"/);
});

test("diagnostic reason codes are rendered as words, and the backend count stays a candidate count", () => {
  assert.equal(sourceReason("population_scope_unproven"), "Product population not verified");
  assert.equal(sourceReason("missing_thread"), "Missing thread");
  const page = readFileSync(new URL("../pages/SourceComparisonPage.tsx", import.meta.url), "utf8");
  assert.match(page, /header: "Prompt candidates"/);
  assert.match(page, /sourceCount\(r.count\)/);
  assert.doesNotMatch(page, /sourceCount\(r.events\)/);
});

test("app search matches the names actually shown, as well as stored aliases", () => {
  const aliases = [
    { ...rows[0], app: "OfficeCopilotNotebook" },
    { ...rows[0], app: "codechat" },
    { ...rows[0], app: "M365App" },
  ];
  assert.deepEqual(sourceAppRows(aliases, "Workspaces", "all"), [aliases[0]]);
  assert.deepEqual(sourceAppRows(aliases, "Copilot Code", "all"), [aliases[1]]);
  assert.deepEqual(sourceAppRows(aliases, "Microsoft 365 Copilot app", "all"), [aliases[2]]);
  assert.deepEqual(sourceAppRows(aliases, "OfficeCopilotNotebook", "all"), [aliases[0]]);
});


test("report eligibility uncertainty stays separate from unresolved and observed counts", () => {
  assert.equal(reportEligibilityNote(undefined), "Audit-only prompts awaiting report confirmation: Unavailable.");
  assert.equal(reportEligibilityNote(null), reportEligibilityNote(undefined));
  assert.equal(reportEligibilityNote(Number.NaN), reportEligibilityNote(undefined));
  assert.equal(reportEligibilityNote(0), "Audit-only prompts awaiting report confirmation: 0.");
  assert.match(reportEligibilityNote(1234), /confirmation: 1,234/);
  assert.match(reportEligibilityNote(2), /included in Observed prompts, but excluded from Usage and Where it's used/);
  assert.match(reportEligibilityNote(2), /separate from unresolved activity/);
  const page = readFileSync(new URL("../pages/SourceComparisonPage.tsx", import.meta.url), "utf8");
  assert.match(page, /reportEligibilityNote\(report.report_eligibility_gap\)/);
});
