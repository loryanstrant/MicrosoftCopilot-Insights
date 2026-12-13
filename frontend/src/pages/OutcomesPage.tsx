import { useEffect, useState } from "react";
import { api } from "../api/client";
import { useAuth } from "../auth/AuthContext";
import { ReportNavigation } from "../filters/ReportNavigation";
import OutcomeEditor, { newDraft, type Draft } from "../components/OutcomeEditor";
import { fmtDate as date } from "../lib/format";

type Period = {
  start: string; end: string; value: string; source_type: string;
  validation: string; validated_on: string | null;
};
type FollowUp = Period & {
  movement: string; change: string | null; met: boolean | null;
  roi_pct: string | null; roi_status: string; currency?: string;
};
type Target = {
  id: string; revision: number; metric: string; scope: string; unit: string;
  direction: string; goal: string; due: string; active: boolean; evidence_status: string;
  baseline: Period | null; follow_ups: FollowUp[]; interventions: { on: string; action: string }[];
};
type Report = { demo: boolean; targets: Target[] };

const hint = "text-xs text-slate-600 dark:text-slate-300";

function Evidence({ item, unit }: { item: Period; unit: string }) {
  return <div>
    <strong className="tabular-nums">{item.value} {unit}</strong>
    <p>{date(item.start)} – {date(item.end)}</p>
    <p className={hint}>Source: {item.source_type} · {item.validation} {item.validated_on && date(item.validated_on)}</p>
  </div>;
}

function Reading({ item, unit }: { item: FollowUp; unit: string }) {
  return <div className="grid gap-2 sm:grid-cols-2 xl:grid-cols-3">
    <Evidence item={item} unit={unit} />
    <div>
      <strong>{item.met === null ? "Not assessed" : item.met ? "Target met" : "Target not met"}</strong>
      <p>{item.movement}{item.change !== null && ` · ${Number(item.change) > 0 ? "+" : ""}${item.change} ${unit} from baseline`}</p>
    </div>
    <div className="tabular-nums">
      <strong>Realised ROI: {item.roi_pct === null ? "Not available" : `${item.roi_pct}%`}</strong>
      <p className={hint}>{item.roi_status}{item.roi_pct !== null && ` · ${item.currency}`}</p>
    </div>
  </div>;
}

function TargetCard({ target, edit, busy }: { target: Target; edit?: () => void; busy: boolean }) {
  const history = target.follow_ups.slice(0, -1).reverse();
  const latest = target.follow_ups[target.follow_ups.length - 1];
  return <article id={`target-${target.id}`} className="card min-w-0 space-y-3 p-4">
    <div className="flex flex-wrap items-center justify-between gap-2">
      <div className="min-w-0">
        <h2 className="text-base font-semibold">{target.metric} · {target.scope}</h2>
        <p>Target: {target.direction === "higher" ? "at least" : "at most"} <b>{target.goal} {target.unit}</b> by {date(target.due)}</p>
      </div>
      <div className="flex flex-wrap items-center gap-2">
        <span className="rounded-md bg-brand-50 px-2 py-1 text-xs font-semibold text-brand-800 dark:bg-brand-900 dark:text-brand-100">
          {target.evidence_status}
        </span>
        {edit && <button className="btn-secondary" disabled={busy} onClick={edit}
          aria-label={`Edit ${target.metric} for ${target.scope}`}>Edit</button>}
      </div>
    </div>
    <div className="grid gap-3 rounded-lg bg-slate-50 p-3 dark:bg-slate-900/60 sm:grid-cols-2">
      <div><h3 className={hint}>Baseline</h3>
        {target.baseline ? <Evidence item={target.baseline} unit={target.unit} /> : "Not recorded"}
      </div>
      <div><h3 className={hint}>Interventions</h3>
        {target.interventions.length ? <ul>{target.interventions.map(({ on, action }, i) =>
          <li key={i}>{date(on)} · {action}</li>)}</ul> : "None recorded"}
      </div>
    </div>
    {latest ? <>
      <div><h3 className={hint}>Latest follow-up</h3><Reading item={latest} unit={target.unit} /></div>
      {!!history.length && <details>
        <summary className="cursor-pointer font-medium text-brand-700 dark:text-brand-200">Earlier follow-ups ({history.length})</summary>
        <ol className="divide-y divide-slate-200 dark:divide-slate-700">{history.map(item =>
          <li className="py-2" key={item.start}><Reading item={item} unit={target.unit} /></li>)}</ol>
      </details>}
    </> : <p>No follow-up recorded. Improvement and realised ROI are not available.</p>}
    <p className={hint}>Revision {target.revision}{!target.active && " · Historical measurements only"}</p>
  </article>;
}

