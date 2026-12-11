import { useEffect, useState } from "react";
import { api } from "../api/client";
import type { FrustrationStatus } from "../api/frustration";
import KpiCard from "./KpiCard";

export default function FrustrationStatusCard() {
  const [data, setData] = useState<FrustrationStatus | null>(null);
  const [failed, setFailed] = useState(false);
  const [retry, setRetry] = useState(0);
  useEffect(() => {
    const controller = new AbortController();
    setData(null);
    setFailed(false);
    api<FrustrationStatus>("/admin/frustration-status", { signal: controller.signal })
      .then((result) => { if (!controller.signal.aborted) setData(result); })
      .catch(() => { if (!controller.signal.aborted) setFailed(true); });
    return () => controller.abort();
  }, [retry]);

  return (
    <section className="card space-y-4 p-6" aria-labelledby="frustration-status-title">
      <div>
        <h2 id="frustration-status-title" className="text-sm font-semibold text-slate-700 dark:text-slate-200">Frustration analysis status</h2>
        <p className="mt-1 text-xs text-slate-600 dark:text-slate-300">All retained dates and Copilot apps, excluding test activity. Processing information only; no sentiment findings or prompt wording.</p>
      </div>
      {failed ? (
        <div className="flex items-center gap-3 text-sm" role="alert">
          <span>○ Analysis status did not load.</span>
          <button type="button" className="btn-secondary" onClick={() => setRetry((n) => n + 1)}>Try again</button>
        </div>
      ) : !data ? (
        <p className="muted text-sm" role="status">◐ Loading analysis status...</p>
      ) : (
        <>
          <div className="grid gap-4 lg:grid-cols-4">
            <KpiCard label="Prompts processed" value={`${data.processed.toLocaleString()} / ${data.eligible.toLocaleString()}`} hint="Current completed assessments, including refusals" />
            <KpiCard label="Waiting for analysis" value={data.waiting.toLocaleString()} hint="Missing, stale or failed assessments" />
            <KpiCard label="Missing wording" value={data.missing_wording.toLocaleString()} hint="Cannot be analysed; not waiting" />
            <KpiCard label="Failed assessments" value={data.failed.toLocaleString()} hint="Already included in waiting" />
          </div>
          {data.eligible === 0 && <p className="muted text-sm">No eligible prompts are held. These counts fill in after collection.</p>}
          <p className="text-xs text-slate-600 dark:text-slate-300">Processed does not mean both frustration and corrective instructions could be judged. The gap counts below are not waiting for analysis. Missing wording and unsupported languages are not queued. Each finding has its own gap count; the columns overlap and must not be added together.</p>
          <table className="w-full text-sm">
            <caption className="sr-only">Why a finding could not be judged</caption>
            <thead><tr className="text-left text-xs text-slate-500 dark:text-slate-400">
              <th className="py-2 font-medium">Assessment gap</th>
              <th className="py-2 text-right font-medium">Frustration</th>
              <th className="py-2 text-right font-medium">Corrective instructions</th>
            </tr></thead>
            <tbody>
              {data.gaps.map((gap) => <tr key={gap.reason} className="border-t border-slate-100 dark:border-slate-700">
                <td className="py-2">{gap.label}</td>
                <td className="py-2 text-right tabular-nums">{gap.frustration.toLocaleString()}</td>
                <td className="py-2 text-right tabular-nums">{gap.correction.toLocaleString()}</td>
              </tr>)}
              <tr className="border-t border-slate-200 font-semibold dark:border-slate-600">
                <td className="py-2">Not assessable</td>
                <td className="py-2 text-right tabular-nums">{data.frustration_not_assessable.toLocaleString()}</td>
                <td className="py-2 text-right tabular-nums">{data.correction_not_assessable.toLocaleString()}</td>
              </tr>
            </tbody>
          </table>
        </>
      )}
    </section>
  );
}
