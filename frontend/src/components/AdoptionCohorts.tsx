import { useEffect, useState } from "react";
import { api } from "../api/client";
import { bands, comparisonNote, ranked, type Counts, type Department } from "../lib/adoptionCohorts";
import { countShare, fmtDate } from "../lib/format";

const unavailable = {
  short_range: "Choose at least 28 consecutive days to see four weeks of use.",
  no_activity: "No matching activity for current licence holders. Choose an end date to set the window.",
  no_snapshot: "No licence assignments are available for this report.",
  missing_history: "No complete licence snapshot for this end date. History starts with the first successful refresh and covers up to 90 days.",
  empty_snapshot: "The completed licence refresh found no assignments on this date.",
  withheld: "The group is too small to show safely.",
};

interface Report {
  date_from: string | null;
  date_to: string | null;
  basis: "prompts" | "conversations";
  total: Counts | null;
  departments: Department[];
  min_group: number;
  snapshot_date: string | null;
  transition_reason?: string;
  transitions: {
    comparable: number;
    newly_activated: number;
    lapsing: number;
    date_from: string;
    date_to: string;
  } | null;
  reason?: keyof typeof unavailable;
}

const number = (n: number) => n.toLocaleString();
const share = (row: Counts) => countShare(row.regular, row.active);

