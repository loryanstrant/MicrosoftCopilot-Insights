import { useEffect, useMemo, useState } from "react";
import { createPortal } from "react-dom";
import { api } from "../api/client";
import type { ScheduleDetail, ScheduleRow } from "../api/types";
import DataTable, { type Column } from "../components/DataTable";
import EmptyState from "../components/EmptyState";
import FilterBar from "../components/FilterBar";
import KpiCard from "../components/KpiCard";
import RestrictedText from "../components/RestrictedText";
import SourceNote from "../components/SourceNote";
import TaskDrawer from "../components/TaskDrawer";
import { filterDeps, metricsQuery, useFilters } from "../filters/FiltersContext";
import { useEventTime } from "../auth/AuthContext";
import { fmtCredits, fmtCreditsMoney, fmtDate } from "../lib/format";
import { useCreditPrice } from "../lib/useCreditPrice";
import { UNAVAILABLE, UNAVAILABLE_HINT, unavailableNote } from "../lib/promptsOnly";

/** What this page can no longer report about a schedule's runs. */
const RUNS_NOTE = unavailableNote("Which runs found nothing, and how long each run worked");

// There was an `emptyMark` helper here, turning the share of runs that found
// nothing into a shape and a percentage. Whether a run found anything was read
// off its answer, which is not kept, so the share cannot be worked out and the
// column it fed is gone rather than reading 0% (`lib/promptsOnly.ts`).

export function scheduleColumns(showPerson: boolean): Column<ScheduleRow>[] {
  const cols: Column<ScheduleRow>[] = [];
  if (showPerson) {
    cols.push({
      key: "person",
      header: "Person",
      accessor: (r) => r.user_name,
      render: (r) => (
        <span className="whitespace-nowrap font-medium text-slate-800 dark:text-slate-100" title={r.department ?? undefined}>
          {r.user_name}
        </span>
      ),
    });
  }
  cols.push(
    {
      key: "brief",
      header: "Brief",
      fill: true,
      accessor: (r) => r.brief,
      render: (r) => {
        // Withheld from an organisation viewer without the prompt reader role,
        // so a null here is by design rather than a schedule with no brief
        // (issue #19). The personal view never sets `text_hidden`.
        const hidden = r.text_hidden && !r.brief;
        return hidden ? (
          <RestrictedText variant="inline" prompts={r.prompt_count} words={r.word_count} />
        ) : (
          <span className="block truncate" title={r.brief}>
            {r.brief}
          </span>
        );
      },
    },
    {
      key: "cadence",
      header: "When",
      accessor: (r) => r.cadence_label,
      render: (r) => (
        <span className="whitespace-nowrap">
          {r.cadence_label}
          {r.kind === "repeated" && <span className="ml-1 text-xs text-slate-400">(by hand)</span>}
        </span>
      ),
    },
    { key: "runs", header: "Runs", type: "number", align: "right", accessor: (r) => r.runs, filterable: false },
    // There was a "Found nothing" column here, showing the share of a
    // schedule's runs whose answer reported nothing. See `RUNS_NOTE`, which the
    // page prints beside the table.
    {
      key: "offhours",
      header: "Off-hours",
      type: "number",
      align: "right",
      accessor: (r) => r.off_hours_runs,
      filterable: false,
    },
    {
      key: "credits",
      header: "Credits",
      type: "number",
      align: "right",
      accessor: (r) => r.credits,
      // The split between credits spent on runs that found something and runs
      // that found nothing has gone with the rest of the empty-run figures: it
      // needed each run's answer to divide them up.
      render: (r) => (
        <span className="tabular-nums" title="Estimated">
          {fmtCredits(r.credits)}
        </span>
      ),
      filterable: false,
    },
    {
      key: "status",
      header: "Status",
      accessor: (r) => (r.active ? "Running" : "Stopped"),
      render: (r) => (
        <span className="whitespace-nowrap">
          {r.active ? "● Running" : "○ Stopped"}
          <span className="ml-1 text-xs text-slate-400">last {fmtDate(r.last_run)}</span>
        </span>
      ),
    },
  );
  return cols;
}

