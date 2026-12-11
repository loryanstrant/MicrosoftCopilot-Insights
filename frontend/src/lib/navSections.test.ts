// The left-hand menu: what is in it, and how it folds.
//
// There is no DOM in this suite (`node --test`, no bundler), so the data half
// is tested directly and the rendering half with source-contract assertions, in
// the style of settingsSource.test.ts.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import {
  NAV_OPEN_KEY,
  landingPath,
  navSections,
  readOpenSections,
  sectionForPath,
  type NavSection,
} from "./navSections.ts";

const EVERYTHING = {
  hasPersonal: true,
  canViewExec: true,
  canViewOrg: true,
  isAdmin: true,
};

function pages(sections: NavSection[]): string[] {
  return sections.flatMap((s) => s.items.map((i) => i.to));
}

test("an admin with every role gets nine sections, not thirty-six rows", () => {
  const sections = navSections(EVERYTHING);
  assert.deepEqual(
    sections.map((s) => s.label),
    [
      "You",
      "At a glance",
      "Adoption",
      "Quality",
      "What it’s used for",
      "Cowork",
      "Cost & value",
      "Administration",
      "Help",
    ],
  );
  // One Usage entry, with Coaching pairs still separate.
  assert.equal(pages(sections).length, 30);
});

test("Frustrated prompts is a Quality page, next to Prompt quality", () => {
  const sections = navSections(EVERYTHING);
  const quality = sections.find((s) => s.id === "quality");
  assert.ok(quality, "no Quality section");
  assert.deepEqual(
    quality.items.map((i) => i.to),
    ["/prompt-quality", "/frustrated-prompts", "/people-coaching", "/conversations"],
  );
  // Organisation access only: an executive must not be offered a page that
  // names people (docs/specs/frustrated-prompts.md).
  const execOnly = navSections({
    hasPersonal: false,
    canViewExec: true,
    canViewOrg: false,
    isAdmin: false,
  });
  assert.ok(!pages(execOnly).includes("/frustrated-prompts"));
});

test("the router gates Frustrated prompts on organisation access", () => {
  const app = readFileSync(new URL("../App.tsx", import.meta.url), "utf8");
  assert.match(
    app,
    /path="\/frustrated-prompts" element=\{org\(<FrustratedPromptsPage \/>\)\}/,
  );
});

test("every section has at least one page to show", () => {
  // A heading you can open onto nothing would be worse than no heading.
  for (const section of navSections(EVERYTHING)) {
    assert.ok(section.items.length > 0, `${section.label} is empty`);
  }
});

test("the two one-page sections are the ones the sidebar shows without a heading", () => {
  // The sidebar drops the heading when a section holds a single page, so which
  // sections those are is part of the contract rather than an accident.
  const single = navSections(EVERYTHING).filter((s) => s.items.length === 1);
  assert.deepEqual(
    single.map((s) => s.items[0].label),
    ["Your coaching", "About"],
  );
});

test("the two questions the Laggards page used to answer are two pages", () => {
  const sections = navSections(EVERYTHING);
  const adoption = sections.find((s) => s.id === "adoption");
  assert.ok(adoption, "no Adoption section");
  const labels = adoption.items.map((i) => i.label);
  assert.ok(labels.includes("Laggards"), "Laggards is gone");
  assert.ok(labels.includes("Coaching pairs"), "Coaching pairs has no page");
  assert.ok(!labels.includes("Laggards & pairs"), "the combined page is back");
  assert.ok(labels.includes("Usage"), "Usage is gone");
  assert.ok(!labels.includes("By app"), "duplicate Usage entry");
});

test("no page appears in two sections, and no id is used twice", () => {
  const sections = navSections(EVERYTHING);
  const addresses = pages(sections);
  assert.equal(new Set(addresses).size, addresses.length);
  const ids = sections.map((s) => s.id);
  assert.equal(new Set(ids).size, ids.length);
});

test("someone with only a personal view sees only their own two sections", () => {
  const sections = navSections({
    hasPersonal: true,
    canViewExec: false,
    canViewOrg: false,
    isAdmin: false,
  });
  assert.deepEqual(
    sections.map((s) => s.label),
    ["You", "Help"],
  );
  assert.deepEqual(pages(sections), ["/me", "/about"]);
});

test("an executive gets At a glance but not the pages that name people", () => {
  const sections = navSections({
    hasPersonal: false,
    canViewExec: true,
    canViewOrg: false,
    isAdmin: false,
  });
  assert.deepEqual(
    sections.map((s) => s.label),
    ["At a glance", "Help"],
  );
  assert.ok(!pages(sections).includes("/people-coaching"));
  assert.ok(!pages(sections).includes("/settings"));
});

test("Administration is only for an admin", () => {
  const notAdmin = navSections({ ...EVERYTHING, isAdmin: false });
  assert.ok(!notAdmin.some((s) => s.id === "administration"));
  assert.ok(!pages(notAdmin).includes("/settings"));
});

test("the section holding the page on screen can be found", () => {
  const sections = navSections(EVERYTHING);
  assert.equal(sectionForPath(sections, "/usage"), "adoption");
  assert.equal(sectionForPath(sections, "/settings"), "administration");
  assert.equal(sectionForPath(sections, "/me"), "you");
  // A page reached from inside another page still counts as being in its
  // section, so the menu opens where you are.
  assert.equal(sectionForPath(sections, "/conversations/4821"), "quality");
  // And an address that is in no section leaves the menu as the reader left it.
  assert.equal(sectionForPath(sections, "/login"), null);
  // Not a prefix match on the bare string: /used-by-nobody is not /use-cases.
  assert.equal(sectionForPath(sections, "/use-cases-old"), null);
});

