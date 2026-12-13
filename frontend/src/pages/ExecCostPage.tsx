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
import type { ExecCosts } from "../api/types";
import ChartCard from "../components/ChartCard";
import ChartTooltip from "../components/ChartTooltip";
import ChartLegend from "../components/ChartLegend";
import FilterBar from "../components/FilterBar";
import KpiCard from "../components/KpiCard";
import SourceNote from "../components/SourceNote";
import ValueScenario from "../components/ValueScenario";
import { currencies } from "../lib/valueScenario";
import { CHART_COLORS, seriesFill } from "../components/chartTheme";
import { metricsQuery, useFilters } from "../filters/FiltersContext";
import { fmtCredits, fmtMonth, fmtMoney, fmtPrice } from "../lib/format";
import { UNAVAILABLE, UNAVAILABLE_HINT, unavailableNote } from "../lib/promptsOnly";

export default function ExecCostPage() {
  const filters = useFilters();
  const query = metricsQuery({ ...filters, users: [], departments: [], countries: [], managers: [], apps: [] });
  return (
    <div className="space-y-8">
      <ValueScenario />
      <div>
        <h2 className="text-xl font-bold">Cowork cost detail</h2>
        <p className="mt-1 text-sm text-slate-600 dark:text-slate-300">
          Dates and task type filter organisation-wide Cowork detail, not your scenarios.
          Person, department, country, manager and app selections don’t apply.
          Azure Copilot spend is broader than Cowork and may cover the same credits. Don’t add the two.
        </p>
      </div>
      <FilterBar showPeople={false} appScope="cowork" />
      <CoworkCosts key={query} query={query} />
    </div>
  );
}

