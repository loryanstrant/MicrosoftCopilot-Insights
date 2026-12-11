import assert from "node:assert/strict";
import { test } from "node:test";
import type { FilterState } from "../filters/FiltersContext";
import type { FrustrationRow, FrustrationSummary } from "../api/frustration";
import {
  FINDING_FILTERS,
  DEFAULT_FINDING,
  frustrationActiveCount,
  findingCoverage,
  peopleFrustrationShare,
  assessmentLines,
  assessmentRank,
  checkedNote,
  coverageNotes,
  execFrustrationSelection,
  execWithheldReason,
  frustrationDenominator,
  frustrationRowKey,
  frustrationSearchText,
  frustrationShare,
  isFindingFilter,
  listedRowsNote,
  matchesFrustrationSearch,
  ownFindingsEmptyReason,
} from "./frustration.ts";

function summary(patch: Partial<FrustrationSummary> = {}): FrustrationSummary {
  return {
    eligible: 24,
    checked: 18,
    frustration: 2,
    correction: 3,
    people_with_frustration: 2,
    people_assessable: 8,
    people_percentage: 25,
    frustration_assessable: 14,
    correction_assessable: 14,
    not_assessable: 4,
    pending: 6,
    percentage: 14.285714,
    ...patch,
  };
}

function row(patch: Partial<FrustrationRow> = {}): FrustrationRow {
  return {
    conversation_id: "c1",
    message_id: "m1",
    created_at: "2026-12-04T09:12:00Z",
    app: "Copilot Chat",
    frustration: "absent",
    correction: "absent",
    ...patch,
  };
}

test("a present label reads as a finding, with a shape as well as a colour", () => {
  const lines = assessmentLines(row({ frustration: "present" }));
  assert.deepEqual(lines, [{ mark: "▲", text: "Frustration", tone: "finding" }]);
});

test("both labels can appear on one prompt", () => {
  const lines = assessmentLines(row({ frustration: "present", correction: "present" }));
  assert.deepEqual(lines.map((l) => l.text), ["Frustration", "Corrective instruction"]);
  assert.ok(lines.every((l) => l.tone === "finding"));
});

test("waiting to be assessed is not the same as nothing found", () => {
  const pending = assessmentLines(row({ correction: "pending" }));
  const unjudgeable = assessmentLines(row({ correction: "not_assessable" }));
  assert.deepEqual(pending, [{ mark: "◇", text: "Correction: not checked yet", tone: "gap" }]);
  assert.deepEqual(unjudgeable, [{ mark: "◐", text: "Correction: not assessable", tone: "gap" }]);
  assert.notEqual(pending[0].text, unjudgeable[0].text);
});

test("a prompt assessed on both dimensions with neither label says so", () => {
  assert.deepEqual(assessmentLines(row()), [{ mark: "○", text: "No findings", tone: "none" }]);
});

test("sorting the assessment column puts findings first and clean prompts last", () => {
  const both = assessmentRank(row({ frustration: "present", correction: "present" }));
  const one = assessmentRank(row({ correction: "present" }));
  const gap = assessmentRank(row({ frustration: "not_assessable" }));
  const clean = assessmentRank(row());
  assert.ok(both > one);
  assert.ok(one > gap);
  assert.ok(gap > clean);
});

test("the search covers the person, the app and the finding words, never the prompt", () => {
  const r = row({ user_name: "Dana Reyes", frustration: "present" });
  const text = frustrationSearchText(r, "Copilot Chat");
  assert.ok(text.includes("dana reyes"));
  assert.ok(text.includes("copilot chat"));
  assert.ok(text.includes("frustration"));
  assert.ok(!text.includes("c1"), "conversation identifiers are not searchable text");
  assert.ok(!text.includes("m1"), "message identifiers are not searchable text");
});

test("an empty search matches every row, and a miss matches none", () => {
  const r = row({ user_name: "Dana Reyes" });
  assert.equal(matchesFrustrationSearch(r, "Copilot Chat", "   "), true);
  assert.equal(matchesFrustrationSearch(r, "Copilot Chat", "word"), false);
  assert.equal(matchesFrustrationSearch(r, "Copilot Chat", "REYES"), true);
});

