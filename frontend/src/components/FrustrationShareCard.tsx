import { useEffect, useState } from "react";
import InfoTip from "./InfoTip";
import { fetchExecFrustration, type ExecFrustrationReport } from "../api/frustration";
import { filterDeps, metricsQuery, useFilters } from "../filters/FiltersContext";
import {
  findingCoverage,
  peopleFrustrationShare,
  execFrustrationSelection,
  execWithheldReason,
  frustrationDenominator,
  frustrationShare,
} from "../lib/frustration";

/**
 * How often people showed frustration with Copilot, for the executive view.
 *
 * Counts only, and nobody named: no person, no department and no example.
 * The person slicers are dropped from the request rather than honoured —
 * a figure cut down to one person is that person's figure, whatever it is
 * called — and anything covering fewer than the minimum group size is
 * withheld entirely (``docs/specs/frustrated-prompts.md``).
 *
 * It loads itself, so a failure here leaves the rest of Adoption alone.
 */
export default function FrustrationShareCard() {
  const filters = useFilters();
  const [retry, setRetry] = useState(0);
  // Kept with the request it answered, so a figure from the dates you were
  // looking at a moment ago can never sit under the dates you have just
  // chosen. A changed selection reads as loading until its own answer lands.
  const [result, setResult] = useState<{ key: string; data: ExecFrustrationReport | null } | null>(
    null,
  );

  const query = metricsQuery(execFrustrationSelection(filters));
  const key = `${retry}:${query}`;
  const report = result?.key === key ? result.data : undefined;
  const failed = result?.key === key && result.data === null;

  useEffect(() => {
    const controller = new AbortController();
    let active = true;
    (async () => {
      try {
        const data = await fetchExecFrustration(query, controller.signal);
        if (active) setResult({ key, data });
      } catch {
        if (controller.signal.aborted) return;
        if (active) setResult({ key, data: null });
      }
    })();
    return () => {
      active = false;
      controller.abort();
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [filterDeps(execFrustrationSelection(filters)), retry]);

  const withheld = report ? execWithheldReason(report) : null;
  const summary = report?.summary ?? null;
  const share = frustrationShare(summary);
  const peopleShare = peopleFrustrationShare(summary);

  return (
    <div className="card p-5">
      <h3 className="text-sm font-semibold text-slate-700 dark:text-slate-200">
        Frustration with Copilot
        <InfoTip label="About frustration with Copilot">
          The share of prompts where somebody made their frustration with Copilot plain, as a
          percentage of the prompts whose frustration could be judged. Counts every Copilot app, not
          only Cowork. Nobody is named, and no figure is shown for a group small enough that
          somebody could be picked out of it.
        </InfoTip>
      </h3>
      {/* The scope is said in the card, not left to the page: everything else
          on Adoption counts Cowork tasks, and a reader who assumed the same
          here would be reading a different question's answer. */}
      <p className="mt-0.5 text-xs text-slate-600 dark:text-slate-300">
        Every Copilot app — chat, the Office apps and Cowork — not Cowork alone, unlike the rest of
        this page. Dates and task type follow your selection; test activity stays excluded. A choice of
        person, department, manager, country or app does not change it.
      </p>

      {failed ? (
        <div className="mt-4 flex items-center gap-3 text-sm" role="alert">
          <span>
            <span aria-hidden>○ </span>
            This figure did not load.
          </span>
          <button
            type="button"
            className="btn-secondary px-3 py-1 text-xs"
            onClick={() => setRetry((n) => n + 1)}
          >
            Try again
          </button>
        </div>
      ) : report === undefined ? (
        <p className="muted mt-4 text-sm" role="status">
          <span aria-hidden>◐ </span>
          Loading…
        </p>
      ) : withheld ? (
        <p className="mt-4 text-sm text-slate-500 dark:text-slate-400">
          <span aria-hidden>◐ </span>
          {withheld}
        </p>
      ) : (
        <div className="mt-4 space-y-3">
          <div className="grid gap-6 sm:grid-cols-2">
            <div>
              <h4 className="text-sm font-medium text-slate-700 dark:text-slate-200">Prompts showing frustration</h4>
              <div className="mt-1 text-3xl font-bold tabular-nums">{share ?? "Unavailable"}</div>
              <p className="mt-1 text-xs text-slate-600 dark:text-slate-300">
                {share ? frustrationDenominator(summary!) : "No prompts could be judged on frustration. This is not 0%."}
              </p>
            </div>
            <div>
              <h4 className="text-sm font-medium text-slate-700 dark:text-slate-200">People with a frustrated prompt</h4>
              <div className="mt-1 text-3xl font-bold tabular-nums">{peopleShare ?? "Unavailable"}</div>
              <p className="mt-1 text-xs text-slate-600 dark:text-slate-300">
                {peopleShare ? `${summary!.people_with_frustration.toLocaleString()} of ${summary!.people_assessable.toLocaleString()} people with assessable prompts; each person counted once` : "No people have assessable prompts in this selection. This is not 0%."}
              </p>
            </div>
          </div>
          <p className="text-xs text-slate-600 dark:text-slate-300">{findingCoverage(summary!)}</p>
        </div>
      )}
    </div>
  );
}
