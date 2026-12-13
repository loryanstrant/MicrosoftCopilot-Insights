// When people use Copilot, how departments compare, and which uses are moving.
import { useMemo } from "react";
import InfoTip from "../components/InfoTip";
import { useSpecialistReport } from "./useSpecialistReport";
import type { PatternsReport } from "../api/types";
import ChartCard from "../components/ChartCard";
import DataTable, { type Column } from "../components/DataTable";
import FilterBar from "../components/FilterBar";
import { metricsQuery, useFilters, useReportState } from "../filters/FiltersContext";
import { ReportLink } from "../filters/ReportNavigation";
import { ScoreTag, TREND } from "../lib/analysis";
import { fmtDate, sharePct } from "../lib/format";

type Dept = PatternsReport["departments"][number];
type Mode = "all" | "typed" | "scheduled";

const DEPT_COLUMNS: Column<Dept>[] = [
  { key: "department", header: "Department", accessor: (r) => r.department, render: r =>
    r.department === "Unknown" ? r.department :
      <ReportLink to="/usage" patch={{ departments: [r.department] }}>{r.department}</ReportLink> },
  { key: "licensed", header: "Licensed", type: "number", align: "right", accessor: (r) => r.licensed, filterable: false },
  { key: "active", header: "Using Copilot", type: "number", align: "right", accessor: (r) => r.active, filterable: false },
  {
    key: "adoption",
    header: "Adoption",
    type: "number",
    align: "right",
    accessor: (r) => r.adoption_pct,
    render: (r) =>
      r.adoption_pct == null ? (
        <span className="text-slate-400">—</span>
      ) : (
        <span className="inline-flex items-center gap-2">
          <span className="h-1.5 w-16 rounded-full bg-slate-100 dark:bg-slate-700">
            <span className="block h-1.5 rounded-full bg-brand-500" style={{ width: `${Math.min(100, r.adoption_pct)}%` }} />
          </span>
          <span className="tabular-nums">{sharePct(r.adoption_pct)}</span>
        </span>
      ),
    filterable: false,
  },
  { key: "tasks", header: "Conversations", type: "number", align: "right", accessor: (r) => r.tasks, filterable: false },
  {
    key: "score",
    header: "Average brief",
    type: "number",
    align: "right",
    accessor: (r) => r.average_score,
    render: (r) => <ScoreTag score={r.average_score == null ? null : Math.round(r.average_score * 10) / 10} compact />,
    filterable: false,
  },
];