test("nothing assessable is unavailable, not zero per cent", () => {
  assert.equal(frustrationShare(summary({ percentage: null, frustration_assessable: 0 })), null);
  assert.equal(frustrationShare(summary({ percentage: null })), null);
  assert.equal(frustrationShare(summary({ frustration_assessable: 0 })), null);
  assert.equal(frustrationShare(null), null);
});

test("a real share keeps a small figure visible", () => {
  assert.equal(frustrationShare(summary()), "14.3%");
  assert.equal(frustrationShare(summary({ percentage: 0.25 })), "0.3%");
  assert.equal(frustrationShare(summary({ percentage: 0, frustration_assessable: 14 })), "0.0%");
});

test("the denominator counts only the prompts that could be judged", () => {
  assert.equal(frustrationDenominator(summary()), "2 of 14 prompts that could be judged");
  assert.equal(
    frustrationDenominator(summary({ frustration: 1, frustration_assessable: 1 })),
    "1 of 1 prompt that could be judged",
  );
});

test("the coverage note names the gaps that exist and no others", () => {
  const notes = coverageNotes(summary());
  assert.ok(notes.some((n) => n.includes("have not been assessed")));
  assert.ok(notes.some((n) => n.includes("waiting to be assessed")));
  assert.ok(notes.some((n) => n.includes("could not be judged")));
  assert.ok(notes.some((n) => n.includes("must not be added together")));

  const complete = coverageNotes(
    summary({
      eligible: 18,
      checked: 18,
      pending: 0,
      not_assessable: 0,
      frustration_assessable: 18,
    }),
  );
  assert.equal(complete.length, 1, "only the both-labels caveat is always true");
});

test("“not assessable” is never claimed to put a prompt outside the percentage", () => {
  // A prompt can be judged on frustration and not on corrections, so the
  // not-assessable count is not the count left out of the percentage. Here
  // every prompt was judged on frustration and four were not judged on
  // corrections: nothing is outside the percentage at all.
  const notes = coverageNotes(
    summary({
      eligible: 18,
      checked: 18,
      pending: 0,
      not_assessable: 4,
      correction_assessable: 14,
      frustration_assessable: 18,
    }),
  );
  assert.ok(notes.some((n) => n.includes("Each finding is judged on its own")));
  assert.ok(
    !notes.some((n) => n.includes("outside the frustration percentage")),
    "nothing is outside the percentage when every prompt was judged on frustration",
  );
  // And when prompts really are outside it, they are counted separately —
  // prompts waiting and prompts never assessed included.
  const gapped = coverageNotes(summary({ eligible: 24, frustration_assessable: 14 }));
  const outside = gapped.find((n) => n.includes("outside the frustration percentage"));
  assert.ok(outside && outside.includes("10 of 24"));
  assert.ok(outside.includes("still waiting"));
});

test("nothing pending does not mean everything was checked", () => {
  // A prompt with no stored text, or in a language the assessment has not
  // been checked in, is neither assessed nor waiting.
  assert.equal(
    checkedNote(summary({ eligible: 24, checked: 18, pending: 0 }), "selection"),
    "◐ 6 not assessed",
  );
  assert.equal(
    checkedNote(summary({ eligible: 24, checked: 18, pending: 6 }), "selection"),
    "◐ 6 waiting, 6 not assessed",
  );
  assert.equal(
    checkedNote(summary({ eligible: 18, checked: 18, pending: 0 }), "selection"),
    "Every prompt in this selection",
  );
  assert.equal(
    checkedNote(summary({ eligible: 18, checked: 18, pending: 0 }), "yours"),
    "All of your prompts in this period",
  );
});

test("your own empty list never claims nothing was found when the counts say otherwise", () => {
  const nothingYet = summary({ checked: 0, frustration: 0, correction: 0 });
  assert.ok(ownFindingsEmptyReason(nothingYet, 0)!.startsWith("None of your prompts"));
  // Assessed, findings counted, but none of them in the rows at hand.
  const counted = summary({ checked: 18, frustration: 2, correction: 3 });
  assert.ok(ownFindingsEmptyReason(counted, 5)!.includes("counted above"));
  assert.ok(ownFindingsEmptyReason(counted, 0)!.includes("counted above"));
  // Assessed, and genuinely nothing found.
  const clean = summary({ checked: 18, frustration: 0, correction: 0 });
  assert.equal(
    ownFindingsEmptyReason(clean, 0),
    "No frustration and no corrective instruction were found in your prompts.",
  );
});