function CoworkCosts({ query }: { query: string }) {
  const [r, setR] = useState<ExecCosts | null>(null);
  const [loaded, setLoaded] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let active = true;
    (async () => {
      try {
        const res = await api<ExecCosts>(`/metrics/exec/costs${query}`);
        if (!active) return;
        setR(res);
        setError(null);
      } catch (e) {
        if (active) setError(e instanceof Error ? e.message : "Couldn't load costs");
      } finally {
        if (active) setLoaded(true);
      }
    })();
    return () => {
      active = false;
    };
  }, [query]);

  const code = r?.price.currency?.trim().toUpperCase() ?? "";
  const cur = currencies.includes(code) ? code : null;
  const azureCode = r?.azure.currency?.trim() || "currency unknown";
  const hasCredits = (r?.credits ?? 0) > 0;
  const hasAzure = (r?.azure.copilot_total ?? 0) > 0;
  const monthly = (r?.monthly ?? []).map((m) => ({ ...m, label: fmtMonth(m.month) }));

  return (
    <div className="space-y-8">
      {!loaded && <p role="status">Loading Cowork costs…</p>}
      {r && (hasCredits || hasAzure) && <div>
        <p className="mt-1 text-sm text-slate-500 dark:text-slate-400">
          What Cowork costs, by month, department and use case. Nobody is named; departments with fewer
          than {r.min_group} people using Cowork are grouped together.
        </p>
          <SourceNote tone="preview" className="mt-3 max-w-3xl">
            Credit figures come from Microsoft&rsquo;s Copilot cost management API, which is a preview
            release. Microsoft can change it without notice, and what it reports can change with it.
          </SourceNote>
      </div>}

      {error && (
        <div role="alert" className="rounded-lg bg-red-50 px-3 py-2 text-sm text-red-700 dark:bg-red-950 dark:text-red-300">
          {error}
        </div>
      )}

      {loaded && !error && !hasCredits && !hasAzure && (
        <div className="card p-6">
          <h2 className="text-lg font-semibold text-slate-800 dark:text-slate-100">No cost data yet</h2>
          <p className="mt-1 text-sm text-slate-500 dark:text-slate-400">
            Costs appear once Microsoft has reported the Copilot Credits people used, or once Azure
            cost is connected in Settings.
          </p>
        </div>
      )}

      {r && (hasCredits || hasAzure) && (
        <>
          {hasAzure && <p>Azure Copilot spend · {azureCode}: {r.azure.copilot_total.toLocaleString()} (not split by task type)</p>}
          {hasCredits ? <div className="grid gap-5 sm:grid-cols-2 lg:grid-cols-4">
            <KpiCard label="Credits used" info="Copilot Credits for Cowork, read from Microsoft's own billing. Microsoft bills credits per person per day, so every per-task figure under this total is an estimate. Money uses the price per credit shown below." value={fmtCredits(r.credits)} hint={cur && r.cost != null ? `Estimate: ${fmtMoney(r.cost, cur)} (${cur})` : undefined} />
            <KpiCard
              label="Credits per person" info="Credits divided by the people with costed tasks in the period."
              value={fmtCredits(r.credits_per_person)}
              hint={`${r.people.toLocaleString()} people with costed tasks`}
            />
            <KpiCard label="Credits per task" info="Credits divided by the costed tasks in the period. An estimate: Microsoft reports credits per billing session, not per task." value={fmtCredits(r.credits_per_task)} hint={`${r.tasks.toLocaleString()} costed tasks`} />
            <KpiCard
              label="Spent on runs that found nothing"
              value={UNAVAILABLE}
              hint={UNAVAILABLE_HINT}
              info={unavailableNote("Credits spent on runs that found nothing")}
            />
          </div> : <p>No Cowork credits reported for these filters.</p>}

          {hasCredits && !cur && <p>Credit price currency unknown. Monetary estimates are unavailable.</p>}
          {hasCredits && cur && r.price.price != null && (
            <p className="text-xs text-slate-500 dark:text-slate-400">
              Estimates in {cur} at {fmtPrice(r.price.price, cur)} a credit
              {r.price.source === "settings"
                ? ", as set in Settings."
                : r.price.source === "implied"
                  ? ", implied by Copilot spend in Azure over pay-as-you-go credits."
                  : " — Microsoft's pay-as-you-go list price."}{" "}
              Below organisation level, credits are estimates: each person&rsquo;s credits
              for a day, shared equally between their tasks for that day.
            </p>
          )}

          {monthly.length > 0 && (
            <ChartCard title="By month" info="Bars: estimated Cowork credits per month. Line: Copilot spend billed through Azure, when Azure cost is connected." subtitle="Estimated credits, and Copilot spend in Azure">
              <ResponsiveContainer width="100%" height={260}>
                <ComposedChart data={monthly} margin={{ left: 0, right: 8, top: 4 }}>
                  <CartesianGrid strokeDasharray="3 3" vertical={false} stroke="#e2e8f0" />
                  <XAxis dataKey="label" stroke="#94a3b8" fontSize={11} />
                  <YAxis yAxisId="credits" stroke="#94a3b8" fontSize={11} />
                  <YAxis yAxisId="money" orientation="right" stroke="#94a3b8" fontSize={11} />
                  <Tooltip content={<ChartTooltip lines={["azure_copilot"]} />} />
                  <Legend content={<ChartLegend items={[...(hasCredits?[{name:"Credits",fill:seriesFill(0,hasAzure?2:1)}]:[]),...(hasAzure?[{name:`Azure Copilot spend (${azureCode})`,fill:CHART_COLORS[7],line:true,dashed:true}]:[])]} />} />
                  {hasCredits && <Bar yAxisId="credits" dataKey="credits" name="Credits" fill={seriesFill(0, hasAzure ? 2 : 1)} radius={[4, 4, 0, 0]} />}
                  {hasAzure && (
                    <Line
                      yAxisId="money"
                      dataKey="azure_copilot"
                      name={`Azure Copilot spend (${azureCode})`}
                      stroke={CHART_COLORS[7]} style={{ filter: "drop-shadow(0 0 1px white)" }}
                      strokeWidth={2}
                      strokeDasharray="5 3"
                      dot
                    />
                  )}
                </ComposedChart>
              </ResponsiveContainer>
            </ChartCard>
          )}

          {hasCredits && <div className="grid gap-6 lg:grid-cols-2">
            <div className="card overflow-x-auto">
              <div className="border-b border-slate-100 px-5 py-4 dark:border-slate-700">
                <h3 className="text-sm font-semibold text-slate-700 dark:text-slate-200">By department<InfoTip>Estimated credits per department. Departments with fewer than {r.min_group} people using Cowork are grouped together.</InfoTip></h3>
              </div>
              <table className="w-full text-sm">
                <thead>
                  <tr className="text-left text-xs text-slate-500 dark:text-slate-400">
                    <th className="px-5 py-2 font-medium">Department</th>
                    <th className="px-3 py-2 text-right font-medium">People</th>
                    <th className="px-3 py-2 text-right font-medium">Credits</th>
                    <th className="px-5 py-2 text-right font-medium">Per person</th>
                  </tr>
                </thead>
                <tbody>
                  {r.departments.map((d) => (
                    <tr key={d.department} className="border-t border-slate-100 dark:border-slate-700">
                      <td className="px-5 py-2 text-slate-800 dark:text-slate-100">
                        {d.department}
                        {d.departments ? <span className="ml-1 text-xs text-slate-400">({d.departments} grouped)</span> : null}
                      </td>
                      <td className="px-3 py-2 text-right tabular-nums">{d.people.toLocaleString()}</td>
                      <td className="px-3 py-2 text-right tabular-nums">{fmtCredits(d.credits)} credits{cur && d.cost != null ? ` (≈ ${fmtMoney(d.cost, cur)})` : ""}</td>
                      <td className="px-5 py-2 text-right tabular-nums">{fmtCredits(d.credits_per_person)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>

            <div className="card overflow-x-auto">
              <div className="border-b border-slate-100 px-5 py-4 dark:border-slate-700">
                <h3 className="text-sm font-semibold text-slate-700 dark:text-slate-200">By use case<InfoTip>{`Estimated credits per use case, for use cases at least ${r?.use_case_min_people ?? 5} people do.`}</InfoTip></h3>
                <p className="text-xs text-slate-400 dark:text-slate-500">Use cases done by at least {r?.use_case_min_people ?? 5} people</p>
              </div>
              <table className="w-full text-sm">
                <thead>
                  <tr className="text-left text-xs text-slate-500 dark:text-slate-400">
                    <th className="px-5 py-2 font-medium">Use case</th>
                    <th className="px-3 py-2 text-right font-medium">People</th>
                    <th className="px-5 py-2 text-right font-medium">Credits</th>
                  </tr>
                </thead>
                <tbody>
                  {r.use_cases.slice(0, 15).map((u) => (
                    <tr key={u.name} className="border-t border-slate-100 dark:border-slate-700">
                      <td className="max-w-[18rem] truncate px-5 py-2 text-slate-800 dark:text-slate-100" title={u.name}>
                        {u.name}
                      </td>
                      <td className="px-3 py-2 text-right tabular-nums">{u.people.toLocaleString()}</td>
                      <td className="px-5 py-2 text-right tabular-nums">{fmtCredits(u.credits)} credits{cur && u.cost != null ? ` (≈ ${fmtMoney(u.cost, cur)})` : ""}</td>
                    </tr>
                  ))}
                  {r.use_cases.length === 0 && (
                    <tr>
                      <td colSpan={3} className="px-5 py-4 text-sm text-slate-500 dark:text-slate-400">
                        No shared use cases with costs yet.
                      </td>
                    </tr>
                  )}
                </tbody>
              </table>
            </div>
          </div>}
        </>
      )}
    </div>
  );
}
