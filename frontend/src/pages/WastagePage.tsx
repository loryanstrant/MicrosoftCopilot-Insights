import { useEffect, useMemo, useState } from "react";
import { Link } from "react-router-dom";
import { api } from "../api/client";
import type { FindingRow } from "../api/types";
import EmptyState from "../components/EmptyState";
import FilterBar from "../components/FilterBar";
import KpiCard from "../components/KpiCard";
import SourceNote from "../components/SourceNote";
import TaskDrawer from "../components/TaskDrawer";
import { filterDeps, metricsQuery, useFilters } from "../filters/FiltersContext";
import { fmtCreditsMoney } from "../lib/format";
import { FINDING_KIND, SEVERITY } from "../lib/kinds";
import { UNAVAILABLE, UNAVAILABLE_HINT, reportableFindings, unavailableNote } from "../lib/promptsOnly";
import { useCreditPrice } from "../lib/useCreditPrice";
import { ScheduleDrawer } from "./SchedulesPage";

// The order the sections are drawn in. Unused licences first: it is the only
// one about the whole organisation rather than one person's schedule, and it is
// the one with money attached to it.
//
// A kind missing from here is a kind that never appears on the page — this
// array is a plain list and TypeScript will not catch the omission — so adding
// a kind to `FindingRow["kind"]` means adding it here as well.
//
// "Runs that find nothing" used to sit second and is gone: it was found by
// reading Cowork's answer, which is not kept. Any such finding still stored
// from before the correction is dropped as the page loads, so it cannot be
// counted either (`lib/promptsOnly.ts`).
const ORDER: FindingRow["kind"][] = [
  "unused_licences",
  "over_frequent",
  "off_hours",
  "approval_fatigue",
  "duplicate",
  "stalled",
  "never_ran",
];

/** One finding: what was seen, the evidence, and what to do about it. */
export function FindingCard({
  f,
  showPerson,
  onOpenSchedule,
  onOpenTask,
}: {
  f: FindingRow;
  showPerson: boolean;
  onOpenSchedule: (id: string) => void;
  onOpenTask: (id: string) => void;
}) {
  const sev = SEVERITY[f.severity];
  const price = useCreditPrice();
  return (
    <li className="card p-5">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="min-w-0">
          <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
            <span className={`text-xs font-semibold uppercase tracking-wide ${sev.cls}`}>
              {sev.mark} {sev.word}
            </span>
            <h3 className="text-sm font-semibold text-slate-800 dark:text-slate-100">
              {f.headline}
            </h3>
            {showPerson && f.user_name && (
              <span className="text-sm text-slate-500 dark:text-slate-400">
                {f.user_name}
                {f.department ? ` · ${f.department}` : ""}
              </span>
            )}
          </div>
          <p className="mt-2 text-sm text-slate-600 dark:text-slate-300">{f.detail}</p>
          {f.credits != null && f.credits > 0 && (
            <p className="mt-2 text-sm text-slate-600 dark:text-slate-300">
              <span className="font-medium text-slate-700 dark:text-slate-200">Estimated cost: </span>
              {fmtCreditsMoney(f.credits, price)}
              {f.kind === "off_hours" ? " on runs outside working hours" : ""}
            </p>
          )}
          <p className="mt-2 text-sm text-slate-600 dark:text-slate-300">
            <span className="font-medium text-slate-700 dark:text-slate-200">Suggestion: </span>
            {f.suggestion}
          </p>
        </div>
        <div className="flex shrink-0 gap-2">
          {/* The licence finding deliberately names nobody, so the way to the
              names is a link to the page that has them — and that has the
              privacy warning printed above them. */}
          {f.kind === "unused_licences" && (
            <Link to="/laggards" className="btn-secondary">
              See who they are
            </Link>
          )}
          {f.schedule_id && (
            <button type="button" className="btn-secondary" onClick={() => onOpenSchedule(f.schedule_id!)}>
              See the runs
            </button>
          )}
          {!f.schedule_id && f.conversation_id && (
            <button type="button" className="btn-secondary" onClick={() => onOpenTask(f.conversation_id!)}>
              Open the task
            </button>
          )}
        </div>
      </div>
    </li>
  );
}

