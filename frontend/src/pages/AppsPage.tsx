import { useEffect, useMemo, useState } from "react";
import { Area, Bar, ComposedChart, Line, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { api } from "../api/client";
import type { AppTrendReport } from "../api/types";
import AdoptionControls, { SegmentedButtons, type AdoptionMeasure } from "../components/AdoptionControls";
import AppTrendLabel from "../components/AppTrendLabel";
import ChartCard from "../components/ChartCard";
import { CHART_COLORS } from "../components/chartTheme";
import ChartTooltip from "../components/ChartTooltip";
import EmptyState from "../components/EmptyState";
import FilterBar from "../components/FilterBar";
import MultiSelect, { type Option } from "../components/MultiSelect";
import { metricsQuery, useFilters } from "../filters/FiltersContext";
import { appTrendPanels, type AppTrendSort } from "../lib/appTrends";
import { fmtMonth } from "../lib/format";
import { monthCoverageLabel } from "../lib/monthlyCoverage";

const PROMPTS = CHART_COLORS[0];
const CONVERSATIONS = CHART_COLORS[3];
const TREND = "#64748b";

export default function AppsPage() {
  const filters = useFilters();
  const [measure, setMeasure] = useState<AdoptionMeasure>("prompts");
  const [sort, setSort] = useState<AppTrendSort>("usage");
  const [result, setResult] = useState<{ query: string; report: AppTrendReport | null }>();
  const [offices, setOffices] = useState<string[]>([]);
  const [chatTypes, setChatTypes] = useState<string[]>([]);
  const [options, setOptions] = useState<{ offices: string[]; chat_types: Option[] }>();
  const params = new URLSearchParams(metricsQuery(filters));
  offices.forEach((office) => params.append("office", office));
  chatTypes.forEach((kind) => params.append("chat_type", kind));
  const query = params.size ? `?${params}` : "";
  const activeCount = filters.activeCount + offices.length + chatTypes.length;

  useEffect(() => {
    let active = true;
    api<{ offices: string[]; chat_types: Option[] }>("/metrics/usage/app-trends/options").then(
      (data) => { if (active) setOptions(data); },
      () => { /* Base filters still work if these choices are unavailable. */ },
    );
    return () => { active = false; };
  }, []);

  useEffect(() => {
    let active = true;
    setResult(undefined);
    api<AppTrendReport>(`/metrics/usage/app-trends${query}`).then(
      (report) => { if (active) setResult({ query, report }); },
      () => { if (active) setResult({ query, report: null }); },
    );
    return () => { active = false; };
  }, [query]);

  const current = result?.query === query ? result : undefined;
  const report = current?.report;
  const panels = useMemo(() => report ? appTrendPanels(report, measure, sort) : [], [report, measure, sort]);
  const months = report?.monthly_coverage ?? [];
  const coverage = new Map(months.map((row) => [row.month, row]));
  const firstMonth = months[0]?.month;
  const lastMonth = months[months.length - 1]?.month;
  const monthLabel = firstMonth && lastMonth
    ? firstMonth === lastMonth ? fmtMonth(firstMonth) : `${fmtMonth(firstMonth)} to ${fmtMonth(lastMonth)}`
    : "Selected months";
  const measureLabel = measure === "prompts" ? "Prompts" : "Conversations";

  return (
    <div className="space-y-8">
      <header>
        <h1 className="text-2xl font-bold">By app</h1>
        <p className="mt-1 text-sm text-slate-500 dark:text-slate-400">
          Compare how people use Copilot across Microsoft 365 apps. Only activity with a recorded date is charted.
        </p>
      </header>

      <FilterBar
        afterDates={<AdoptionControls measure={measure} onMeasure={setMeasure} />}
        extraActiveCount={offices.length + chatTypes.length}
        onResetExtra={() => { setOffices([]); setChatTypes([]); }}
        extraFilters={<>
          <MultiSelect label="Office" allLabel="All offices" options={(options?.offices ?? []).map((office) => ({ value: office, label: office }))} selected={offices} onChange={setOffices} />
          <MultiSelect label="Chat type" allLabel="All chat types" options={options?.chat_types ?? []} selected={chatTypes} onChange={setChatTypes} />
        </>}
      />

      {!current && <p role="status" className="muted text-sm">Loading app trends…</p>}
      {current && !report && (
        <p role="alert" className="card p-5 text-sm">Could not load app trends. Reload to try again.</p>
      )}
      <EmptyState show={!!report && panels.length === 0 && activeCount === 0} what="dated Copilot activity" />
      {report && panels.length === 0 && activeCount > 0 && (
        <p className="card p-5 text-sm">No dated Copilot activity was recorded for this selection. Widen the dates or clear a filter.</p>
      )}
      {panels.length > 0 && (
        <ChartCard
          id="app-trends"
          size="section"
          title="Conversations & prompts by app"
          subtitle={`Monthly trend per app · ${monthLabel}`}
          action={<SegmentedButtons<AppTrendSort>
            label="Sort apps"
            value={sort}
            options={[{ value: "usage", label: `By ${measureLabel.toLowerCase()}` }, { value: "name", label: "App A–Z" }]}
            onChange={setSort}
          />}
        >
          <div className="mb-4 flex flex-wrap items-center gap-x-4 gap-y-2 text-xs text-slate-600 dark:text-slate-300">
            <span className="flex items-center gap-1.5"><span aria-hidden className="h-2 w-2 rounded-sm" style={{ background: PROMPTS }} />Prompts</span>
            <span className="flex items-center gap-1.5"><span aria-hidden className="h-2 w-2 rounded-sm" style={{ background: CONVERSATIONS }} />Conversations</span>
            <span className="flex items-center gap-1.5"><span aria-hidden className="w-4 border-t-2 border-dashed border-slate-500" />Trend (fitted from full months)</span>
            <span>Charts use their own scales. Gaps in the recorded series mean activity is unknown.</span>
          </div>
          <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-3">
            {panels.map(({ app, points, total }) => {
              const oneMonth = points.length === 1;
              return (
                <article key={app} aria-label={`${app} usage`} className="min-w-0 rounded-lg border border-slate-200 p-3 dark:border-slate-700">
                  <div className="mb-2 flex items-center justify-between gap-3">
                    <h3 className="min-w-0 text-sm font-semibold"><AppTrendLabel app={app} /></h3>
                    <span title={`Total ${measureLabel.toLowerCase()} recorded`} className="muted shrink-0 text-xs tabular-nums">
                      {total.toLocaleString()}
                    </span>
                  </div>
                  <ResponsiveContainer width="100%" height={116}>
                    <ComposedChart data={points} margin={{ top: 4, right: 12, bottom: 0, left: 12 }} accessibilityLayer>
                      <XAxis dataKey="month" tickFormatter={fmtMonth} interval="preserveStartEnd" minTickGap={22} tickLine={false} axisLine={false} height={17} stroke="#64748b" fontSize={9} />
                      <YAxis hide allowDecimals={false} />
                      <Tooltip<number | string, string> content={(props) => {
                        const month = String(props.label ?? "");
                        return <ChartTooltip {...props} payload={props.payload?.filter((entry) => entry.type !== "none")} label={`${fmtMonth(month)} · ${monthCoverageLabel(coverage.get(month))}`} lines={["trend"]} />;
                      }} />
                      {oneMonth ? <Bar dataKey="prompts" name="Prompts" fill={PROMPTS} maxBarSize={32} isAnimationActive={false} />
                        : <Area type="monotone" dataKey="prompts" name="Prompts" stroke={PROMPTS} fill={PROMPTS} fillOpacity={0.15} strokeWidth={3} isAnimationActive={false} />}
                      {oneMonth ? <Bar dataKey="conversations" name="Conversations" fill={CONVERSATIONS} maxBarSize={32} isAnimationActive={false} />
                        : <Area type="monotone" dataKey="conversations" name="Conversations" stroke={CONVERSATIONS} fill={CONVERSATIONS} fillOpacity={0.25} strokeWidth={1.5} isAnimationActive={false} />}
                      {!oneMonth && <Bar dataKey="isolatedPrompts" tooltipType="none" fill={PROMPTS} maxBarSize={10} isAnimationActive={false} />}
                      {!oneMonth && <Bar dataKey="isolatedConversations" tooltipType="none" fill={CONVERSATIONS} maxBarSize={10} isAnimationActive={false} />}
                      <Line dataKey="trend" name={`${measureLabel} trend`} stroke={TREND} strokeDasharray="4 3" strokeWidth={1.5} dot={false} connectNulls isAnimationActive={false} />
                    </ComposedChart>
                  </ResponsiveContainer>
                </article>
              );
            })}
          </div>
        </ChartCard>
      )}
    </div>
  );
}