export default function AdoptionCohorts({ query, scope }: { query: string; scope: string }) {
  const [report, setReport] = useState<Report>();
  const [error, setError] = useState(false);
  const [attempt, retry] = useState(0);
  const [preview, setPreview] = useState<number | null>(0);
  const [focus, setFocus] = useState<number | null>(null);
  const params = new URLSearchParams(query);
  params.set("scope", scope);
  const path = `/metrics/exec/adoption/cohorts?${params}`;

  useEffect(() => {
    const controller = new AbortController();
    api<Report>(path, { signal: controller.signal })
      .then(data => { if (!controller.signal.aborted) setReport(data); })
      .catch(() => { if (!controller.signal.aborted) setError(true); });
    return () => controller.abort();
  }, [path, attempt]);

  if (error) return <p role="alert">Adoption didn’t load. <button className="btn-secondary"
    onClick={() => { setError(false); retry(n => n + 1); }}>Try again</button></p>;
  if (!report) return <p role="status">Loading four weeks of use…</p>;
  if (!report.total) return <p role="status" className="card p-5">{report.reason && unavailable[report.reason]}</p>;

  const rows = ranked(report.departments);
  const selected = preview === null ? null : rows[preview];
  const summary = focus === null ? report.total : rows[focus];
  const product = scope === "cowork" ? "Cowork" : "Copilot";
  const groups = bands(summary);
  const change = report.transitions;
  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <p aria-live="polite" className="text-base">
          {number(summary.active)} {summary.active === 1 ? "person" : "people"} used {product}.
          {" "}{number(groups[1].count)} used it in only one or two weeks.
        </p>
        <select className="input max-w-full sm:w-auto" aria-label="Department for four-week summary"
          value={focus ?? ""} onChange={e => {
            const index = e.target.value === "" ? null : Number(e.target.value);
            setFocus(index);
            setPreview(index ?? 0);
          }}>
          <option value="">All departments</option>
          {rows.map((row, i) => <option key={i} value={i}>{row.department}</option>)}
        </select>
      </div>
      <section className="card space-y-3 p-5">
        <div className="flex flex-wrap items-baseline justify-between gap-2">
          <h2 className="text-lg font-bold">How often did people come back?</h2>
          <span className="text-sm">{fmtDate(report.date_from)} – {fmtDate(report.date_to)} UTC</span>
        </div>
        <p className="muted text-sm">{number(summary.assigned)} assigned · {countShare(summary.active, summary.assigned)} active.
          {" "}{report.snapshot_date
            ? `Assignments and departments observed on ${fmtDate(report.snapshot_date)}, not necessarily throughout the period.`
            : "Current assignments and departments only, not a historical snapshot."}
          {" "}Regular means use in three or four of the four seven-day blocks.
          {" "}Based on recorded {report.basis === "prompts" ? "prompts" : "conversation starts"}; collection gaps can understate use.</p>
        <div className="flex h-4 gap-1" aria-hidden>
          {groups.filter(g => g.count).map(g => <div key={g.label} className={`rounded ${g.colour}`}
            style={{ flex: g.count }} />)}
        </div>
        <div className="flex flex-wrap gap-4">
          {groups.map(g => <div key={g.label} className="flex min-w-fit items-center gap-2" style={{ flexGrow: g.count }}>
            <span className={`h-3 w-3 rounded-sm ${g.colour}`} />
            <strong className="text-xl tabular-nums">{number(g.count)}</strong>
            <span className="muted text-sm">{g.label}</span>
          </div>)}
        </div>
      </section>
      {focus === null && <section className="card space-y-2 p-5">
        <h2 className="text-lg font-bold">What changed across the organisation?</h2>
        {change ? <>
          <p className="muted text-sm">Compared with {fmtDate(change.date_from)} – {fmtDate(change.date_to)} UTC.
            {" "}{number(change.comparable)} people held a licence on both end dates and had uninterrupted History reads.</p>
          <p><strong>{number(change.newly_activated)} newly activated</strong> · First recorded use of {product} in this window
            under these filters, not necessarily first ever.</p>
          <p><strong>{number(change.lapsing)} lapsing</strong> · Regular in the previous 28 days but active in fewer than three weeks now.</p>
        </> : <p className="muted text-sm">{comparisonNote(report.transition_reason)}</p>}
      </section>}
      <div className={`grid min-w-0 gap-5 ${selected ? "xl:grid-cols-[minmax(0,1.75fr)_minmax(0,1fr)]" : ""}`}>
        <section className="card min-w-0 overflow-hidden">
          <div className="space-y-1 p-5">
            <h2 className="text-lg font-bold">Departments</h2>
            <p className="muted text-sm">Regular users (3–4 weeks) as a share of active users, lowest first.</p>
          </div>
          <div className="overflow-x-auto">
            <table className="w-full text-right text-sm tabular-nums">
              <thead className="bg-slate-100 text-xs dark:bg-slate-900">
                <tr><th className="p-3 text-left">Department</th><th className="p-2">Assigned</th>
                  <th className="p-2">Active</th><th aria-sort="ascending" className="p-2">Regular / active ↑</th>
                  <th className="p-3">Regular</th></tr>
              </thead>
              <tbody>{rows.map((row, i) => focus !== null && focus !== i ? null : (
                <tr key={i} onClick={() => setPreview(i)}
                  className={`cursor-pointer border-b dark:border-slate-700 ${preview === i
                    ? "bg-brand-100 dark:bg-brand-900/60" : "hover:bg-slate-100 dark:hover:bg-slate-700"}`}>
                  <th className="text-left"><button type="button" aria-pressed={preview === i}
                    className="w-full p-3 text-left text-brand-700 dark:text-brand-300">{row.department}</button></th>
                  <td className="p-2">{number(row.assigned)}</td><td className="p-2">{number(row.active)}</td>
                  <td className="p-2"><div className="flex items-center justify-end gap-3">
                    {row.active > 0 && <span className="h-2.5 min-w-12 flex-1 rounded-full bg-slate-200 dark:bg-slate-700">
                      <span className="block h-full rounded-full bg-brand-500" style={{ width: `${100 * row.regular / row.active}%` }} />
                    </span>}
                    {share(row)}
                  </div></td>
                  <td className="p-3">{number(row.regular)}</td>
                </tr>
              ))}</tbody>
            </table>
          </div>
          <p className="muted p-5 text-xs">Groups below {report.min_group} assignments and missing departments are combined for privacy.
            A dash means there were no active users.</p>
        </section>
        {selected && <aside className="card min-w-0 space-y-5 p-5" aria-live="polite">
          <div>
            <button type="button" aria-label="Close department preview" className="float-right px-2 text-xl"
              onClick={() => setPreview(null)}>×</button>
            <h2 className="break-words text-lg font-bold">{selected.department}</h2>
            <p className="muted text-sm">Department preview · {number(selected.assigned)} assigned</p>
          </div>
          <p><strong className="mr-3 text-3xl">{share(selected)}</strong>
            <span className="muted text-sm">{selected.active
              ? `regular vs ${share(report.total)} organisation-wide` : "No recorded activity"}</span></p>
          <dl>{bands(selected).map((g, i) => (
            <div key={g.label} className="flex justify-between border-b py-3 text-sm dark:border-slate-700">
              <dt>{i === 0 ? "Regular users" : g.label}</dt><dd className="font-bold">{number(g.count)}</dd>
            </div>
          ))}</dl>
          <div className="space-y-1 rounded-lg bg-brand-50 p-4 text-sm dark:bg-brand-900/50">
            <h3 className="font-bold text-brand-800 dark:text-brand-200">Try one recurring workflow</h3>
            <p>Pilot a weekly handover summary with {product}. Compare regular use after four full weeks.</p>
          </div>
          <button type="button" className="btn-primary w-full" onClick={() => setFocus(focus === null ? preview : null)}>
            {focus === null ? `View ${selected.department} usage →` : "Show all departments"}
          </button>
        </aside>}
      </div>
    </div>
  );
}
