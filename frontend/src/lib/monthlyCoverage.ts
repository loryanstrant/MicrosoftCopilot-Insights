import type { UsageReport } from "../api/types";

export type MonthCoverage = UsageReport["monthly_coverage"][number];

const people = (n: number) => `${n.toLocaleString()} ${n === 1 ? "person" : "people"}`;

/** Missing evidence is unknown, never silently complete. No arithmetic here.
 *
 * A month is Partial if **anybody** in the population lacks a completed read
 * covering all of it, and the commonest cause by far is somebody who got a
 * licence part-way through the month: there was nothing to read before they
 * had one, so nothing is actually wrong with the month's figures. The reader
 * cannot tell that apart from a month where collection genuinely failed for
 * everybody, and a bare "Partial" makes the two look identical — on a tenant
 * that hires anybody, every recent month would carry the same warning and the
 * warning would stop meaning anything. So the label carries how many of the
 * population it is. One person out of a thousand reads as one person out of a
 * thousand; a thousand out of a thousand still reads as alarming.
 *
 * It is not clamped to a licence start date, because no licence start date is
 * recorded — ``licensed_users.captured_at`` is when the current snapshot was
 * taken, not when the person got the licence. Inferring one from first
 * activity would be inventing it.
 */
export function monthCoverageLabel(row?: MonthCoverage): string {
  if (!row || row.state === "unverified") return "○ Unverified";
  if (row.state === "partial") return `◐ Partial: ${people(row.partial)}`;
  if (row.selection_partial) return "◐ Selected days";
  return "● Read in full";
}

/** The same counts as whole sentences, for the tooltip. Never extrapolated. */
export function monthCoverageNotes(row?: MonthCoverage): string[] {
  if (!row) return [];
  const notes: string[] = [];
  if (row.partial > 0) {
    notes.push(
      `◐ ${row.partial.toLocaleString()} of ${people(row.people)} in this population do not have ` +
        `a completed read covering the whole of this month, so this month may under-count them. ` +
        `Somebody who got a Copilot licence part-way through the month counts here too.`,
    );
  }
  if (row.unverified > 0) {
    notes.push(`○ Coverage not verified for ${people(row.unverified)} in this population.`);
  }
  return notes;
}

/** No stored conversations is verified zero only after a complete selected read.
 * Partial/unverified evidence never turns an empty month into measured zero.
 */
export function emptyMonthLabel(conversations: number, row?: MonthCoverage): string {
  if (conversations > 0) return "";
  return row?.state === "complete" ? "0 conversations" : "Activity unknown";
}

/** True when some of the month genuinely was not read — either collection is
 * short for somebody in the population, or the selected dates stop inside the
 * month. It used to decide whether to draw stripes across the month's bar;
 * the bars are solid now, so it decides which months get named in the note
 * under the chart instead. The month's own mark and words sit under the axis
 * either way. */
export function partlyReadMonth(row?: MonthCoverage): boolean {
  return row?.state === "partial" || row?.selection_partial === true;
}