test("a row's key needs both identifiers, because neither is unique alone", () => {
  const a = row({ conversation_id: "c1", message_id: "m1" });
  const b = row({ conversation_id: "c3", message_id: "m1" });
  assert.notEqual(frustrationRowKey(a), frustrationRowKey(b));
  assert.equal(frustrationRowKey(a), "c1:m1");
});

test("the list choice that shows everything does not claim they were all checked", () => {
  const all = FINDING_FILTERS.find((f) => f.value === "all");
  assert.equal(all?.label, "All prompts");
});

test("the list note appears only when rows were left off, and defends the counts", () => {
  assert.equal(listedRowsNote(18, 18), null);
  assert.equal(listedRowsNote(18, 5), null);
  const note = listedRowsNote(500, 1200);
  assert.ok(note && note.includes("newest 500 of 1,200"));
  assert.ok(note && note.includes("counts above cover the whole selection"));
});

test("the executive selection drops everything that picks out a person", () => {
  const chosen: FilterState = {
    dateFrom: "2026-11-01",
    dateTo: "2026-11-30",
    users: ["u1", "u2"],
    departments: ["Finance"],
    managers: ["u9"],
    countries: ["AU"],
    kinds: ["typed"],
    apps: ["Cowork"],
    includeExcluded: true,
  };
  const kept = execFrustrationSelection(chosen);
  assert.deepEqual(kept, {
    dateFrom: "2026-11-01",
    dateTo: "2026-11-30",
    users: [],
    departments: [],
    managers: [],
    countries: [],
    kinds: ["typed"],
    apps: [],
    includeExcluded: true,
  });
});

test("a group too small to anonymise is withheld, and says why", () => {
  const withheld = execWithheldReason({ summary: null, withheld: true, min_group: 5 });
  assert.ok(withheld && withheld.startsWith("Withheld:"));
  assert.ok(withheld.includes("fewer than 5 people"));
  // A missing summary is withheld too, whatever the flag says.
  assert.ok(execWithheldReason({ summary: null, withheld: false, min_group: 5 }));
  assert.equal(
    execWithheldReason({ summary: summary(), withheld: false, min_group: 5 }),
    null,
  );
});

test("only the four documented list choices are accepted", () => {
  for (const value of ["all", "frustration", "correction", "not_assessable"]) {
    assert.equal(isFindingFilter(value), true);
  }
  assert.equal(isFindingFilter("everything"), false);
  assert.equal(isFindingFilter(""), false);
});

test("the initial and Reset finding selection is frustration only", () => {
  assert.equal(DEFAULT_FINDING, "frustration");
});

test("report coverage gives independent denominators without operational counters", () => {
  const text = findingCoverage(summary());
  assert.ok(text.includes("Frustration could be judged on 14 prompts"));
  assert.ok(text.includes("corrective instructions on 14"));
  assert.ok(!/processed|waiting|not assessed/i.test(text));
});

test("people percentages preserve decimals, real zero and unavailable", () => {
  assert.equal(peopleFrustrationShare(summary({ people_percentage: 31.3 })), "31.3%");
  assert.equal(peopleFrustrationShare(summary({ people_percentage: 0 })), "0.0%");
  assert.equal(peopleFrustrationShare(summary({ people_percentage: null })), null);
  assert.equal(peopleFrustrationShare(summary({ people_assessable: 0 })), null);
});

test("Reset stays available for All prompts and counts changes from Frustration only", () => {
  assert.equal(frustrationActiveCount(DEFAULT_FINDING, ""), 0);
  assert.equal(frustrationActiveCount("all", ""), 1);
  assert.equal(frustrationActiveCount("correction", ""), 1);
  assert.equal(frustrationActiveCount("not_assessable", "name"), 2);
  assert.equal(frustrationActiveCount(DEFAULT_FINDING, "name"), 1);
});