function Heatmap({ cells, mode }: { cells: PatternsReport["heatmap"]; mode: Mode }) {
  const value = (c: PatternsReport["heatmap"][number]) =>
    mode === "typed" ? c.typed : mode === "scheduled" ? c.scheduled : c.typed + c.scheduled;
  const max = Math.max(1, ...cells.map(value));
  const days = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];
  return (
    <div className="overflow-x-auto">
      <table className="w-full border-separate" style={{ borderSpacing: 3 }}>
        <caption className="sr-only">Cowork tasks by day of week and hour of day</caption>
        <thead>
          <tr>
            <th className="w-10" />
            {Array.from({ length: 24 }, (_, h) => (
              <th key={h} scope="col" className="text-[10px] font-normal text-slate-400">
                {h % 3 === 0 ? String(h).padStart(2, "0") : ""}
                <span className="sr-only">{h}:00</span>
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {days.map((d, di) => (
            <tr key={d}>
              <th scope="row" className="pr-1 text-left text-xs font-normal text-slate-500">
                {d}
              </th>
              {Array.from({ length: 24 }, (_, h) => {
                const c = cells.find((x) => x.day === di && x.hour === h);
                const v = c ? value(c) : 0;
                const alpha = v ? 0.15 + 0.85 * (v / max) : 0;
                return (
                  <td
                    key={h}
                    className="h-6 min-w-[1.25rem] rounded text-center text-[10px] tabular-nums"
                    style={{
                      backgroundColor: v ? `rgb(var(--brand-500, 59 130 246) / ${alpha})` : undefined,
                      color: alpha > 0.55 ? "white" : undefined,
                    }}
                    title={`${d} ${String(h).padStart(2, "0")}:00 — ${v} Cowork task${v === 1 ? "" : "s"}${
                      c && mode === "all" ? ` (${c.typed} typed, ${c.scheduled} scheduled)` : ""
                    }`}
                  >
                    <span className={v ? "" : "text-slate-300 dark:text-slate-600"}>{v || "·"}</span>
                  </td>
                );
              })}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

export default function PatternsPage() {
  const filters = useFilters();
  const { data: report, status } = useSpecialistReport<PatternsReport>(
    `/metrics/patterns${metricsQuery(filters)}`, "patterns",
  );
  const [mode, setMode] = useReportState<Mode>("mode", "typed");

  const peak = useMemo(() => {
    if (!report) return null;
    const v = (c: PatternsReport["heatmap"][number]) =>
      mode === "typed" ? c.typed : mode === "scheduled" ? c.scheduled : c.typed + c.scheduled;
    const top = [...report.heatmap].sort((a, b) => v(b) - v(a))[0];
    return top && v(top) ? `${top.day_label} ${String(top.hour).padStart(2, "0")}:00` : null;
  }, [report, mode]);

  return (
    <div className="space-y-8">
      <div>
        <h1 className="text-2xl font-bold">Patterns</h1>
        <p className="mt-1 text-sm text-slate-500 dark:text-slate-400">
          When people use Copilot, how departments compare, and which use cases are new, growing or
          fading. Every Copilot app, not only work handed over to Cowork.
        </p>
      </div>

      <FilterBar appScope="mixed" />
      {status}

      {report && (
        <>
          <ChartCard
            title="When Cowork is used" info="Cowork tasks by day of the week and hour they started, in the organisation's time zone. Time details are currently held for Cowork only. The department table below counts conversations in every Copilot app."
            subtitle={`Cowork only · day and hour in your organisation's time zone${peak ? ` · busiest ${peak}` : ""}`}
          >
            <div className="mb-3 flex flex-wrap gap-2" role="radiogroup" aria-label="Which Cowork tasks">
              {(["typed", "scheduled", "all"] as Mode[]).map((m) => (
                <button
                  key={m}
                  type="button"
                  role="radio"
                  aria-checked={mode === m}
                  onClick={() => setMode(m)}
                  className={mode === m ? "btn-primary py-1 text-xs" : "btn-secondary py-1 text-xs"}
                >
                  {m === "typed" ? "Typed by people" : m === "scheduled" ? "Scheduled runs" : "All Cowork tasks"}
                </button>
              ))}
            </div>
            {peak ? <Heatmap cells={report.heatmap} mode={mode} /> : (
              <p className="muted text-sm">No Cowork start times for this selection. Check the app and task filters.</p>
            )}
          </ChartCard>

          <div className="card overflow-hidden">
            <div className="border-b border-slate-100 px-5 py-4 dark:border-slate-700">
              <h3 className="text-sm font-semibold text-slate-700 dark:text-slate-200">Departments<InfoTip>Licensed people, people using Copilot, adoption, tasks and average brief score per Entra department. Adoption can read above 100%: Copilot Chat works without a Copilot licence, so a department can have more people using Copilot than it has licences.</InfoTip></h3>
              <p className="text-xs text-slate-400 dark:text-slate-500">
                Licensed people against people with at least one Copilot conversation in the
                selection. Above 100% means more people recorded activity than hold licences.
              </p>
            </div>
            <DataTable
              rows={report.departments}
              columns={DEPT_COLUMNS}
              getRowKey={(r) => r.department}
              initialSort={{ key: "licensed", dir: "desc" }}
            />
          </div>

          <div className="grid gap-6 lg:grid-cols-3">
            {(["new", "growing", "declining"] as const).map((t) => (
              <ChartCard
                key={t}
                title={`${TREND[t].mark} ${TREND[t].word} use cases`} info="Use cases compared on the number of people using them in the last four weeks against the four weeks before."
                subtitle={
                  t === "new"
                    ? "First seen in the last four weeks"
                    : t === "growing"
                      ? "More people in the last four weeks than the four before"
                      : "Half as many people or fewer than the four weeks before"
                }
              >
                {report.trends[t].length === 0 ? (
                  <p className="text-sm text-slate-500 dark:text-slate-400">None in this selection.</p>
                ) : (
                  <ul className="space-y-2 text-sm">
                    {report.trends[t].map((u) => (
                      <li key={u.use_case_id} className="flex items-baseline justify-between gap-3">
                        <span className="truncate text-slate-700 dark:text-slate-200">{u.name}</span>
                        <span className="shrink-0 text-xs text-slate-500">
                          {u.people} {u.people === 1 ? "person" : "people"} · last {fmtDate(u.last_seen)}
                        </span>
                      </li>
                    ))}
                  </ul>
                )}
              </ChartCard>
            ))}
          </div>
        </>
      )}
    </div>
  );
}
