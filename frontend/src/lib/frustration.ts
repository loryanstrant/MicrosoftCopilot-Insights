import type { FilterState } from "../filters/FiltersContext";
import type {
  ExecFrustrationReport,
  FrustrationFinding,
  FrustrationFindingFilter,
  FrustrationRow,
  FrustrationSummary,
} from "../api/frustration";
export const DEFAULT_FINDING: FrustrationFindingFilter = "frustration";

/**
 * The wording and the arithmetic behind the frustrated-prompt surfaces, kept
 * out of the components so both the rules and the sentences are testable.
 * Contract: docs/specs/frustrated-prompts.md.
 */

/** What the reader may choose to list. The counts above the list always
 *  describe the whole selection, whichever of these is chosen. */
export const FINDING_FILTERS: { value: FrustrationFindingFilter; label: string }[] = [
  // "All prompts", not "All checked prompts": this choice lists everything in
  // the selection, prompts still waiting to be assessed included.
  { value: "all", label: "All prompts" },
  { value: "frustration", label: "Frustration only" },
  { value: "correction", label: "Corrective instructions only" },
  { value: "not_assessable", label: "Not assessable only" },
];

export function frustrationActiveCount(finding: FrustrationFindingFilter, search: string): number {
  return (finding === DEFAULT_FINDING ? 0 : 1) + (search ? 1 : 0);
}

export function isFindingFilter(value: string): value is FrustrationFindingFilter {
  return FINDING_FILTERS.some((f) => f.value === value);
}

/** One line of the Assessment cell. `mark` carries the shape, because the
 *  reader is colour-blind and colour alone says nothing (docs/ui-standard.md). */
export interface AssessmentLine {
  mark: string;
  text: string;
  /** "finding" — the label is present. "gap" — nothing could be judged, or
   *  nothing has been judged yet. "none" — assessed, and neither applies. */
  tone: "finding" | "gap" | "none";
}

const DIMENSIONS: { key: "frustration" | "correction"; found: string; name: string }[] = [
  { key: "frustration", found: "Frustration", name: "Frustration" },
  { key: "correction", found: "Corrective instruction", name: "Correction" },
];

/**
 * What one row says, as words rather than codes. A prompt can carry both
 * labels, so this returns a line per dimension that has something to report
 * and a single "no findings" line when neither does.
 */
export function assessmentLines(row: {
  frustration: FrustrationFinding;
  correction: FrustrationFinding;
}): AssessmentLine[] {
  const lines: AssessmentLine[] = [];
  for (const d of DIMENSIONS) {
    const finding = row[d.key];
    if (finding === "present") lines.push({ mark: "▲", text: d.found, tone: "finding" });
    else if (finding === "not_assessable") {
      lines.push({ mark: "◐", text: `${d.name}: not assessable`, tone: "gap" });
    } else if (finding === "pending") {
      lines.push({ mark: "◇", text: `${d.name}: not checked yet`, tone: "gap" });
    }
  }
  if (lines.length === 0) lines.push({ mark: "○", text: "No findings", tone: "none" });
  return lines;
}

/**
 * A row's key for React.
 *
 * Both halves are needed: a message id is unique within its conversation and a
 * conversation holds several prompts, so neither identifier is unique on its
 * own across a list drawn from many conversations. Two rows sharing a key makes
 * React reuse the wrong one.
 */
export function frustrationRowKey(row: { conversation_id: string; message_id: string }): string {
  return `${row.conversation_id}:${row.message_id}`;
}

/** A row's sort key, so the Assessment column orders findings before gaps
 *  before clean prompts rather than ordering raw codes alphabetically. */
export function assessmentRank(row: {
  frustration: FrustrationFinding;
  correction: FrustrationFinding;
}): number {
  const present = (row.frustration === "present" ? 2 : 0) + (row.correction === "present" ? 1 : 0);
  if (present) return 10 + present;
  const gap = row.frustration === "not_assessable" || row.correction === "not_assessable"
    || row.frustration === "pending" || row.correction === "pending";
  return gap ? 1 : 0;
}

/**
 * What the search box may match: the person, the app and the finding words.
 *
 * Never the prompt or the reply. Reading what somebody typed belongs to the
 * prompt reader role and this page does not request it, so searching it here
 * would be a way around that (docs/specs/access-model.md).
 */
export function frustrationSearchText(row: FrustrationRow, appLabel: string): string {
  const words = assessmentLines(row).map((l) => l.text);
  return [row.user_name ?? "", appLabel, ...words].join(" ").toLowerCase();
}

export function matchesFrustrationSearch(
  row: FrustrationRow,
  appLabel: string,
  term: string,
): boolean {
  const needle = term.trim().toLowerCase();
  if (!needle) return true;
  return frustrationSearchText(row, appLabel).includes(needle);
}

/**
 * The frustration share, as a percentage of the prompts that could be judged.
 *
 * Null means unavailable — nothing assessable was found — which is not the
 * same as 0% and must never be shown as one.
 */
export function frustrationShare(summary: Pick<FrustrationSummary, "percentage" | "frustration_assessable"> | null): string | null {
  if (!summary || summary.percentage == null || summary.frustration_assessable <= 0) return null;
  return `${summary.percentage.toFixed(1)}%`;
}

/** The denominator, said out loud, because a percentage of four prompts and a
 *  percentage of four thousand are not the same claim. */
export function frustrationDenominator(summary: Pick<FrustrationSummary, "frustration" | "frustration_assessable">): string {
  const n = summary.frustration_assessable;
  return `${summary.frustration.toLocaleString()} of ${n.toLocaleString()} prompt${
    n === 1 ? "" : "s"
  } that could be judged`;
}

