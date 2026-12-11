/**
 * Prompts-only retention, on the reporting side.
 *
 * The product keeps what a person typed and never keeps Copilot's answer. Every
 * figure that was read off an answer — how a task turned out, how many
 * responses there were, how long Cowork worked, whether a scheduled run found
 * anything — therefore cannot be measured any more.
 *
 * The rule for all of them is the same, and it is the house rule *Measured, not
 * invented*: a figure nobody can measure is reported as unavailable, in words,
 * where it used to be. It is never a 0, never a `false`, never "completed" and
 * never "unclear", because each of those is a measurement somebody would act
 * on — "no runs wasted" and "we cannot tell you how many runs were wasted" are
 * opposite statements.
 *
 * Two halves, then:
 *
 *  - the wording, in one place, so twenty screens say the same thing; and
 *  - `stripRetiredFields`, which drops the retired keys out of every API
 *    response as it arrives. The database cleanup is a separate, explicitly
 *    approved operation that has not run, so a running installation still holds
 *    rows with the old values in them. Removing the fields from `api/types.ts`
 *    stops this build from reading them, but a legacy value cannot be allowed to
 *    reach a page by any route at all — including the run-history stats blob,
 *    which is rendered key by key whatever is in it.
 */
import type { FindingRow } from "../api/types";

/** The words that stand where a response-derived figure used to be. */
export const UNAVAILABLE = "Not available";

/** The short line under such a figure — fits a card subtitle or a chip. */
export const UNAVAILABLE_HINT = "This report uses user prompts only";

/**
 * Why it is unavailable, in full, for an explanation bubble or a note.
 *
 * It says what this build REPORTS, and never that the old values have gone.
 * The collector stops keeping answers before the database cleanup is run —
 * that cleanup is a separate, separately approved operation — so for a while a
 * real installation still holds answers that this build no longer reads. "We
 * no longer report it" is true from the moment this build is deployed; "it has
 * been erased" would not be, and must not be said on a screen until the
 * cleanup has actually been run and proven.
 */
export const PROMPTS_ONLY_REASON =
  "This report uses user prompts only, so this cannot be measured. " +
  "It is not a figure of zero, a completed task or a run that found something — it is simply not available.";

/**
 * Why the model's written notes are not shown on an analysis.
 *
 * An analysis recorded before the correction was written with Copilot's answer
 * in front of the model, so its summary, its adoption insight, its coaching tip
 * and its rewritten brief may all describe or quote that answer. The score is a
 * different thing and is kept: it rates what the person typed, which is what
 * this build keeps. Saying so is the point — a panel that silently lost its tip
 * would read as a task nobody had anything to say about.
 *
 * Two reasons to hold prose back, and they are not the same statement, so they
 * do not share a sentence: the row SAYS the answer was read, or the row does
 * not say what it was read from at all. Each reason has a panel form and a
 * counted list form, because a panel is talking about the one analysis in front
 * of the reader while a list has already said how many tips it is missing and
 * must agree with its own count.
 */
export const LEGACY_SCORE_UNAFFECTED =
  "The Brief score is unaffected: it rates what the person typed.";

/** The whole explanation, for a panel showing one analysis whose row names the
 *  answer as part of what it was judged from. */
export const LEGACY_NOTES_WITHHELD =
  "The written notes on this analysis are not shown. They were written while " +
  "Copilot's answer was still being kept, so they may describe or quote that " +
  `answer, and this report uses user prompts only. ${LEGACY_SCORE_UNAFFECTED}`;

/**
 * The same, for an analysis whose row does not prove what it was judged from.
 *
 * Says only what is true: this build cannot confirm the notes came from the
 * prompt alone. It must not borrow the sentence above — asserting that the
 * answer was read would be a claim about a row that never said so — and it
 * must not claim the notes are safe either, which is why they are held back.
 */
export const NOTES_UNVERIFIED_WITHHELD =
  "The written notes on this analysis are not shown. This report cannot " +
  "confirm they were written from the user prompt alone, and this report uses " +
  `user prompts only. ${LEGACY_SCORE_UNAFFECTED}`;

/** The answer-was-read explanation for a list of coaching tips, agreeing with
 *  the count it is given. One withheld tip is "it", several are "they": a note
 *  whose own grammar is out reads as a mistake and gets trusted less. */
export function legacyTipsWithheld(count: number): string {
  return count === 1
    ? "One earlier tip is not shown. It was written while Copilot's answer was " +
        "still being kept, so it may describe or quote that answer, and this " +
        `report uses user prompts only. ${LEGACY_SCORE_UNAFFECTED}`
    : `${count} earlier tips are not shown. They were written while Copilot's ` +
        "answer was still being kept, so they may describe or quote that answer, " +
        `and this report uses user prompts only. ${LEGACY_SCORE_UNAFFECTED}`;
}

/**
 * The not-proven explanation for a list of coaching tips.
 *
 * "Held back" rather than "not shown" on purpose: both notes can stand under
 * the same list, and two paragraphs opening on the same words read as one
 * sentence printed twice.
 */
export function unverifiedTipsWithheld(count: number): string {
  return count === 1
    ? "One tip is held back. This report cannot confirm it was written from the " +
        `user prompt alone, and this report uses user prompts only. ${LEGACY_SCORE_UNAFFECTED}`
    : `${count} tips are held back. This report cannot confirm they were ` +
        "written from the user prompt alone, and this report uses user prompts " +
        `only. ${LEGACY_SCORE_UNAFFECTED}`;
}

/**
 * The one basis that means the model could read Copilot's answer.
 *
 * `legacy_basis` is a string rather than a flag so it can name what an
 * analysis was judged from without asserting that a reply still exists. This
 * is the only value written today.
 */