export default function WastagePage() {
  const filters = useFilters();
  const [rows, setRows] = useState<FindingRow[]>([]);
  const [loaded, setLoaded] = useState(false);
  const [schedule, setSchedule] = useState<string | null>(null);
  const [task, setTask] = useState<string | null>(null);

  useEffect(() => {
    let alive = true;
    (async () => {
      // Two routes, because the two halves of this page answer over different
      // populations: the stored findings are about Cowork schedules and runs,
      // and the licence count is every Copilot app
      // (`api/routers/metrics.py::get_unused_licence_finding`). Settled rather
      // than all, so one of them failing does not blank the other.
      const [licences, cowork] = await Promise.allSettled([
        api<FindingRow[]>(`/metrics/findings/licences${metricsQuery(filters)}`),
        api<FindingRow[]>(`/metrics/findings${metricsQuery(filters)}`),
      ]);
      if (!alive) return;
      // Filtered here, at the one place the rows enter the page, rather than in
      // each section: the count of things to look at, the high-priority count,
      // the people figure and the credits note all read `rows`, and a retired
      // empty-runs finding left in from before the approved cleanup would show
      // up in every one of them.
      setRows(
        reportableFindings([
          ...(licences.status === "fulfilled" ? licences.value : []),
          ...(cowork.status === "fulfilled" ? cowork.value : []),
        ]),
      );
      setLoaded(true);
    })();
    return () => {
      alive = false;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [filterDeps(filters)]);

  const grouped = useMemo(() => {
    const m = new Map<FindingRow["kind"], FindingRow[]>();
    for (const f of rows) m.set(f.kind, [...(m.get(f.kind) ?? []), f]);
    return ORDER.filter((k) => m.has(k)).map((k) => [k, m.get(k)!] as const);
  }, [rows]);

  const oneAtATime = rows.filter((f) => f.kind === "approval_fatigue").reduce((n, f) => n + f.weight, 0);
  // Only the findings that are about somebody. The licence finding is about
  // the organisation and carries no person, and counted as one it would add a
  // phantom colleague to this figure.
  const people = new Set(rows.filter((f) => f.user_id).map((f) => f.user_id)).size;

  return (
    <div className="space-y-8">
      <div>
        <h1 className="text-2xl font-bold">Wastage</h1>
        <p className="mt-1 text-sm text-slate-500 dark:text-slate-400">
          Where Cowork is doing work nobody needs, or people are fighting it: schedules
          running far more often than anyone reads them, runs at 3am, the same approval
          clicked through again and
          again. Plus the Copilot licences nobody is using, which is the one figure here
          that counts <span className="font-medium">every</span> Copilot app rather than
          Cowork alone. Each comes with the evidence and a suggested change.
        </p>
      </div>

      {/* Acceptance 7d.2. This page names people — whose schedule, whose
          approvals — and since this phase it also counts licences nobody has
          used, which is the figure somebody could most easily carry into a
          performance review (`docs/implementation/07-privacy-and-data.md` →
          P3). So the warning sits at the top of the page, above the findings,
          rather than under them. */}
      <div className="rounded-lg border border-slate-200 bg-slate-50 px-4 py-3 text-sm text-slate-600 dark:border-slate-700 dark:bg-slate-800/60 dark:text-slate-300">
        <span className="font-semibold">This is for adoption, not for performance.</span>{" "}
        Nothing on this page may be used to manage anybody&rsquo;s performance. A wasteful
        schedule is a setting to change rather than a person to have a word with, and a
        licence nobody has used may belong to somebody new, somebody on leave, or somebody
        doing a job Copilot doesn&rsquo;t help with. What this page is for is switching off
        work nobody needs, and moving licences to the people who want them.
      </div>

      <FilterBar appScope="cowork" subject="findings" />

      <EmptyState show={loaded && rows.length === 0 && filters.activeCount === 0} />

      <div className="grid gap-5 sm:grid-cols-2 lg:grid-cols-4">
        <KpiCard label="Things to look at" info="Findings where effort or money may be going to waste: Copilot licences nobody is using, plus Cowork schedules that run very often or overnight, approvals clicked one at a time, tasks left waiting, and duplicate schedules." value={rows.length} hint={`Across ${people} ${people === 1 ? "person" : "people"}`} />
        <KpiCard
          label="High priority" info="Findings with the most to gain: a quarter or more of the licences in this selection going unused, or the same approval allowed one at a time 10 or more times in a single task."
          value={rows.filter((f) => f.severity === "high").length}
          hint="● marks the ones with the most to gain"
        />
        <KpiCard
          label="Scheduled runs that found nothing"
          info={unavailableNote("Runs in the flagged schedules that found nothing")}
          value={UNAVAILABLE}
          hint={UNAVAILABLE_HINT}
        />
        <KpiCard label="Approvals clicked one at a time" info="Times someone allowed an action just once, in tasks where the same approval was asked again and again. Choosing “always allow” would save the clicks." value={oneAtATime.toLocaleString()} hint="In the flagged cases" />
      </div>

      {loaded && rows.length === 0 && filters.activeCount > 0 && (
        <div className="card p-6 text-sm text-slate-500 dark:text-slate-400">Nothing to flag for this selection.</div>
      )}

      {rows.some((f) => f.credits != null && f.credits > 0) && (
        <SourceNote tone="preview" className="max-w-3xl">
          Credit figures come from Microsoft&rsquo;s Copilot cost management API, which is a preview
          release. Microsoft can change it without notice, and what it reports can change with it.
        </SourceNote>
      )}

      {grouped.map(([kind, items]) => (
        <section key={kind} className="space-y-3">
          <h2 className="text-sm font-semibold text-slate-700 dark:text-slate-200">
            {FINDING_KIND[kind]} <span className="font-normal text-slate-400">({items.length})</span>
          </h2>
          <ul className="space-y-3">
            {items.map((f) => (
              <FindingCard key={f.finding_id} f={f} showPerson onOpenSchedule={setSchedule} onOpenTask={setTask} />
            ))}
          </ul>
        </section>
      ))}

      {schedule && <ScheduleDrawer scheduleId={schedule} onClose={() => setSchedule(null)} />}
      {task && <TaskDrawer taskId={task} onClose={() => setTask(null)} />}
    </div>
  );
}
