import { useReportState } from "../filters/FiltersContext";
import { Link } from "react-router-dom";
import type { AnalysisReport, Lever } from "../api/types";
import { LEVER_LABEL, LEVER_HINT, frameworkVersions } from "../lib/analysis";
import { examples, previousCount, rankOpportunities } from "../lib/coachingOpportunities";
import { countShare, num1 } from "../lib/format";

const muted = "text-sm text-slate-600 dark:text-slate-300";
const accent = "text-brand-700 dark:text-brand-300";
const tint = "bg-brand-50 dark:bg-brand-900/30";
const rule = "border-slate-200 dark:border-slate-700";

export default function CoachingOpportunities({ report, previous, scope }: {
  report: AnalysisReport;
  previous: AnalysisReport | null;
  scope: string;
}) {
  const [selection, select] = useReportState<Lever | null>("coachingLever", null);
  const rows = rankOpportunities(report);
  const active = rows.find(row => row.lever === selection) ?? rows[0];
  const framework = frameworkVersions(report);
  if (!active) return (
    <div className="card p-5" role="status">
      <h2 className="font-semibold">Coaching opportunities</h2>
      <p className={`mt-2 ${muted}`}>{report.scored
        ? `No weakest instruction was identified across ${report.scored.toLocaleString()} scored briefs.`
        : "No scored briefs in this selection. Conversations can be classified without receiving a score."}</p>
    </div>
  );
  const { lever, weakest, average } = active;
  const example = examples[lever];
  const prior = previousCount(report, previous, lever);
  return (
    <div className="grid gap-5 lg:grid-cols-[minmax(18rem,3fr)_minmax(0,5fr)]">
      <section className="card flex flex-col py-5">
        <div className="px-5">
          <h2 className="text-lg font-bold">Coaching opportunities</h2>
          <p className={`mt-2 ${muted}`}>{scope} · {report.scored.toLocaleString()} scored briefs</p>
          {framework && <p className={`mt-1 ${muted}`}>{framework.mixed
            ? `Mixed versions: ${framework.phrase}. Scores are not comparable.`
            : `Framework ${framework.phrase}`}</p>}
          <div className={`mb-2 mt-6 flex justify-between gap-2 font-medium ${muted}`}>
            <span>Weakest instruction</span><span>Briefs</span>
          </div>
        </div>
        {rows.map(row => (
          <button key={row.lever} type="button" aria-pressed={row === active}
            aria-controls="coaching-evidence" onClick={() => select(row.lever)}
            className={`border-l-4 py-4 pl-4 pr-5 text-left focus-visible:outline-offset-[-3px] ${
              row === active ? `border-brand-600 ${tint}` : "border-transparent hover:bg-slate-50 dark:hover:bg-slate-800"
            }`}>
            <span className="flex flex-wrap items-baseline justify-between gap-2 font-semibold">
              <span className={row === active ? accent : ""}>{LEVER_LABEL[row.lever]}</span>
              <span className="text-sm tabular-nums">{row.weakest.toLocaleString()} · {countShare(row.weakest, report.scored)}</span>
            </span>
            <span aria-hidden className="mt-2 block h-2.5 rounded-full bg-slate-200 dark:bg-slate-700">
              <span className="block h-full rounded-full bg-brand-600 dark:bg-brand-400" style={{ width: `${row.percent}%` }} />
            </span>
          </button>
        ))}
        <p className={`px-5 py-5 ${muted}`}>
          Each scored brief counts at most once. Weakest doesn’t mean missing. Deliverable, guardrails and done criteria apply only to Cowork.
        </p>
        <div className={`mx-5 mt-auto rounded-lg p-4 ${tint} ${muted}`}>
          <h3 className={`mb-1 font-semibold ${accent}`}>Scoring coverage</h3>
          <p>{report.analysed.toLocaleString()} conversations analysed · {report.scored.toLocaleString()} typed briefs scored.
            Unscored conversations don’t count as poor briefs.</p>
          {!report.coverage.complete && <a href="#analysis-coverage" className={`mt-2 inline-block font-medium ${accent}`}>View coverage limits →</a>}
        </div>
      </section>
      <section id="coaching-evidence" aria-live="polite" className="card flex flex-col gap-5 p-5 lg:p-6">
        <div className={`border-b pb-4 ${rule}`}>
          <h2 className="text-lg font-bold">{LEVER_LABEL[lever]}</h2>
          <p className={`mt-2 ${muted}`}>Weakest in {weakest.toLocaleString()} of {report.scored.toLocaleString()} scored briefs · {countShare(weakest, report.scored)}
            {previous && prior != null && ` vs ${countShare(prior, previous.scored)} previously (${previous.scored.toLocaleString()} scored${previous.coverage.complete ? "" : ", partial coverage"})`}
          </p>
        </div>
        <h3 className="text-xl font-bold">{example.title}</h3>
        <p className={`font-medium ${muted}`}>Illustrative example　/　{example.scenario}</p>
        <div className="rounded-lg bg-slate-50 p-4 dark:bg-slate-800">
          <h4 className={`mb-2 font-bold ${muted}`}>Before</h4>
          <p>{example.before}</p>
        </div>
        <div className={`rounded-lg p-4 ${tint}`}>
          <h4 className={`mb-2 font-bold ${accent}`}>Try this instead</h4>
          <p className="leading-relaxed">{example.after}</p>
        </div>
        <div>
          <h3 className="mb-2 text-lg font-bold">How to tell if it helped</h3>
          <dl className="text-sm">
            {[
              ["Prompt signal", "Average rating where applicable", `${num1(average)}/3`],
              ["Work outcome", "Accepted without edits", "Not measured"],
              ["Time benefit", "Minutes saved", "Not measured"],
            ].map(([name, description, value]) => (
              <div key={name} className={`grid grid-cols-[1fr_auto] gap-2 border-t py-3 sm:grid-cols-[1fr_2fr_auto] ${rule}`}>
                <dt className={`font-medium ${muted}`}>{name}</dt>
                <dd className="col-span-2 row-start-2 sm:col-span-1 sm:row-auto">{description}</dd>
                <dd className="font-semibold">{value}</dd>
              </div>
            ))}
          </dl>
        </div>
        <div className="mt-auto flex flex-wrap items-start justify-between gap-4">
          <details className="flex-1">
            <summary className="btn-primary w-fit cursor-pointer">View coaching guide →</summary>
            <p className={`mt-3 ${muted}`}>{LEVER_HINT[lever]}. Ask a colleague to try both versions on the same material.
              Compare the edits needed and record the time spent checking each answer.</p>
          </details>
          <Link className={`py-2 text-sm font-semibold hover:underline ${accent}`} to="/about#methodology">Scoring method ›</Link>
        </div>
      </section>
    </div>
  );
}