test("the page behind “/” is known, so the first load opens a section", () => {
  // "/" renders the landing page in place rather than redirecting, so the
  // address says nothing. Every reader gets this load, and a menu that opened
  // nothing on it would be the fold doing its worst work on its first showing.
  const landings: [Parameters<typeof landingPath>[0], string, string][] = [
    [EVERYTHING, "/me", "you"],
    [{ ...EVERYTHING, hasPersonal: false }, "/overview", "at-a-glance"],
    [
      { hasPersonal: false, canViewExec: true, canViewOrg: false, isAdmin: false },
      "/briefing",
      "at-a-glance",
    ],
    [
      { hasPersonal: false, canViewExec: false, canViewOrg: false, isAdmin: true },
      "/admin-overview",
      "administration",
    ],
  ];
  for (const [audience, path, section] of landings) {
    assert.equal(landingPath(audience), path);
    assert.equal(sectionForPath(navSections(audience), landingPath(audience)), section);
  }
});

test("the landing rule still matches the one the router uses", () => {
  // Two copies of a rule that must agree: this is the tripwire for the day the
  // router's order changes and this file is not changed with it.
  const app = readFileSync(new URL("../App.tsx", import.meta.url), "utf8");
  const landing = app.slice(app.indexOf("const landing ="), app.indexOf("const personal ="));
  assert.ok(landing.length > 0, "could not find the router's landing rule");
  const order = [
    "has_personal_view",
    "can_view_org",
    "can_view_exec",
    "/admin-overview",
  ].map((needle) => landing.indexOf(needle));
  assert.ok(
    order.every((at, i) => at > 0 && (i === 0 || at > order[i - 1])),
    "App.tsx decides the landing page in a different order to landingPath()",
  );
});

test("a section hidden from this reader never captures the address", () => {
  const sections = navSections({
    hasPersonal: true,
    canViewExec: false,
    canViewOrg: false,
    isAdmin: false,
  });
  assert.equal(sectionForPath(sections, "/settings"), null);
});

test("what is remembered survives anything that could be in storage", () => {
  assert.deepEqual(readOpenSections(null), {});
  assert.deepEqual(readOpenSections(""), {});
  assert.deepEqual(readOpenSections("{not json"), {});
  assert.deepEqual(readOpenSections("[1,2]"), {});
  assert.deepEqual(readOpenSections("7"), {});
  assert.deepEqual(readOpenSections('"adoption"'), {});
  assert.deepEqual(readOpenSections("null"), {});
  // Only booleans are kept; a stray value from an older shape is dropped
  // rather than treated as "open".
  assert.deepEqual(readOpenSections('{"adoption":true,"quality":false,"cowork":"yes"}'), {
    adoption: true,
    quality: false,
  });
});

test("the remembered menu sits beside the remembered theme", () => {
  assert.equal(NAV_OPEN_KEY, "cwi_nav_open");
});

// --- how the sidebar renders it -------------------------------------------

const LAYOUT = readFileSync(new URL("../components/Layout.tsx", import.meta.url), "utf8");

test("the sidebar renders the menu from this file, not from its own copy", () => {
  assert.match(LAYOUT, /from "\.\.\/lib\/navSections"/);
  assert.match(LAYOUT, /sections\.map\(\(section\)/);
  // The old wall of hand-written headings must not come back.
  assert.doesNotMatch(LAYOUT, /NavSectionLabel/);
});

test("a heading folds, and does not count what is inside it", () => {
  assert.match(LAYOUT, /aria-expanded=\{open\}/);
  assert.match(LAYOUT, /aria-controls=\{controls\}/);
  // The counts were asked for and then taken away again: a heading that said
  // "5" told the reader nothing he could use.
  assert.doesNotMatch(LAYOUT, /count=\{section\.items\.length\}/);
  assert.doesNotMatch(LAYOUT, /<span>\{count\}<\/span>/);
});

test("a section holding one page is shown as the page, with no heading", () => {
  assert.match(LAYOUT, /section\.items\.length === 1/);
});

test("open and shut are shown as a shape and words, never as colour", () => {
  // The reader is colour-blind: a heading that differed only in colour would
  // say nothing at all.
  assert.match(LAYOUT, /open \? "▾" : "▸"/);
  // A shut section holding the page you are on still says so.
  assert.match(LAYOUT, /the page you are on is in here/);
});

test("the section you are in is opened for you", () => {
  assert.match(LAYOUT, /sectionForPath\(/);
  assert.match(LAYOUT, /\[activeSection\]/);
  // Including on "/" , which shows a page without saying which one.
  assert.match(LAYOUT, /pathname === "\/" \? landingPath\(audience\) : pathname/);
});

test("a section you folded away while standing in it survives a reload", () => {
  // Without the arrival check the force-open could not tell a reload from a
  // navigation, and reopened — and re-saved — the section on every load.
  assert.match(LAYOUT, /arrivedFrom/);
  assert.match(LAYOUT, /if \(!movedHere && prev\[activeSection\] === false\) return prev;/);
});

test("storage that refuses to be read does not take the menu down", () => {
  assert.match(LAYOUT, /function loadOpen\(\)/);
  assert.match(LAYOUT, /useState<Record<string, boolean>>\(loadOpen\)/);
});

test("folding a section open does not navigate or shut the drawer", () => {
  assert.match(LAYOUT, /e\.stopPropagation\(\)/);
  assert.match(LAYOUT, /type="button"/);
});
