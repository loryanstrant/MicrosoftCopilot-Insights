/**
 * The reporting side of prompts-only retention, locked in two ways.
 *
 * Behaviour: `stripRetiredFields` and `reportableFindings` are driven with
 * hostile legacy payloads — the shapes an installation still holds because the
 * approved database cleanup has not run — and asserted to drop every retired
 * figure while leaving every measured one alone.
 *
 * Contract: the screens and the API types are read as text, because the thing
 * worth preventing is a figure coming back, and `noUnusedLocals` is off in this
 * project so a dead reference does not fail the type check. The source-text
 * tests in `uiFeedback.test.ts` are the pattern.
 */
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import type { FindingRow } from "../api/types";
import {
  LEGACY_BASIS_RESPONSE,
  LEGACY_NOTES_WITHHELD,
  LEGACY_SCORE_UNAFFECTED,
  NOTES_UNVERIFIED_WITHHELD,
  PROMPTS_ONLY_REASON,
  RETIRED_FINDING_KINDS,
  RETIRED_RESPONSE_FIELDS,
  UNAVAILABLE,
  UNAVAILABLE_HINT,
  legacyTipsWithheld,
  mayShowNotes,
  notesProvenance,
  reportableFindings,
  stripRetiredFields,
  unavailableNote,
  unverifiedTipsWithheld,
  wroteFromResponse,
} from "./promptsOnly.ts";

const source = (path: string) => readFileSync(new URL(path, import.meta.url), "utf8");

/** The file with its comments taken out — what a reader actually sees.
 *
 *  The correction's own comments quote the wording they retired, so a search
 *  for a retired claim has to ignore them or it finds the explanation of why
 *  the claim is gone. */