function OutcomesReport({ admin }: { admin: boolean }) {
  const [report, setReport] = useState<Report>();
  const [draft, setDraft] = useState<Draft>();
  const [refresh, setRefresh] = useState(0);
  const [inactive, setInactive] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  useEffect(() => {
    const controller = new AbortController();
    api<Report>("/metrics/outcomes", { signal: controller.signal }).then(data => {
      if (!controller.signal.aborted) setReport(data);
    }).catch(() => {
      if (!controller.signal.aborted) setError("Could not load targets.");
    });
    return () => controller.abort();
  }, [refresh]);
  function reload() {
    setError("");
    setReport(undefined);
    setRefresh(n => n + 1);
  }
  async function edit(id: string) {
    setBusy(true);
    setNotice("");
    setError("");
    try { setDraft(await api<Draft>(`/admin/outcomes/${id}`)); }
    catch { setError("Could not open the target for editing."); }
    finally { setBusy(false); }
  }
  const active = report?.targets.filter(t => t.active) ?? [];
  const archived = report?.targets.filter(t => !t.active) ?? [];
  return <div className="min-w-0 space-y-4 text-sm [overflow-wrap:anywhere]">
    <header className="flex flex-wrap items-center justify-between gap-3">
      <div>
        <h1 className="text-2xl font-bold">Outcomes &amp; targets</h1>
        <p>Customer-defined business measures. Changes after an intervention do not prove causation.</p>
      </div>
      {admin && report && !report.demo && !draft && <button className="btn-primary" disabled={busy}
        onClick={() => { setNotice(""); setError(""); setDraft(newDraft); }}>Add target</button>}
    </header>
    <ReportNavigation />
    {error && <div role="alert">{error} <button className="btn-secondary" onClick={reload}>Retry</button></div>}
    <p role="status">{busy || (!report && !error) ? "Loading…" : notice}</p>
    {report?.demo && <p className="card p-4">Demo mode · Fictional Strant Heavy Industries targets, evidence and returns. Customer records are hidden. Read only.</p>}
    {admin && report && !report.demo && draft ? <OutcomeEditor draft={draft} cancel={() => setDraft(undefined)}
      saved={() => { setDraft(undefined); setNotice("Target saved."); reload(); }} /> :
      report && <>
        <p className={hint}>Each target uses its own scope and dates, not report filters. Realised ROI = (cash benefit − actual cost) ÷ actual cost × 100.
          Both amounts require independent confirmation for the same period and currency. No totals, usage estimates or time savings.</p>
        {!!archived.length && <label className="block"><input type="checkbox" checked={inactive}
          onChange={e => setInactive(e.target.checked)} /> Show inactive targets ({archived.length})</label>}
        {!active.length && <p className="card p-4">{archived.length ? "No active targets." : "No targets recorded yet."}
          {admin && !report.demo && " Add a target to start tracking a business measure."}</p>}
        {[...active, ...(inactive ? archived : [])].map(t => <TargetCard key={t.id} target={t}
          busy={busy} edit={admin && !report.demo ? () => void edit(t.id) : undefined} />)}
      </>}
  </div>;
}

export default function OutcomesPage() {
  const { user, loading } = useAuth();
  if (loading) return <p role="status">Loading…</p>;
  if (!user?.can_view_exec) return null;
  return <OutcomesReport key={`${user.username}:${user.role}`} admin={user.role === "admin"} />;
}
