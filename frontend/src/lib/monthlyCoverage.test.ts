import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import { emptyMonthLabel, monthCoverageLabel, monthCoverageNotes, partlyReadMonth } from "./monthlyCoverage.ts";
import type { MonthCoverage } from "./monthlyCoverage.ts";

const row = (
  state: MonthCoverage["state"],
  selection_partial = false,
  counts: Partial<MonthCoverage> = {},
): MonthCoverage => ({
  month: "2026-08", state, selection_partial,
  people: 2, covered: 0, partial: state === "partial" ? 1 : 0, unverified: 0, ...counts,
});

test("partial collection is a mark and words, not a texture and not colour", () => {
  assert.equal(monthCoverageLabel(row("partial")), "◐ Partial: 1 person");
  assert.equal(partlyReadMonth(row("partial")), true);
  assert.equal(monthCoverageLabel(row("complete")), "● Read in full");
  assert.equal(partlyReadMonth(row("complete")), false);
});

test("a shortened selection is not a collection failure", () => {
  assert.equal(monthCoverageLabel(row("complete", true)), "◐ Selected days");
  assert.equal(partlyReadMonth(row("complete", true)), true);
});

test("missing evidence is unverified, including with a date selection", () => {
  assert.equal(monthCoverageLabel(), "○ Unverified");
  assert.equal(partlyReadMonth(), false);
  assert.equal(monthCoverageLabel(row("unverified", true)), "○ Unverified");
});

test("one new licence holder does not make a whole month look half-collected", () => {
  // The case this label exists for. A tenant of a thousand hires one person on
  // the 15th; their history starts there, so the month is Partial — but it is
  // Partial for one person, and the month's figures are not in doubt for the
  // other 999. A bare "Partial" here would appear on nearly every recent month
  // of any tenant that hires anybody, and would stop being read.
  const newHire = row("partial", false, { people: 1000, covered: 999, partial: 1 });
  assert.equal(monthCoverageLabel(newHire), "◐ Partial: 1 person");

  // The same month when collection really did fail for everybody still reads
  // as what it is, so the two are never confused for one another.
  const wholeTenant = row("partial", false, { people: 1000, covered: 0, partial: 1000 });
  assert.equal(monthCoverageLabel(wholeTenant), "◐ Partial: 1,000 people");

  // Both are still flagged as partly read: some of the month was not read.
  assert.equal(partlyReadMonth(newHire), true);
  assert.equal(partlyReadMonth(wholeTenant), true);
});

test("the tooltip says the same counts in whole sentences", () => {
  const notes = monthCoverageNotes(row("partial", false, { people: 1000, covered: 999, partial: 1 }));
  assert.equal(notes.length, 1);
  assert.match(notes[0], /^◐ 1 of 1,000 people in this population/);
  assert.match(notes[0], /licence part-way through the month/);

  // A month can be short of reads for some people and have no evidence at all
  // for others; both are said, rather than the worse one hiding behind the
  // state the server picked.
  const both = monthCoverageNotes(
    row("partial", false, { people: 1000, covered: 400, partial: 100, unverified: 500 }),
  );
  assert.equal(both.length, 2);
  assert.match(both[1], /^○ Coverage not verified for 500 people/);

  assert.deepEqual(monthCoverageNotes(row("complete", false, { people: 1000, covered: 1000 })), []);
  assert.deepEqual(monthCoverageNotes(), []);
});


test("empty months never claim zero activity without complete collection", () => {
  assert.equal(emptyMonthLabel(0, row("complete")), "0 conversations");
  assert.equal(emptyMonthLabel(0, row("complete", true)), "0 conversations");
  assert.equal(emptyMonthLabel(0, row("unverified")), "Activity unknown");
  assert.equal(emptyMonthLabel(0, row("partial")), "Activity unknown");
  assert.equal(emptyMonthLabel(0), "Activity unknown");
  assert.equal(emptyMonthLabel(12, row("unverified")), "");
  assert.equal(monthCoverageLabel(row("complete", true)), "◐ Selected days");
});

// The chart itself: he asked for solid fills after seeing the built page, and
// the partly-read overlay was the last hatching left on it. A unit test cannot
// look at a picture, so it holds the source to the promise instead.
const USAGE = readFileSync(new URL("../pages/UsagePage.tsx", import.meta.url), "utf8");

test("nothing is hatched across a bar on the Usage chart", () => {
  assert.doesNotMatch(USAGE, /<pattern/);
  assert.doesNotMatch(USAGE, /url\(#/);
  assert.doesNotMatch(USAGE, /repeating-linear-gradient/);
  assert.doesNotMatch(USAGE, /shape=\{/);
});

test("the months that were only partly read are named in words instead", () => {
  assert.match(USAGE, /partlyReadMonth\(coverage\.get\(month\)\)/);
  assert.match(USAGE, /Only partly read/);
  assert.match(USAGE, /● Read in full, ◐ Partial or Selected days,/);
});