const prose = (path: string) =>
  source(path)
    .replace(/\/\*[\s\S]*?\*\//g, "")
    .replace(/^[ \t]*\/\/.*$/gm, "");

const CREDIT_PAGES = [
  "../pages/CostPage.tsx",
  "../pages/ExecCostPage.tsx",
  "../pages/PersonalPage.tsx",
  "../pages/AboutPage.tsx",
  "../pages/SetupGuidePage.tsx",
];

// --- the words -----------------------------------------------------------

test("the unavailable wording says it is not a measurement of nought", () => {
  assert.equal(UNAVAILABLE, "Not available");
  assert.match(UNAVAILABLE_HINT, /prompts/i);
  // "0", "false", "completed" and "unclear" are each a figure somebody would
  // act on, so the reason has to rule them out in words rather than leaving a
  // reader to guess which one the blank means.
  assert.match(PROMPTS_ONLY_REASON, /not a figure of zero/i);
  assert.match(PROMPTS_ONLY_REASON, /cannot be measured/i);
  assert.doesNotMatch(PROMPTS_ONLY_REASON, /\bunclear\b/i);
});

test("the wording says what is reported, never that the old answers have gone", () => {
  // The new collector is deployed BEFORE the approved database cleanup runs, so
  // for a while an installation still physically holds answers this build no
  // longer reads. "We no longer report it" is true from deployment; "it has
  // been erased" is not, and a screen that says so is making a promise about
  // somebody's database and backups that nobody has checked.
  assert.match(PROMPTS_ONLY_REASON, /uses user prompts only/i);
  assert.match(UNAVAILABLE_HINT, /user prompts only/i);
  assert.doesNotMatch(PROMPTS_ONLY_REASON, /not kept|not retained|never keeps/i);
  assert.doesNotMatch(UNAVAILABLE_HINT, /not kept|not retained|never keeps/i);
});

test("a screen that says answers are not held also says the clearing is separate", () => {
  // Either form is allowed: "no longer reported" needs nothing, and a retention
  // statement about what this build collects needs the caveat beside it.
  const claimsNotHeld = /are not retained|not stored|are not kept|is not kept|never keeps/i;
  const caveat = /separate (operation|step)|by this build|collected before this change/i;
  for (const path of [
    ...CREDIT_PAGES,
    "../lib/promptsOnly.ts",
    "../lib/setup.ts",
    "../components/TaskDrawer.tsx",
    "../pages/OverviewPage.tsx",
    "../pages/WastagePage.tsx",
    "../pages/SchedulesPage.tsx",
    "../pages/PromptQualityPage.tsx",
    "../pages/UseCasesPage.tsx",
    "../pages/OpportunitiesPage.tsx",
    "../pages/ConversationsPage.tsx",
    "../pages/SettingsPage.tsx",
  ]) {
    const text = prose(path);
    assert.doesNotMatch(text, /\b(erased|purged|wiped)\b/i, `${path} claims an erasure`);
    if (claimsNotHeld.test(text)) {
      assert.match(text, caveat, `${path} says answers are not held without the separate-clearing caveat`);
    }
  }
});

test("a table note reads as one sentence about the measures it names", () => {
  const note = unavailableNote("Outcomes and working time");
  assert.equal(note, `Outcomes and working time are no longer reported. ${PROMPTS_ONLY_REASON}`);
});

// --- stripRetiredFields --------------------------------------------------

test("every retired field is dropped from a flat payload", () => {
  const row: Record<string, unknown> = {};
  for (const key of RETIRED_RESPONSE_FIELDS) row[key] = 1;
  stripRetiredFields(row);
  assert.deepEqual(Object.keys(row), []);
});

test("a hostile legacy payload loses its outcome, its counts and its durations", () => {
  // Each value here is the one that would be believed if it got through: a
  // task that says it completed, a nought that reads as "nothing was wasted",
  // and a duration that reads as "it finished instantly".
  const payload = stripRetiredFields({
    conversation_id: "c1",
    outcome: "completed",
    outcome_reason: "produced a result",
    response_count: 5,
    completed_pct: 0,
    empty_runs: 3,
    empty_result: false,
    active_minutes: 0,
    elapsed_seconds: 0,
    waiting_seconds: 7200,
    waited_for_approval: true,
    prompt_count: 4,
    word_count: 120,
    score: 7,
    credits: 12.5,
    credits_basis: "apportioned_equally",
    credits_note: "an equal share of that day's credits",
    tools: 3,
    stalled: null,
    off_hours: true,
  } as Record<string, unknown>);
  assert.deepEqual(payload, {
    conversation_id: "c1",
    prompt_count: 4,
    word_count: 120,
    score: 7,
    credits: 12.5,
    credits_basis: "apportioned_equally",
    credits_note: "an equal share of that day's credits",
    tools: 3,
    stalled: null,
    off_hours: true,
  });
});

test("retired durations are dropped at depth, inside arrays and stats blobs", () => {
  const payload = stripRetiredFields({
    rows: [
      { conversation_id: "a", longest_wait_seconds: 12345, prompt_count: 2 },
      { conversation_id: "b", working_minutes: 41.5, waiting_minutes: 3.2 },
    ],
    run: {
      stats: {
        longest_wait_seconds: 999,
        median_active_minutes: 8,
        empty_runs: 2,
        prompts: 31,
        nested: { deeper: { waiting_seconds: 60, tool_calls: 4 } },
      },
    },
  });
  assert.deepEqual(payload, {
    rows: [
      { conversation_id: "a", prompt_count: 2 },
      { conversation_id: "b" },
    ],
    run: { stats: { prompts: 31, nested: { deeper: { tool_calls: 4 } } } },
  });
});

test("the stats blob has no exemption", () => {
  // It is rendered key by key whatever is in it, which makes it the one place
  // a legacy figure would reach a screen without any code naming it.
  assert.match(source("./promptsOnly.ts"), /Nothing is exempt, stats blobs included/);
  assert.match(source("../api/client.ts"), /return stripRetiredFields\(await resp\.json\(\)\) as T;/);
});

test("the payload is stripped in place, so nothing holds an unstripped copy", () => {
  const row = { outcome: "completed", prompt_count: 1 };
  assert.equal(stripRetiredFields(row), row);
  assert.equal("outcome" in row, false);
});

test("a value that is not an object comes back untouched", () => {
  assert.equal(stripRetiredFields(null), null);
  assert.equal(stripRetiredFields(undefined), undefined);
  assert.equal(stripRetiredFields(7), 7);
  assert.equal(stripRetiredFields("outcome"), "outcome");
  assert.equal(stripRetiredFields(false), false);
});

test("the retired list names no figure that is still measured", () => {
  const measured = [
    "prompt_count",
    "word_count",
    "score",
    "credits",
    "credits_basis",
    "credits_note",
    "tool_calls",
    "tools",
    "off_hours",
    "off_hours_runs",
    "stalled",
    "stalled_runs",
    "stalled_on_approval",
    "runs",
    "tasks",
    "prompts",
  ];
  for (const key of measured) assert.equal(RETIRED_RESPONSE_FIELDS.includes(key as never), false, key);
  assert.equal(new Set(RETIRED_RESPONSE_FIELDS).size, RETIRED_RESPONSE_FIELDS.length);
});

// --- reportableFindings --------------------------------------------------

const finding = (kind: string): FindingRow =>
  ({ finding_id: `f-${kind}`, kind, severity: "low", weight: 1 }) as unknown as FindingRow;

test("a stored empty-runs finding is dropped before anything counts it", () => {
  const rows = [finding("off_hours"), finding("empty_runs"), finding("duplicate")];
  const kept = reportableFindings(rows);
  assert.deepEqual(kept.map((f) => f.kind), ["off_hours", "duplicate"]);
  // Order is the server's ranking, and the input is left alone: a page that
  // also shows a total counts the filtered list, never the original length.
  assert.equal(rows.length, 3);
});

test("the only retired finding kind is the one read off Cowork's answer", () => {
  assert.deepEqual([...RETIRED_FINDING_KINDS], ["empty_runs"]);
  assert.deepEqual(reportableFindings([]), []);
});

// --- the model's notes on an older analysis ------------------------------

test("an analysis counts as written from the answer only on the one known basis", () => {
  // Attribution, not permission. This answers "does the row SAY the answer was
  // read", which decides which sentence truthfully describes how a judgement
  // was reached — so it is matched against one string and nothing else, and a
  // row that records nothing is not a row that records an answer.
  assert.equal(LEGACY_BASIS_RESPONSE, "response_visible");
  assert.equal(wroteFromResponse({ legacy_basis: "response_visible" }), true);
  assert.equal(wroteFromResponse({ legacy_basis: null }), false);
  assert.equal(wroteFromResponse({}), false);
  assert.equal(wroteFromResponse({ legacy_basis: "" }), false);
  assert.equal(wroteFromResponse({ legacy_basis: "Response_Visible" }), false);
  assert.equal(wroteFromResponse({ legacy_basis: "some_future_basis" }), false);
  // A flag where a basis is expected is not a basis.
  assert.equal(wroteFromResponse({ legacy_basis: true as unknown as string }), false);
});

test("the notes are shown only on a row that proves the prompt was all there was", () => {
  // Fails CLOSED, and this is the whole safety argument. Showing a note that
  // may quote an answer the product no longer keeps would break the retention
  // boundary itself; a missing coaching tip does not. So an explicit null —
  // the API stating "the prompt alone" — is the only state that permits the
  // prose, and every other state holds it back.
  assert.equal(notesProvenance({ legacy_basis: null }), "prompt_only");
  assert.equal(notesProvenance({ legacy_basis: "response_visible" }), "response_visible");
  // A payload that never carried the key proves nothing. `{}` and
  // `{ legacy_basis: null }` are different statements and only the second is
  // the API saying anything at all.
  assert.equal(notesProvenance({}), "unverified");
  assert.equal(notesProvenance({ legacy_basis: "some_future_basis" }), "unverified");
  assert.equal(notesProvenance({ legacy_basis: "" }), "unverified");
  assert.equal(notesProvenance({ legacy_basis: "Response_Visible" }), "unverified");
  assert.equal(notesProvenance({ legacy_basis: true as unknown as string }), "unverified");
  assert.equal(notesProvenance({ legacy_basis: undefined }), "unverified");

  assert.equal(mayShowNotes({ legacy_basis: null }), true);
  for (const row of [
    {},
    { legacy_basis: "response_visible" },
    { legacy_basis: "some_future_basis" },
    { legacy_basis: "" },
    { legacy_basis: undefined },
  ]) {
    assert.equal(mayShowNotes(row), false, JSON.stringify(row));
  }
});

test("a row that records nothing is never described as one that read the answer", () => {
  // The two withheld explanations are two different claims. Telling an
  // unrecorded row it was judged from Copilot's answer invents a provenance
  // the row never stated, which is the same class of mistake as inventing a
  // figure of nought.
  assert.notEqual(NOTES_UNVERIFIED_WITHHELD, LEGACY_NOTES_WITHHELD);
  assert.doesNotMatch(NOTES_UNVERIFIED_WITHHELD, /Copilot/i);
  assert.doesNotMatch(NOTES_UNVERIFIED_WITHHELD, /still being kept/i);
  assert.match(NOTES_UNVERIFIED_WITHHELD, /cannot confirm/i);
  assert.match(NOTES_UNVERIFIED_WITHHELD, /uses user prompts only/i);
  assert.equal(NOTES_UNVERIFIED_WITHHELD.endsWith(LEGACY_SCORE_UNAFFECTED), true);
  assert.doesNotMatch(NOTES_UNVERIFIED_WITHHELD, /\b(erased|purged|wiped|deleted)\b/i);

  // Its list form agrees with its own count and does not open on the same
  // words as the other note, because both can stand under one list.
  const one = unverifiedTipsWithheld(1);
  assert.match(one, /^One tip is held back\. This report cannot confirm it was written/);
  assert.doesNotMatch(one, /\bthey\b/i);
  const many = unverifiedTipsWithheld(3);
  assert.match(many, /^3 tips are held back\. This report cannot confirm they were written/);
  for (const note of [one, many]) {
    assert.doesNotMatch(note, /Copilot/i);
    assert.equal(note.endsWith(LEGACY_SCORE_UNAFFECTED), true);
    assert.doesNotMatch(note, /not shown/i);
  }
});

test("the withheld-notes wording keeps the score and claims no erasure", () => {
  // The score rates the brief the person typed, which is exactly what this
  // build keeps, so a reader must not take the missing prose for a missing
  // rating.
  assert.match(LEGACY_NOTES_WITHHELD, /Brief score is unaffected/i);
  assert.match(LEGACY_NOTES_WITHHELD, /not shown/i);
  assert.match(LEGACY_NOTES_WITHHELD, /uses user prompts only/i);
  assert.doesNotMatch(LEGACY_NOTES_WITHHELD, /\b(erased|purged|wiped|deleted)\b/i);
  assert.equal(LEGACY_NOTES_WITHHELD.endsWith(LEGACY_SCORE_UNAFFECTED), true);
});

test("the coaching note agrees with the number of tips it is holding back", () => {
  // One tip is "it", several are "they". The earlier wording said "One
  // earlier tip is not shown. They were produced…" in the same breath, which
  // reads as a mistake and costs the explanation its credibility.
  const one = legacyTipsWithheld(1);
  assert.match(one, /^One earlier tip is not shown\. It was written/);
  assert.doesNotMatch(one, /\bthey\b/i);
  assert.doesNotMatch(one, /\btips\b/i);

  const many = legacyTipsWithheld(4);
  assert.match(many, /^4 earlier tips are not shown\. They were written/);

  // Both forms carry the reason and the score reassurance, say "not shown"
  // exactly once, and claim nothing about the stored answers being gone.
  for (const note of [one, many]) {
    assert.match(note, /uses user prompts only/i);
    assert.equal(note.endsWith(LEGACY_SCORE_UNAFFECTED), true);
    assert.equal(note.match(/not shown/gi)?.length, 1);
    assert.doesNotMatch(note, /\b(erased|purged|wiped|deleted)\b/i);
  }
});

test("the task panel holds back all four written notes and says so in their place", () => {
  const drawer = prose("../components/TaskDrawer.tsx");
  // Withholding is the default and `prompt_only` is the one exception, written
  // that way round on purpose: a state added later withholds rather than
  // falling through to showing the prose.
  assert.match(drawer, /const provenance = notesProvenance\(a\);/);
  assert.match(
    drawer,
    /const withheldNotes = provenance !== "prompt_only" && hasNotes;/,
  );
  // The explanation only stands in for notes that exist. A row the model never
  // wrote prose for would otherwise be told its notes are hidden, which
  // invents notes that were never written.
  assert.match(
    drawer,
    /const hasNotes = Boolean\(a\.notes_withheld \|\| a\.summary \|\| a\.insight \|\| a\.coaching_tip \|\| a\.better_prompt\);/,
  );
  // One reason per state, never the other's words.
  assert.match(
    drawer,
    /const withheldReason =\s*provenance === "response_visible" \? LEGACY_NOTES_WITHHELD : NOTES_UNVERIFIED_WITHHELD;/,
  );
  // The summary is replaced by the explanation rather than dropped, so the
  // panel never reads as a task nobody had anything to say about — and the
  // other arm of that same ternary still shows the summary on every ordinary
  // row, which is the half a collapsed branch would silently lose.
  assert.match(
    drawer,
    /\{withheldNotes \? \([\s\S]*?\{withheldReason\}[\s\S]*?\) : \(\s*a\.summary && <p/,
  );
  for (const field of ["insight", "coaching_tip", "better_prompt"]) {
    assert.match(drawer, new RegExp(`\\{!withheldNotes && a\\.${field} &&`), field);
  }
  // Three attributions for three states: the answer was read, the prompt was
  // all there was, or nobody recorded it. The third claims neither of the
  // others.
  assert.match(drawer, /: provenance === "response_visible"\n/);
  assert.match(drawer, /: provenance === "prompt_only"\n/);
  assert.match(drawer, /what this analysis was judged from is not recorded/);
  assert.doesNotMatch(drawer, /judgedFromResponse|legacyNotes/);
});

test("the coaching list shows only proven tips and accounts for the rest by reason", () => {
  const personal = prose("../pages/PersonalPage.tsx");
  // Keeps only what it may show, rather than dropping the one state it knows
  // to be unsafe: an unrecorded basis is held back too.
  assert.match(personal, /const tips = written\.filter\(\(r\) => mayShowNotes\(r\)\);/);
  assert.match(personal, /const fromResponse = written\.filter\(\(r\) => wroteFromResponse\(r\)\)\.length;/);
  assert.match(personal, /const unverified = written\.length - tips\.length - fromResponse;/);
  // Two counts, two notes, each in its own words.
  assert.match(personal, /\{fromResponse > 0 && \(/);
  assert.match(personal, /\{legacyTipsWithheld\(fromResponse\)\}/);
  assert.match(personal, /\{unverified > 0 && \(/);
  assert.match(personal, /\{unverifiedTipsWithheld\(unverified\)\}/);
});

test("the basis is an optional string in the contract, on both shapes that carry a tip", () => {
  const types = source("../api/types.ts");
  // Optional and nullable: an older row simply does not carry it, and a
  // required field would make every legacy payload fail the type. A string
  // rather than a boolean, so it names what the judgement stood on instead of
  // asserting that a reply still exists.
  assert.equal(types.match(/^\s*legacy_basis\?: string \| null;$/gm)?.length, 2);
  assert.doesNotMatch(types, /legacy_basis\?: boolean/);
  assert.doesNotMatch(types, /^\s*response_visible\??:/gm);
  // It names the basis; it is never a copy of the answer.
  assert.doesNotMatch(types, /\bresponse_text\b|\bresponse_body\b/);
});

// --- the contract in api/types.ts ---------------------------------------

test("no retired field is declared anywhere in the report app", () => {
  const files = [
    "../api/types.ts",
    "../api/client.ts",
    "../lib/taskColumns.tsx",
    "../lib/analysis.tsx",
    "../lib/kinds.tsx",
    "../components/TaskDrawer.tsx",
    "../components/Comparison.tsx",
    ...CREDIT_PAGES,
    "../pages/OverviewPage.tsx",
    "../pages/WastagePage.tsx",
    "../pages/SchedulesPage.tsx",
    "../pages/PromptQualityPage.tsx",
    "../pages/UseCasesPage.tsx",
    "../pages/OpportunitiesPage.tsx",
    "../pages/ConversationsPage.tsx",
  ];
  for (const path of files) {
    const text = prose(path);
    for (const key of RETIRED_RESPONSE_FIELDS) {
      // Declared in a type, or read off a payload: both are this build
      // believing the figure still exists.
      assert.doesNotMatch(text, new RegExp(`\\b${key}\\s*\\??\\s*:`), `${path} declares ${key}`);
      assert.doesNotMatch(text, new RegExp(`\\.${key}\\b`), `${path} reads ${key}`);
    }
  }
});

test("the credits contract is today's basis, two historical ones, and no measurement", () => {
  const types = source("../api/types.ts");
  // The two historical values arrive under their own names — the API does not
  // fold them into one label — and `legacy_estimate` is a boolean on the
  // summary, never a row's basis.
  assert.match(
    types,
    /credits_basis\?: "apportioned_equally" \| "matched_by_time" \| "apportioned_by_working_time" \| null;/,
  );
  assert.doesNotMatch(types, /credits_basis\?[^;]*"legacy_estimate"/);
  assert.doesNotMatch(prose("../api/types.ts"), /credits_measured/);
  assert.doesNotMatch(prose("../api/types.ts"), /matched_tasks|matched_credits/);
  assert.match(types, /task_basis: \{\s*estimated_tasks: number;\s*estimated_credits: number;\s*legacy_tasks: number;\s*legacy_credits: number;[\s\S]*?legacy_estimate: boolean;\s*unit: string \| null;\s*\}/);
});

test("both historical bases are labelled historical, and an unknown one says nothing", () => {
  const drawer = prose("../components/TaskDrawer.tsx");
  assert.match(drawer, /task\.credits_basis === "matched_by_time"/);
  assert.match(drawer, /task\.credits_basis === "apportioned_by_working_time"/);
  assert.match(drawer, /an older estimate, shown as it was recorded/);
  // A basis this build has never heard of falls through to nothing rather than
  // being described as one of the two it is not.
  assert.match(drawer, /\) : null\}/);
});

test("the figures that were never a per-task measurement are stripped by name", () => {
  for (const key of ["credits_measured", "matched_tasks", "matched_credits"]) {
    assert.equal(RETIRED_RESPONSE_FIELDS.includes(key as never), true, key);
  }
  // Replaced `empty_credits` on the schedule payloads and is genuinely
  // measured, so stripping it would lose a real figure.
  assert.equal(RETIRED_RESPONSE_FIELDS.includes("off_hours_credits" as never), false);
  assert.equal(RETIRED_RESPONSE_FIELDS.includes("empty_credits" as never), true);
});

test("no screen calls a per-task credit figure a measurement", () => {
  // Microsoft bills credits per person per day. There is no per-task
  // measurement to report, so the old claim that one task was measured and
  // another estimated cannot be true of anything.
  for (const path of CREDIT_PAGES) {
    const text = prose(path);
    assert.doesNotMatch(text, /measured figure/i, path);
    assert.doesNotMatch(text, /measured for a task/i, path);
    assert.doesNotMatch(text, /matched by time/i, path);
    assert.doesNotMatch(text, /from working time/i, path);
    assert.doesNotMatch(text, /were measured/i, path);
  }
  assert.doesNotMatch(prose("../components/TaskDrawer.tsx"), /label="Credits"/);
  assert.match(prose("../components/TaskDrawer.tsx"), /label="Est\. credits"/);
});

test("the equal share says which day it is a share of", () => {
  // A share of one day is not a share of the period, and a reader who takes it
  // for the period is out by however many days they chose.
  for (const path of CREDIT_PAGES) assert.match(prose(path), /shared equally|equal share/i, path);
  assert.match(prose("../pages/CostPage.tsx"), /per person per day/i);
  assert.match(prose("../pages/AboutPage.tsx"), /per person per day/i);
});

test("an older credit figure is shown as historical, never as today's estimate", () => {
  const cost = prose("../pages/CostPage.tsx");
  assert.match(cost, /legacy_tasks/);
  assert.match(cost, /as they were recorded|as they stand/i);
  assert.match(prose("../components/TaskDrawer.tsx"), /matched_by_time/);
  assert.match(prose("../components/TaskDrawer.tsx"), /an older estimate, shown as it was recorded/);
});

// --- the screens say so, in the place the figure used to be --------------

test("the tiles whose figure has gone keep their place and say why", () => {
  for (const path of [
    "../pages/CostPage.tsx",
    "../pages/PersonalPage.tsx",
    "../pages/PromptQualityPage.tsx",
    "../pages/UseCasesPage.tsx",
  ]) {
    const text = prose(path);
    assert.match(text, /UNAVAILABLE/, path);
    assert.match(text, /unavailableNote\(/, path);
  }
});

test("a removed table column is explained in visible text, not a hover title", () => {
  // A `title` attribute is invisible on a touch screen and to a keyboard, so
  // the explanation sits in the page where the column was.
  const useCases = prose("../pages/UseCasesPage.tsx");
  assert.match(useCases, /<p className="text-xs text-slate-400 dark:text-slate-500">\s*\{unavailableNote\(/);
  assert.doesNotMatch(useCases, /title=\{title\}/);
});

test("the outcome vocabulary is gone rather than left dark", () => {
  for (const path of ["../lib/analysis.tsx", "../lib/taskColumns.tsx", "../pages/PromptQualityPage.tsx", "../pages/PersonalPage.tsx"]) {
    assert.doesNotMatch(prose(path), /OutcomeTag|OUTCOME\b/, path);
  }
  // "None wasted" and "Produced a result" were both verdicts read off an
  // answer, so neither may be rendered anywhere.
  for (const path of ["../pages/WastagePage.tsx", "../pages/SchedulesPage.tsx", "../components/TaskDrawer.tsx"]) {
    assert.doesNotMatch(prose(path), /None wasted|Produced a result/, path);
  }
});


test("legacy wording names the earlier method without claiming every row had an answer", () => {
  const drawer = prose("../components/TaskDrawer.tsx");
  assert.match(drawer, /under the earlier method, which allowed Copilot answers as context/);
  assert.doesNotMatch(drawer, /before this change, from the user prompts, the audit details and Copilot's answer/);
  const personal = prose("../pages/PersonalPage.tsx");
  assert.match(personal, /Existing Brief scores are kept/);
  assert.match(personal, /earlier briefs are not automatically reassessed/);
});


test("About makes retired outcome and timing figures unconditionally unavailable", () => {
  const text = prose("../pages/AboutPage.tsx").replace(/\s+/g, " ");
  assert.match(text, /Task outcomes, completion rates and response-derived timing are unavailable in this build/);
  assert.match(text, /Working time<\/span> is not available/);
  assert.match(text, /Runs that found nothing and their credit cost are not available/);
  assert.doesNotMatch(text, /unavailable when the retained prompt/);
  assert.doesNotMatch(text, /Credit and working-time figures retain/);
  assert.match(text, /Responses collected before this change are cleared by a separate operation/);
});