/**
 * What the figures do not cover. Each sentence is only added when it is true
 * of this selection, so the note never pads itself out with reassurance.
 *
 * "Not assessable" is recorded for each finding separately, so it does not
 * mean the prompt was left out of the percentage: a prompt where frustration
 * was judged and the correction was not still counts in the frustration
 * figures. What is left out of the percentage is counted on its own, from the
 * prompts that could be judged on frustration.
 */
export function coverageNotes(summary: FrustrationSummary): string[] {
  const notes: string[] = [];
  const unchecked = Math.max(0, summary.eligible - summary.checked);
  if (unchecked > 0) {
    notes.push(
      `${unchecked.toLocaleString()} of ${summary.eligible.toLocaleString()} prompts in this selection have not been assessed, so a finding may be missing rather than absent.`,
    );
  }
  if (summary.pending > 0) {
    notes.push(
      `${summary.pending.toLocaleString()} are waiting to be assessed. Waiting is not the same as nothing found, so they are left out of the counts.`,
    );
  }
  if (summary.not_assessable > 0) {
    notes.push(
      `${summary.not_assessable.toLocaleString()} prompts had at least one finding that could not be judged — the wording or the conversation around it was not enough to tell. Each finding is judged on its own, so a prompt can be judged on frustration and not on corrections.`,
    );
  }
  const outside = Math.max(0, summary.eligible - summary.frustration_assessable);
  if (outside > 0) {
    notes.push(
      `${outside.toLocaleString()} of ${summary.eligible.toLocaleString()} prompts are outside the frustration percentage — not assessed, still waiting, or with no frustration judgement possible. It is worked out from the ${summary.frustration_assessable.toLocaleString()} that could be judged on frustration.`,
    );
  }
  notes.push(
    "A prompt can carry both findings, so the two finding counts overlap and must not be added together.",
  );
  return notes;
}

/**
 * How much of the selection has been assessed, in words, for the figure that
 * reads "checked / eligible".
 *
 * No prompt is ever claimed as assessed on the strength of nothing pending:
 * a prompt with no stored text, or in a language the assessment has not been
 * checked in, is never assessed and never pending either, so "nothing is
 * waiting" and "everything was checked" are two different claims.
 */
export function checkedNote(summary: FrustrationSummary, scope: "selection" | "yours"): string {
  const unchecked = Math.max(0, summary.eligible - summary.checked);
  if (summary.pending > 0 && unchecked > 0) {
    return `◐ ${summary.pending.toLocaleString()} waiting, ${unchecked.toLocaleString()} not assessed`;
  }
  if (summary.pending > 0) return `◐ ${summary.pending.toLocaleString()} waiting to be assessed`;
  if (unchecked > 0) return `◐ ${unchecked.toLocaleString()} not assessed`;
  return scope === "yours" ? "All of your prompts in this period" : "Every prompt in this selection";
}

/** The sentence under the list when the selection holds more rows than the
 *  API returned. The counts above it are unaffected: they describe the whole
 *  selection, whichever findings the list is cut down to. */
export function listedRowsNote(shown: number, total: number): string | null {
  if (total <= shown) return null;
  return `Listing the newest ${shown.toLocaleString()} of ${total.toLocaleString()} prompts. Narrow the dates to reach older ones. The counts above cover the whole selection, whichever findings you choose to list.`;
}

/**
 * Why your own list has nothing in it, when the figures above it might.
 *
 * Only prompts with a finding are listed, and only the newest of them, so an
 * empty list is not the same claim as "nothing was found": the counts can say
 * otherwise, and saying "none found" over a count of twelve would be false.
 */
export function ownFindingsEmptyReason(
  summary: FrustrationSummary,
  total: number,
): string | null {
  if (summary.checked === 0) {
    return "None of your prompts have been assessed yet. This fills in after the next collection.";
  }
  if (total > 0 || summary.frustration > 0 || summary.correction > 0) {
    return "Your findings are counted above but none could be listed here. Your conversations below has the full list.";
  }
  return "No frustration and no corrective instruction were found in your prompts.";
}

/**
 * The selection the executive aggregate is allowed to use: the dates, the
 * kinds and the test-activity switch, and nothing that picks out a person or
 * a group of people.
 *
 * The apps are dropped too. This figure is about every Copilot app, while the
 * rest of the adoption page is about Cowork, so carrying an app choice into it
 * would quietly answer a different question (docs/specs/frustrated-prompts.md).
 */
export function execFrustrationSelection(f: FilterState): FilterState {
  return {
    ...f,
    users: [],
    departments: [],
    managers: [],
    countries: [],
    apps: [],
  };
}

/** Why no figures are shown, when none are. Null means there are figures. */
export function execWithheldReason(report: ExecFrustrationReport): string | null {
  if (report.withheld || !report.summary) {
    return `Withheld: this selection covers fewer than ${report.min_group} people. Figures appear once the group is large enough that nobody can be picked out of it.`;
  }
  return null;
}

/** Coverage needed to interpret findings, without operational processing status. */
export function findingCoverage(summary: Pick<FrustrationSummary, "frustration_assessable" | "correction_assessable">): string {
  return `Frustration could be judged on ${summary.frustration_assessable.toLocaleString()} prompts; corrective instructions on ${summary.correction_assessable.toLocaleString()}. Each finding is judged separately. A prompt can carry both; do not add the counts together.`;
}

export function peopleFrustrationShare(summary: Pick<FrustrationSummary, "people_percentage" | "people_assessable"> | null): string | null {
  if (!summary || summary.people_percentage == null || summary.people_assessable <= 0) return null;
  return `${summary.people_percentage.toFixed(1)}%`;
}