/** One schedule's runs, newest first, as a slide-over. */
export function ScheduleDrawer({
  scheduleId,
  personal = false,
  onClose,
}: {
  scheduleId: string;
  personal?: boolean;
  onClose: () => void;
}) {
  const { fmtDayTime } = useEventTime();
  const [detail, setDetail] = useState<ScheduleDetail | null>(null);
  const [error, setError] = useState(false);
  const [task, setTask] = useState<string | null>(null);
  const price = useCreditPrice();

  useEffect(() => {
    let alive = true;
    setDetail(null);
    setError(false);
    (async () => {
      try {
        const base = personal ? "/metrics/me/schedules" : "/metrics/schedules";
        const d = await api<ScheduleDetail>(`${base}/${encodeURIComponent(scheduleId)}`);
        if (alive) setDetail(d);
      } catch {
        if (alive) setError(true);
      }
    })();
    return () => {
      alive = false;
    };
  }, [scheduleId, personal]);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && !task && onClose();
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose, task]);

  if (task) return <TaskDrawer taskId={task} personal={personal} onClose={() => setTask(null)} />;

  return createPortal(
    <div className="fixed inset-0 z-40 flex justify-end" role="dialog" aria-modal="true" aria-label="Schedule detail">
      <button type="button" aria-label="Close" className="absolute inset-0 bg-slate-900/40" onClick={onClose} />
      <div className="relative flex h-full w-full max-w-3xl flex-col bg-white shadow-xl dark:bg-slate-800">
        <div className="flex items-start justify-between gap-4 border-b border-slate-200 px-6 py-5 dark:border-slate-700">
          <div className="min-w-0">
            <div className="text-xs font-semibold uppercase tracking-wide text-slate-400">
              {detail?.kind === "repeated" ? "Repeated brief" : "Schedule"}
            </div>
            <h2 className="mt-1 text-lg font-semibold text-slate-900 dark:text-slate-100">
              {detail ? `${detail.cadence_label} · ${detail.runs} runs` : "Schedule"}
            </h2>
            {detail && (
              <div className="mt-0.5 text-sm text-slate-500 dark:text-slate-400">
                {detail.user_name}
                {detail.department ? ` · ${detail.department}` : ""}
              </div>
            )}
          </div>
          <button type="button" onClick={onClose} className="btn-secondary shrink-0">
            Close
          </button>
        </div>
        <div className="flex-1 space-y-5 overflow-y-auto px-6 py-5">
          {!detail && !error && <div className="muted text-sm">Loading schedule…</div>}
          {error && <div className="muted text-sm">This schedule couldn&rsquo;t be loaded.</div>}
          {detail && (
            <>
              {detail.suggestion && (
                <div className="rounded-xl border border-amber-200 bg-amber-50 p-4 text-sm text-amber-900 dark:border-amber-800/60 dark:bg-amber-900/20 dark:text-amber-200">
                  <div className="mb-1 text-xs font-semibold uppercase tracking-wide">Suggestion</div>
                  {detail.suggestion}
                </div>
              )}
              <div className="flex flex-wrap gap-2 text-xs">
                {[
                  ["Outside working hours", String(detail.off_hours_runs)],
                  ["Tool calls", String(detail.tool_calls)],
                  // Two chips used to sit here: how many runs found nothing, and
                  // the working time across them. `RUNS_NOTE` underneath says so
                  // in words, which is why neither is a chip reading zero.
                  ["Found nothing", UNAVAILABLE],
                  ["Working time", UNAVAILABLE],
                  ...(detail.credits != null
                    ? [["Est. credits", fmtCreditsMoney(detail.credits, price).replace(/ credits?/, "")]]
                    : []),
                  ["First run", fmtDate(detail.first_run)],
                  ["Status", detail.active ? "● Running" : "○ Stopped"],
                  ...(detail.versions > 1 ? [["Versions", String(detail.versions)]] : []),
                ].map(([label, value]) => (
                  <span key={label} className="inline-flex items-center gap-1.5 rounded-full bg-slate-100 px-3 py-1 text-slate-600 dark:bg-slate-700 dark:text-slate-300">
                    <span className="font-medium text-slate-400">{label}</span>
                    <span className={value === UNAVAILABLE ? "text-slate-400" : "font-semibold"}>{value}</span>
                  </span>
                ))}
              </div>
              <p className="text-xs text-slate-500 dark:text-slate-400">{RUNS_NOTE}</p>
              <div className="rounded-xl border border-slate-200 p-4 dark:border-slate-700">
                <div className="mb-2 text-xs font-semibold uppercase tracking-wide text-slate-400">
                  The brief each run receives
                </div>
                {detail.text_hidden && !detail.brief ? (
                  <RestrictedText prompts={detail.prompt_count} words={detail.word_count} />
                ) : (
                  <div className="whitespace-pre-wrap text-sm leading-relaxed text-slate-700 dark:text-slate-200">
                    {detail.brief}
                  </div>
                )}
                {detail.setup_conversation_id && (
                  <button
                    type="button"
                    onClick={() => setTask(detail.setup_conversation_id)}
                    className="mt-3 text-xs font-medium text-brand-600 hover:underline dark:text-brand-400"
                  >
                    Open the task where it was set up →
                  </button>
                )}
              </div>
              <div>
                <div className="mb-2 text-xs font-semibold uppercase tracking-wide text-slate-400">Runs</div>
                <ul className="divide-y divide-slate-100 rounded-xl border border-slate-200 text-sm dark:divide-slate-700 dark:border-slate-700">
                  {detail.runs_list.map((run) => (
                    <li key={run.conversation_id}>
                      <button
                        type="button"
                        onClick={() => setTask(run.conversation_id)}
                        className="grid w-full grid-cols-[10rem_1fr_5rem] items-center gap-3 px-4 py-2 text-left hover:bg-slate-50 dark:hover:bg-slate-700/40"
                      >
                        <span className="tabular-nums text-slate-600 dark:text-slate-300">{fmtDayTime(run.started_at)}</span>
                        {/* This line used to open with "● Produced a result" or
                            "○ Found nothing", read from the run's answer. With
                            no answer kept, saying it produced a result would be
                            inventing a success, so the line now carries only
                            what is still measured about the run. */}
                        <span className="text-slate-600 dark:text-slate-300">
                          {run.off_hours && <span className="text-xs text-slate-400">Outside working hours</span>}
                          {run.stalled && <span className="ml-2 text-xs text-slate-400">Stalled on an approval</span>}
                        </span>
                        <span className="text-right tabular-nums text-slate-400" title="Estimated credits">
                          {run.credits != null ? fmtCredits(run.credits) : ""}
                        </span>
                      </button>
                    </li>
                  ))}
                </ul>
              </div>
            </>
          )}
        </div>
      </div>
    </div>,
    document.body,
  );
}