export const LEGACY_BASIS_RESPONSE = "response_visible";

/**
 * What an analysis was judged from, as this build is willing to state it.
 *
 *  - `response_visible` — the row names Copilot's answer as part of what the
 *    model read. Said out loud, because it is recorded.
 *  - `prompt_only` — the row carries the basis key with no value, which is how
 *    the API states "the prompt alone". This is the ONLY state that permits
 *    the model's prose to be shown.
 *  - `unverified` — no basis key at all, a basis this build has never heard
 *    of, or something that is not a basis. Nothing is known, so nothing is
 *    claimed in either direction and the prose is held back.
 *
 * Note which way this fails. Showing a note that may quote an answer the
 * product no longer keeps would break the retention boundary itself, and no
 * amount of missing coaching does that, so an unknown row withholds. The
 * ratings are untouched either way: they rate the brief the person typed.
 */
export type NotesProvenance = "prompt_only" | "response_visible" | "unverified";

export function notesProvenance(row: { legacy_basis?: string | null }): NotesProvenance {
  // Absent and present-but-null are different statements and the difference is
  // the whole permission: a payload that forgot the field proves nothing, while
  // an explicit null is the API saying the prompt was all the model had.
  if (!("legacy_basis" in row)) return "unverified";
  if (row.legacy_basis === null) return "prompt_only";
  if (row.legacy_basis === LEGACY_BASIS_RESPONSE) return "response_visible";
  return "unverified";
}

/** Whether this build may show the model's written notes for a row. */
export function mayShowNotes(row: { legacy_basis?: string | null }): boolean {
  return notesProvenance(row) === "prompt_only";
}

/**
 * Whether the row itself says the answer was read.
 *
 * Matched against that one known string and nothing else, and this is about
 * ATTRIBUTION, not permission: it decides which sentence truthfully describes
 * how a judgement was reached. Permission to show the prose is
 * `mayShowNotes`, which is the stricter question — a row this returns false
 * for may still be a row nothing is known about.
 */
export function wroteFromResponse(row: { legacy_basis?: string | null }): boolean {
  return row.legacy_basis === LEGACY_BASIS_RESPONSE;
}

/**
 * A note for a table, chart or card whose measures have gone.
 *
 * `measures` names them as the reader saw them, and reads on into "are no
 * longer reported" — so pass a plural phrase: "Outcomes and working time".
 */
export function unavailableNote(measures: string): string {
  return `${measures} are no longer reported. ${PROMPTS_ONLY_REASON}`;
}

/**
 * Keys the correction retires, by the name they travel under in the API.
 *
 * Response counts, outcomes, completion rates, empty-run figures, every
 * duration, and the credit figures that claimed a per-task measurement. The
 * durations appear under both a `_seconds` and a `_minutes` name, and in both
 * the report payloads and the run-history stats blob, so each spelling is
 * listed: a blob is rendered key by key, and a key this list misses is a legacy
 * figure on screen.
 *
 * `stalled_on_approval`, `stalled_runs`, the off-hours figures —
 * `off_hours_runs` and `off_hours_credits`, which replaced `empty_credits` on
 * the schedule payloads — tool calls, prompt and word counts, scores and the
 * `credits` amount itself are all still measured from the prompt and the audit
 * log, so they are deliberately absent from this list.
 */
export const RETIRED_RESPONSE_FIELDS = [
  "active_minutes",
  "active_seconds",
  "completed_pct",
  "credits_measured",
  "elapsed_seconds",
  "empty_credits",
  "empty_pct",
  "empty_response_count",
  "empty_result",
  "empty_run_credits",
  "empty_run_pct",
  "empty_runs",
  "empty_scheduled_runs",
  "longest_wait_minutes",
  "longest_wait_seconds",
  "matched_credits",
  "matched_tasks",
  "median_active_minutes",
  "median_elapsed_minutes",
  "org_completed_pct",
  "outcome",
  "outcome_reason",
  "outcomes",
  "response_count",
  "waited_for_approval",
  "waiting_minutes",
  "waiting_seconds",
  "working_minutes",
] as const;

const RETIRED = new Set<string>(RETIRED_RESPONSE_FIELDS);

/**
 * Drop every retired key out of a parsed API response, at any depth.
 *
 * Mutates and returns the value it was given: it is handed freshly parsed JSON
 * that nothing else holds a reference to, and copying a people table of several
 * thousand rows to delete two keys would be the expensive way round.
 *
 * Nothing is exempt, stats blobs included. A blob rendered key by key is
 * exactly where a legacy `empty_runs` would otherwise surface, and losing a
 * similarly named collection stat from one admin line is the cheaper mistake.
 */
export function stripRetiredFields<T>(value: T): T {
  if (Array.isArray(value)) {
    for (const item of value) stripRetiredFields(item);
    return value;
  }
  if (value !== null && typeof value === "object") {
    const row = value as Record<string, unknown>;
    for (const key of Object.keys(row)) {
      if (RETIRED.has(key)) delete row[key];
      else stripRetiredFields(row[key]);
    }
    return value;
  }
  return value;
}

/**
 * Finding kinds the correction retires, as values rather than keys.
 *
 * "Runs that find nothing" was counted by comparing Cowork's answer with the
 * files it produced, so it cannot be found any more. Stored rows from before
 * the correction stay in the database until the approved cleanup runs, and they
 * must not be drawn, counted into a total, or counted towards the number of
 * people with something to look at.
 */
export const RETIRED_FINDING_KINDS: readonly string[] = ["empty_runs"];

/** The findings this build may report on, legacy rows dropped. */
export function reportableFindings(rows: FindingRow[]): FindingRow[] {
  return rows.filter((f) => !RETIRED_FINDING_KINDS.includes(f.kind as string));
}
