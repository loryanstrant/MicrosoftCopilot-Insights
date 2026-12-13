import { useEffect, useState } from "react";
import InfoTip from "../components/InfoTip";
import {
  Bar,
  CartesianGrid,
  ComposedChart,
  Legend,
  Line,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import { api } from "../api/client";
import type { Breakdown, CoworkSummary, ExecAdoption } from "../api/types";
import ChartCard from "../components/ChartCard";
import ChartTooltip from "../components/ChartTooltip";
import ChartLegend from "../components/ChartLegend";
import { Donut, Gauge, PercentRadar, topSlices } from "../components/Charts";
import FilterBar from "../components/FilterBar";
import FrustrationShareCard from "../components/FrustrationShareCard";
import KpiCard from "../components/KpiCard";
import { CHART_COLORS, seriesFill } from "../components/chartTheme";
import { metricsQuery, useFilters, useReportState } from "../filters/FiltersContext";
import AdoptionCohorts from "../components/AdoptionCohorts";
import { FUNCTION_LABEL, ScoreTag, TREND, label } from "../lib/analysis";
import { fmtDayShort, sharePct } from "../lib/format";

export default function ExecAdoptionPage() {
  const filters = useFilters();
  const [scope, setScope] = useReportState("adoptionScope", "all");
  const [open, setOpen] = useState(false);
  const query = metricsQuery({
    ...filters, users: [], managers: [], departments: [], countries: [], apps: [],
  });
  return (
    <div className="space-y-5">
      <h1 className="text-2xl font-bold">Adoption &amp; engagement</h1>
      <FilterBar showPeople={false} appScope="all" appOptions={[]} />
      <div className="flex flex-wrap items-center gap-x-6 border-b border-slate-200 dark:border-slate-700">
        {["all", "cowork"].map(value => (
          <button type="button" key={value} aria-pressed={scope === value} onClick={() => setScope(value)}
            className={`border-b-[3px] py-3 text-sm font-semibold ${scope === value
              ? "border-brand-600 text-brand-700 dark:text-brand-300" : "border-transparent muted"}`}>
            {value === "all" ? "All Copilot apps" : "Cowork only"}
          </button>
        ))}
        <span className="muted ml-auto text-xs">People, directory and app filters from other reports don’t apply here.</span>
      </div>
      <AdoptionCohorts key={scope + query} query={query} scope={scope} />
      <details onToggle={e => setOpen(e.currentTarget.open)}>
        <summary className="cursor-pointer py-3 text-lg font-semibold">Cowork with current licences and frustration details</summary>
        <p className="muted mb-5 text-sm">
          Organisation-wide, for the full date selection and task type above, not the four-week window,
          app tab or department preview. {filters.includeExcluded ? "Cowork includes test activity." : "Test activity is excluded."}
          {" "}Frustration always covers all apps and excludes test activity.
        </p>
        {open && <CoworkDetails key={query} query={query} />}
      </details>
    </div>
  );
}

function CoworkDetails({ query: q }: { query: string }) {
  const [r, setR] = useState<ExecAdoption | null>(null);
  const [summary, setSummary] = useState<CoworkSummary | null>(null);
  const [breakdown, setBreakdown] = useState<Breakdown | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let active = true;
    (async () => {
      try {
        const [a, s, b] = await Promise.all([
          api<ExecAdoption>(`/metrics/exec/adoption${q}`),
          api<CoworkSummary>(`/metrics/exec/summary${q}`),
          api<Breakdown>(`/metrics/exec/breakdown${q}`),
        ]);
        if (!active) return;
        setR(a);
        setSummary(s);
        setBreakdown(b);
        setError(null);
      } catch (e) {
        if (active) setError(e instanceof Error ? e.message : "Couldn't load adoption");
      }
    })();
    return () => {
      active = false;
    };
  }, [q]);

  const weekly = (r?.weekly ?? []).map((w) => ({ ...w, label: fmtDayShort(w.week) }));
  const trendKeys = ["growing", "new", "declining"] as const;
  const deptAdoption = (r?.departments ?? [])
    .filter((d) => d.adoption_pct != null)
    .map((d) => ({ axis: d.department, value: d.adoption_pct }));
  const functions = topSlices(
    (breakdown?.business_functions ?? []).map((f) => ({ name: label(FUNCTION_LABEL, f.key), value: f.tasks })),
  );
  if (error) return <p role="alert">{error}</p>;
  if (!r || !summary) return <p role="status">Loading Cowork details…</p>;

  return (
    <div className="space-y-8">
      <p className="muted text-sm">Cowork counts everyone who started a task, including former licence holders.
        Weekly and department percentages compare these counts with current assignments and can exceed 100%.
        The gauge counts current licence holders only.</p>

      <div className="grid gap-5 sm:grid-cols-2 lg:grid-cols-4">
        <KpiCard label="Licensed people" info="People in the latest Copilot licence snapshot." value={r.licensed_users.toLocaleString()} hint="Latest licence snapshot" />
        <KpiCard
          label="People using Cowork" info="People who started at least one Cowork task in the period."
          value={summary?.people.toLocaleString() ?? "—"}
          hint="All task owners in the selection"
        />
        <KpiCard
          label="Tasks per person" info="Cowork tasks divided by the people who used it in the period."
          value={summary?.tasks_per_person != null ? summary.tasks_per_person.toLocaleString() : "—"}
          hint="Among people who used Cowork"
        />
        <KpiCard
          label="Scheduled runs" info="Share of tasks Cowork ran on a schedule rather than ones someone typed."
          value={sharePct(summary?.scheduled_pct)}
          hint="Share of tasks Cowork ran on a schedule"
        />
      </div>

      {/* Asked for alongside the adoption figures: how often people were
          plainly frustrated with Copilot. It loads itself and says its own
          scope, because it counts every Copilot app while the rest of this
          page counts Cowork tasks. */}
      <FrustrationShareCard />

      <div className="grid gap-6 lg:grid-cols-3">
        <ChartCard className="lg:col-span-2" title="People using Cowork each week" info="Bars: how many different people used Cowork each week (weeks start on Monday). Line: that number as a share of licensed people." subtitle="Bars: people; line: share of licensed people">
          {weekly.length === 0 ? (
            <p className="text-sm text-slate-500 dark:text-slate-400">No Cowork use in this period.</p>
          ) : (
            <ResponsiveContainer width="100%" height={260}>
              <ComposedChart data={weekly} margin={{ left: 0, right: 8, top: 4 }}>
                <CartesianGrid strokeDasharray="3 3" vertical={false} stroke="#e2e8f0" />
                <XAxis dataKey="label" stroke="#94a3b8" fontSize={11} />
                <YAxis yAxisId="people" allowDecimals={false} stroke="#94a3b8" fontSize={11} />
                <YAxis yAxisId="pct" orientation="right" unit="%" stroke="#94a3b8" fontSize={11} />
                <Tooltip content={<ChartTooltip lines={["adoption_pct"]} />} />
                <Legend content={<ChartLegend items={[{name:"People",fill:seriesFill(0,2)},{name:"Adoption %",fill:CHART_COLORS[7],line:true,dashed:true}]} />} />
                <Bar yAxisId="people" dataKey="people" name="People" fill={seriesFill(0,2)} radius={[4, 4, 0, 0]} />
                <Line yAxisId="pct" dataKey="adoption_pct" name="Adoption %" stroke={CHART_COLORS[7]} style={{ filter: "drop-shadow(0 0 1px white)" }} strokeWidth={2} strokeDasharray="5 3" dot />
              </ComposedChart>
            </ResponsiveContainer>
          )}
        </ChartCard>

        <ChartCard
          title="Licensed people using Cowork"
          info="Of everyone holding a Copilot licence today, the share who started at least one Cowork task in the period."
          subtitle="Adoption in this period"
        >
          <Gauge
            value={summary?.adoption_pct ?? null}
            label="of licensed people"
            height={190}
          />
          {summary && r && (
            <dl className="mt-2 grid grid-cols-2 gap-2 text-center">
              {[
                ["Using Cowork", summary.people.toLocaleString()],
                ["Weeks with use", `${weekly.filter((w) => w.people > 0).length}`],
              ].map(([k, v]) => (
                <div key={k} className="rounded-lg bg-slate-50 px-2 py-2 dark:bg-slate-900/40">
                  <dd className="text-lg font-bold tabular-nums text-slate-800 dark:text-slate-100">{v}</dd>
                  <dt className="text-[11px] leading-tight text-slate-500 dark:text-slate-400">{k}</dt>
                </div>
              ))}
            </dl>
          )}
        </ChartCard>
      </div>

      <div className="grid gap-6 lg:grid-cols-3">
        <ChartCard
          className="lg:col-span-2"
          title="Tasks each week"
          info="Cowork tasks each week, split into ones people typed and runs Cowork did on a schedule. Typed tasks show people choosing to use it; scheduled runs keep going on their own."
          subtitle="Typed and scheduled"
        >
          {weekly.length === 0 ? (
            <p className="text-sm text-slate-500 dark:text-slate-400">No Cowork use in this period.</p>
          ) : (
            <ResponsiveContainer width="100%" height={260}>
              <ComposedChart data={weekly} margin={{ left: 0, right: 8, top: 4 }}>
                <CartesianGrid strokeDasharray="3 3" vertical={false} stroke="#e2e8f0" />
                <XAxis dataKey="label" stroke="#94a3b8" fontSize={11} />
                <YAxis allowDecimals={false} stroke="#94a3b8" fontSize={11} />
                <Tooltip content={<ChartTooltip lines={["adoption_pct"]} />} />
                <Legend content={<ChartLegend items={[{name:"Typed",fill:seriesFill(0,2)},{name:"Scheduled runs",fill:seriesFill(5,2)}]} />} />
                <Bar dataKey="typed" name="Typed" stackId="k" fill={seriesFill(0,2)} />
                <Bar dataKey="scheduled" name="Scheduled runs" stackId="k" fill={seriesFill(5,2)} radius={[4, 4, 0, 0]} />
              </ComposedChart>
            </ResponsiveContainer>
          )}
        </ChartCard>

        <ChartCard
          title="Business functions"
          info="Which part of the business each analysed task served, as classified by Azure OpenAI."
          subtitle="Analysed tasks"
        >
          <Donut slices={functions} />
        </ChartCard>
      </div>

      {deptAdoption.length >= 3 && (
        <ChartCard
          title="Adoption by department"
          info={`Share of each department's licensed people who used Cowork in the period. Departments with fewer than ${r?.min_group ?? 5} licensed people are grouped together.`}
          subtitle="Further out means more of the department uses Cowork"
        >
          <PercentRadar points={deptAdoption} name="Adoption %" height={300} />
        </ChartCard>
      )}

      <div className="card overflow-hidden">
        <div className="border-b border-slate-100 px-5 py-4 dark:border-slate-700">
          <h3 className="text-sm font-semibold text-slate-700 dark:text-slate-200">Departments<InfoTip>Licensed people, people using Cowork and tasks per department. Departments with fewer than {r.min_group} licensed people are grouped together.</InfoTip></h3>
          <p className="text-xs text-slate-400 dark:text-slate-500">
            Average brief quality is shown only where at least {r?.min_group ?? 5} people used Cowork.
          </p>
        </div>
        <table className="w-full text-sm">
          <thead>
            <tr className="text-left text-xs text-slate-500 dark:text-slate-400">
              <th className="px-5 py-2 font-medium">Department</th>
              <th className="px-3 py-2 text-right font-medium">Licensed</th>
              <th className="px-3 py-2 text-right font-medium">Using Cowork</th>
              <th className="px-3 py-2 font-medium">Adoption</th>
              <th className="px-3 py-2 text-right font-medium">Tasks</th>
              <th className="px-5 py-2 text-right font-medium">Average brief</th>
            </tr>
          </thead>
          <tbody>
            {(r?.departments ?? []).map((d) => (
              <tr key={d.department} className="border-t border-slate-100 dark:border-slate-700">
                <td className="px-5 py-2 text-slate-800 dark:text-slate-100">
                  {d.department}
                  {d.departments ? (
                    <span className="ml-1 text-xs text-slate-400">({d.departments} grouped)</span>
                  ) : null}
                </td>
                <td className="px-3 py-2 text-right tabular-nums">{d.licensed.toLocaleString()}</td>
                <td className="px-3 py-2 text-right tabular-nums">{d.active.toLocaleString()}</td>
                <td className="px-3 py-2">
                  {d.adoption_pct == null ? (
                    <span className="text-slate-400">—</span>
                  ) : (
                    <span className="inline-flex items-center gap-2">
                      <span className="h-1.5 w-16 rounded-full bg-slate-100 dark:bg-slate-700">
                        <span className="block h-1.5 rounded-full bg-brand-500" style={{ width: `${Math.min(100, d.adoption_pct)}%` }} />
                      </span>
                      <span className="tabular-nums">{sharePct(d.adoption_pct)}</span>
                    </span>
                  )}
                </td>
                <td className="px-3 py-2 text-right tabular-nums">{d.tasks.toLocaleString()}</td>
                <td className="px-5 py-2 text-right">
                  <ScoreTag score={d.average_score == null ? null : Math.round(d.average_score * 10) / 10} compact />
                </td>
              </tr>
            ))}
            {(r?.departments ?? []).length === 0 && (
              <tr>
                <td colSpan={6} className="px-5 py-4 text-sm text-slate-500 dark:text-slate-400">
                  No departments yet.
                </td>
              </tr>
            )}
          </tbody>
        </table>
      </div>

      <div className="grid gap-6 lg:grid-cols-3">
        {trendKeys.map((t) => (
          <ChartCard key={t} title={`${TREND[t].mark} ${TREND[t].word} use cases`} info={`Use cases compared on the number of people using them in the last four weeks against the four weeks before. Only use cases at least ${r?.use_case_min_people ?? 5} people do are shown.`} subtitle="Last four weeks against the four before">
            {(r?.trends[t] ?? []).length === 0 ? (
              <p className="text-sm text-slate-500 dark:text-slate-400">None in this period.</p>
            ) : (
              <ul className="space-y-1.5 text-sm">
                {r!.trends[t].map((u) => (
                  <li key={u.name} className="flex justify-between gap-3">
                    <span className="truncate text-slate-800 dark:text-slate-100">{u.name}</span>
                    <span className="whitespace-nowrap text-xs tabular-nums text-slate-500 dark:text-slate-400">
                      {u.people} people · {u.tasks} tasks
                    </span>
                  </li>
                ))}
              </ul>
            )}
          </ChartCard>
        ))}
      </div>
    </div>
  );
}