export default function SchedulesPage() {
  const filters = useFilters();
  const [rows, setRows] = useState<ScheduleRow[]>([]);
  const [loaded, setLoaded] = useState(false);
  const [error, setError] = useState(false);
  const [selected, setSelected] = useState<string | null>(null);
  const [showRepeated, setShowRepeated] = useState(false);
  const columns = useMemo(() => scheduleColumns(true), []);

  useEffect(() => {
    let alive = true;
    setLoaded(false);
    setError(false);
    setRows([]);
    (async () => {
      try {
        const q = new URLSearchParams(metricsQuery(filters).replace(/^\?/, ""));
        if (showRepeated) q.set("include_repeated", "true");
        const r = await api<ScheduleRow[]>(`/metrics/schedules?${q.toString()}`);
        if (alive) setRows(r);
      } catch {
        if (alive) setError(true);
      } finally {
        if (alive) setLoaded(true);
      }
    })();
    return () => {
      alive = false;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [filterDeps(filters), showRepeated]);

  const scheduled = rows.filter((r) => r.kind === "scheduled");
  const runs = scheduled.reduce((n, r) => n + r.runs, 0);
  const off = scheduled.reduce((n, r) => n + r.off_hours_runs, 0);

  return (
    <div className="space-y-8">
      <div>
        <h1 className="text-2xl font-bold">Schedules</h1>
        <p className="mt-1 text-sm text-slate-500 dark:text-slate-400">
          Recurring Cowork tasks, recognised from their runs: the same brief, at a regular
          cadence and a consistent time. Select one to see every run.
        </p>
      </div>

      <FilterBar appScope="cowork" subject="schedules" />

      {(filters.dateFrom || filters.dateTo) && (
        <p className="text-xs text-slate-500 dark:text-slate-400">
          Date filters use UTC. Individual run times use the time zone saved in Settings. The selection
          shows schedules whose first-to-last run span overlaps these dates. Figures and schedule details
          include all runs of each schedule shown.
        </p>
      )}

      {error && (
        <p role="alert" className="text-sm text-slate-600 dark:text-slate-300">
          ○ Schedules could not be loaded. Change or reset the filters to try again.
        </p>
      )}
      <EmptyState show={loaded && !error && rows.length === 0 && filters.activeCount === 0} />

      {!error && <>
      <div className="grid gap-5 sm:grid-cols-2 lg:grid-cols-4">
        <KpiCard label="Schedules" info="Recurring Cowork tasks, recognised from runs with the same opening brief at a regular time. Cowork has no schedules API, so a schedule appears from its second run." value={scheduled.length} hint={`${scheduled.filter((r) => r.active).length} still running`} />
        <KpiCard label="Scheduled runs" info="Every run of the schedules shown." value={runs.toLocaleString()} />
        <KpiCard
          label="Runs that found nothing"
          info={unavailableNote("Runs that found nothing and their share of all runs")}
          value={UNAVAILABLE}
          hint={UNAVAILABLE_HINT}
        />
        <KpiCard
          label="Runs outside working hours" info="Runs outside the working hours and days set in Settings, in the organisation's time zone."
          value={off.toLocaleString()}
          hint="Working hours and time zone are set in Settings"
        />
      </div>

      {rows.some((r) => r.credits != null) && (
        <SourceNote tone="preview" className="max-w-3xl">
          Credit figures come from Microsoft&rsquo;s Copilot cost management API, which is a preview
          release. Microsoft can change it without notice, and what it reports can change with it.
        </SourceNote>
      )}

      <div className="card overflow-hidden">
        <div className="flex justify-end border-b border-slate-100 px-5 py-3 dark:border-slate-700">
          <label className="flex cursor-pointer items-center gap-2 text-xs text-slate-600 dark:text-slate-300">
            <input
              type="checkbox"
              checked={showRepeated}
              onChange={(e) => setShowRepeated(e.target.checked)}
              className="rounded border-slate-300 dark:border-slate-600"
            />
            Also show briefs people repeat by hand
          </label>
        </div>
        <DataTable
          rows={rows}
          columns={columns}
          getRowKey={(r) => r.schedule_id}
          initialSort={{ key: "runs", dir: "desc" }}
          filterable
          maxBodyHeight="max(240px, calc(100vh - 24rem))"
          emptyMessage={loaded ? (filters.activeCount > 0 ? "No schedules match these filters. Change the dates or reset the filters." : "No recurring tasks recognised yet.") : "Loading…"}
          rowClassName={() => "cursor-pointer transition-colors hover:bg-slate-50 dark:hover:bg-slate-700/40"}
          onRowClick={(r) => setSelected(r.schedule_id)}
        />
        <p className="border-t border-slate-100 px-5 py-3 text-xs text-slate-500 dark:border-slate-700 dark:text-slate-400">
          {RUNS_NOTE}
        </p>
      </div>

      </>}
      {selected && <ScheduleDrawer scheduleId={selected} onClose={() => setSelected(null)} />}
    </div>
  );
}
