/** What a run's outcome is called on screen — shape plus word, never colour alone.
 *
 * One map, in one file, because three screens show a run's outcome: Run history's
 * Status column, Admin overview's "Latest runs" table, and About's "Last run
 * status". Each used to keep its own copy, and the copies drifted — a status the
 * back end had added reached one screen and not the others. Admin overview was
 * the bad one: an outcome it did not recognise fell through to the branch meant
 * for "this job has not run", so a collection that finished fourteen minutes ago
 * was reported as "Not in the last 30 days", directly beside its own start time.
 *
 * The words here are the ones ``JOB_STATUS_STATE`` in ``api/metrics.py`` emits.
 * A test asserts the two lists still match, so adding an outcome to the back end
 * without adding it here fails the build rather than quietly reaching one screen.
 */
export interface RunState {
  /** A glyph, so the outcome is readable without relying on the colour. */
  mark: string;
  word: string;
  /** Tailwind classes. Decoration only — never the thing that carries meaning. */
  tone: string;
}

const NEUTRAL = "text-slate-500 dark:text-slate-400";

export const RUN_STATE: Record<string, RunState> = {
  succeeded: {
    mark: "●",
    word: "Succeeded",
    tone: "text-emerald-700 dark:text-emerald-400",
  },
  running: {
    mark: "◐",
    word: "In progress",
    tone: "text-brand-600 dark:text-brand-400",
  },
  // Not a failure. The run did its work and stopped sending because the Azure
  // OpenAI deployment is rate limited or out of quota; what it did not get to is
  // owed, not lost, and the next run picks it up newest first. A half circle
  // rather than a cross, so nobody goes hunting for a fault.
  throttled: {
    mark: "◐",
    word: "Waiting for quota",
    tone: "text-amber-700 dark:text-amber-400",
  },
  // Also not a failure, and also not a success. The run finished and stored what
  // it could, and part of what it asked for was refused — one Azure subscription
  // of several, say. A tick here would hide a figure that is quietly short; a
  // cross would send somebody hunting for a collection that mostly worked. Open
  // the run in Run history to see which part was refused.
  partial: {
    mark: "◐",
    word: "Partly done",
    tone: "text-amber-700 dark:text-amber-400",
  },
  failed: { mark: "○", word: "Failed", tone: "text-red-700 dark:text-red-400" },
  cancelled: { mark: "○", word: "Cancelled", tone: NEUTRAL },
};

/**
 * How to say a run's outcome, including one this build has never heard of.
 *
 * Returns null only when there is no run to describe. An outcome added to the
 * back end after this bundle was built still gets its own word rather than
 * nothing — the raw word is a poor label, but it is true, and a screen saying
 * something true about a run that exists beats a screen denying the run.
 */
export function runState(status: string | null | undefined): RunState | null {
  if (!status) return null;
  const known = RUN_STATE[status];
  if (known) return known;
  const words = status.replace(/[_-]+/g, " ").trim();
  return {
    mark: "◐",
    word: words.charAt(0).toUpperCase() + words.slice(1),
    tone: NEUTRAL,
  };
}
