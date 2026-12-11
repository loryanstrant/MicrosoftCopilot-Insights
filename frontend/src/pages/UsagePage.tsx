import { useEffect, useMemo, useState } from "react";
import { Area, Bar, BarChart, ComposedChart, Legend, Line, PolarAngleAxis, PolarGrid, PolarRadiusAxis, Radar, RadarChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { api } from "../api/client";
import type { AppTrendReport } from "../api/types";
import type { SourceReporting } from "../api/sourceComparison";
import UsageSourceNote from "../components/UsageSourceNote";
import AdoptionControls, { SegmentedButtons, type AdoptionMeasure } from "../components/AdoptionControls";
import AppTrendLabel from "../components/AppTrendLabel";
import ChartCard from "../components/ChartCard";
import { CHART_COLORS } from "../components/chartTheme";
import ChartTooltip from "../components/ChartTooltip";
import EmptyState from "../components/EmptyState";
import FilterBar from "../components/FilterBar";
import DataTable, { type Column } from "../components/DataTable";
import ExportButton from "../components/ExportButton";
import MultiSelect from "../components/MultiSelect";
import { metricsQuery, useFilters } from "../filters/FiltersContext";
import { appTrendPanels, type AppTrendSort } from "../lib/appTrends";
import { copilotAppName } from "../lib/copilotApps";
import { fmtDate, fmtMonth, num1 } from "../lib/format";
import { useTheme } from "../theme/ThemeContext";
import { emptyMonthLabel, monthCoverageLabel, partlyReadMonth } from "../lib/monthlyCoverage";

const PROMPTS = CHART_COLORS[0];
const CONVERSATIONS = CHART_COLORS[3];
const TREND = "#64748b";

type Counts = { prompts: number; conversations: number; avg: number };
type AppRow = Counts & { app_name: string; users: number; last_use: string };
type UserRow = Counts & { user_id: string; name: string; department: string | null; days_since_last: number };
type Profile = { department: string; app: string; prompts: number; conversations: number };
type UsageDetail = AppTrendReport & {
  source_reporting?: SourceReporting;
  apps: AppRow[];
  users: UserRow[];
  engagement: { category: string; users: number }[];
  profile: Profile[];
};
const counts = <T extends Counts>(): Column<T>[] => [
  { key: "prompts", header: "Prompts", type: "number", align: "right", accessor: (r) => r.prompts, filterable: false },
  { key: "conversations", header: "Conversations", type: "number", align: "right", accessor: (r) => r.conversations, filterable: false },
  { key: "avg", header: "Avg / conv.", type: "number", align: "right", accessor: (r) => r.avg, render: (r) => num1(r.avg), filterable: false },
];
const APP_COLUMNS: Column<AppRow>[] = [
  { key: "app_name", header: "App", accessor: (r) => copilotAppName(r.app_name), render: (r) => <AppTrendLabel app={r.app_name} /> },
  ...counts<AppRow>(),
  { key: "users", header: "Users", type: "number", align: "right", accessor: (r) => r.users, filterable: false },
  { key: "last_use", header: "Last use", className: "whitespace-nowrap", type: "date", align: "right", accessor: (r) => r.last_use, render: (r) => fmtDate(r.last_use), filterable: false },
];
const USER_COLUMNS: Column<UserRow>[] = [
  { key: "name", header: "User", accessor: (r) => r.name },
  { key: "department", header: "Department", className: "whitespace-nowrap", accessor: (r) => r.department, filter: "select" },
  ...counts<UserRow>(),
  { key: "days_since_last", header: "Days since last", type: "number", align: "right", accessor: (r) => r.days_since_last, filterable: false },
];
const CHAT_TYPES = ["Work", "Web", "Temporary"].map((value) => ({ value, label: value }));

export default function UsagePage() {
  const filters = useFilters();
  const { theme } = useTheme();
  const [measure, setMeasure] = useState<AdoptionMeasure>("prompts");
  const [sort, setSort] = useState<AppTrendSort>("usage");
  const [result, setResult] = useState<{ query: string; report: UsageDetail | null }>();
  const [offices, setOffices] = useState<string[]>([]);
  const [chatTypes, setChatTypes] = useState<string[]>([]);
  const [options, setOptions] = useState<{ apps: string[]; offices: string[]; includeExcluded: boolean }>();
  const { includeExcluded } = filters;
  const appOptions = options?.includeExcluded === includeExcluded ? options.apps : [];
  const params = new URLSearchParams(metricsQuery(filters));
  offices.forEach((office) => params.append("office", office));
  chatTypes.forEach((kind) => params.append("chat_type", kind));
  const query = params.size ? `?${params}` : "";
  const activeCount = filters.activeCount + offices.length + chatTypes.length;

  useEffect(() => {
    let active = true;
    const optionsQuery = includeExcluded ? "?include_excluded=true" : "";
    api<{ apps: string[]; offices: string[] }>(`/metrics/usage/detail/options${optionsQuery}`).then(
      (data) => { if (active) setOptions({ ...data, includeExcluded }); },
      () => { /* Other filters still work if these choices are unavailable. */ },
    );
    return () => { active = false; };
  }, [includeExcluded]);

  useEffect(() => {
    let active = true;
    setResult(undefined);
    api<UsageDetail>(`/metrics/usage/detail${query}`).then(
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
  const partMonths = months.map((row) => row.month).filter((month) => partlyReadMonth(coverage.get(month)));
  const firstMonth = months[0]?.month;
  const lastMonth = months[months.length - 1]?.month;
  const monthLabel = firstMonth && lastMonth
    ? firstMonth === lastMonth ? fmtMonth(firstMonth) : `${fmtMonth(firstMonth)} to ${fmtMonth(lastMonth)}`
    : "Selected months";
  const measureLabel = measure === "prompts" ? "Prompts" : "Conversations";
  const profile = report?.profile ?? [];
  const departments = [...new Set(profile.map((r) => r.department))].slice(0, 5);
  const topApps = [...new Set(profile.map((r) => r.app))].slice(0, 6);
  const profileCounts = new Map(profile.map((r) => [JSON.stringify([r.department, r.app]), r[measure]]));
  const radar = topApps.map((app) => ({ app, ...Object.fromEntries(departments.map(
    (dept, i) => [`dept${i}`, profileCounts.get(JSON.stringify([dept, app])) ?? 0],
  )) }));
  const axisInk = theme === "dark" ? "#cbd5e1" : "#475569";

  return (
    <div className="space-y-8">
      <header>
        <h1 className="text-2xl font-bold">Usage</h1>
        <p className="mt-1 text-sm text-slate-500 dark:text-slate-400">
          Per-app and per-user breakdown, plus engagement distribution.
        </p>
      </header>

      <UsageSourceNote source={report?.source_reporting} />

      <FilterBar
        appOptions={[...new Set([...appOptions, ...filters.apps])]}
        afterDates={<AdoptionControls measure={measure} onMeasure={setMeasure} />}
        extraActiveCount={offices.length + chatTypes.length}
        onResetExtra={() => { setOffices([]); setChatTypes([]); }}
        extraFilters={<>
          <MultiSelect label="Office" allLabel="All offices" options={(options?.offices ?? []).map((office) => ({ value: office, label: office }))} selected={offices} onChange={setOffices} />
          <MultiSelect label="Chat type" allLabel="All chat types" options={CHAT_TYPES} selected={chatTypes} onChange={setChatTypes} />
        </>}
      />

      {!current && <p role="status" className="muted text-sm">Loading Usage…</p>}
      {current && !report && (
        <p role="alert" className="card p-5 text-sm">Could not load Usage. Reload to try again.</p>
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
          {partMonths.length > 0 && <p className="mb-4 text-xs muted">
            Only partly read: {partMonths.map(fmtMonth).join(", ")}. ● Read in full, ◐ Partial or Selected days, ○ Unverified (see each month on hover).
          </p>}
          <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-3">
            {panels.map(({ app, points, total }) => {
              const oneMonth = points.length === 1;
              const emptyMonths = new Map(points.flatMap(({ month, conversations }) => {
                const label = emptyMonthLabel(conversations ?? 0, coverage.get(month));
                return label ? [[month, label] as const] : [];
              }));
              return (
                <article key={app} aria-label={`${copilotAppName(app)} usage`} className="min-w-0 rounded-lg border border-slate-200 p-3 dark:border-slate-700">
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
                      <Tooltip<number | string, string> filterNull={false} content={(props) => {
                        const month = String(props.label ?? "");
                        const label = `${fmtMonth(month)} · ${monthCoverageLabel(coverage.get(month))}`;
                        const activity = emptyMonths.get(month);
                        if (props.active && activity) return (
                          <div className="rounded-lg border border-slate-200 bg-white px-3 py-2 text-xs shadow-lg dark:border-slate-700 dark:bg-slate-800">
                            <div className="mb-1 font-medium">{label}</div>
                            {activity === "0 conversations" ? "0 prompts · 0 conversations" : activity}
                          </div>
                        );
                        return <ChartTooltip {...props} payload={props.payload?.filter((entry) => entry.type !== "none" && entry.value != null)} label={label} lines={["trend"]} />;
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
                  {emptyMonths.size > 0 && (
                    <details className="mt-1 text-xs muted">
                      <summary className="cursor-pointer">Empty months ({emptyMonths.size})</summary>
                      <ul className="mt-1 space-y-1">
                        {[...emptyMonths].map(([month, label]) => (
                          <li key={month}>{fmtMonth(month)}: {label}</li>
                        ))}
                      </ul>
                    </details>
                  )}
                </article>
              );
            })}
          </div>
        </ChartCard>
      )}
      {report && <>
        <div className="grid gap-6 lg:grid-cols-2">
          <ChartCard title="Engagement distribution" subtitle="Licensed users by prompt count (trailing 30 days) · all apps and people">
            <ResponsiveContainer width="100%" height={240}>
              <BarChart data={report.engagement} margin={{ left: -20, right: 8, top: 8 }} accessibilityLayer>
                <XAxis dataKey="category" tick={{ fontSize: 11 }} stroke={axisInk} />
                <YAxis tick={{ fontSize: 11 }} stroke={axisInk} allowDecimals={false} />
                <Tooltip content={<ChartTooltip />} />
                <Bar dataKey="users" name="Licensed users" fill={CHART_COLORS[0]} isAnimationActive={false} radius={[6, 6, 0, 0]} />
              </BarChart>
            </ResponsiveContainer>
          </ChartCard>
          <ChartCard title="Usage profile by department" subtitle={`App mix across departments · ${measureLabel}`}>
            {radar.length === 0 ? <p className="muted py-16 text-center text-sm">No department activity in this selection.</p> : (
              <ResponsiveContainer width="100%" height={260}>
                <RadarChart data={radar} outerRadius="68%">
                  <PolarGrid stroke={axisInk} strokeOpacity={0.3} />
                  <PolarAngleAxis dataKey="app" tickFormatter={copilotAppName} tick={{ fontSize: 11, fill: axisInk }} />
                  <PolarRadiusAxis allowDecimals={false} tick={{ fontSize: 10, fill: axisInk }} />
                  <Tooltip<number | string, string> content={(props) => <ChartTooltip {...props} label={copilotAppName(String(props.label ?? ""))} />} />
                  <Legend wrapperStyle={{ fontSize: 11 }} />
                  {departments.map((d, i) => <Radar key={d} name={d} dataKey={`dept${i}`}
                    stroke={CHART_COLORS[i]} fill={CHART_COLORS[i]} fillOpacity={0.12}
                    strokeWidth={2} isAnimationActive={false} />)}
                </RadarChart>
              </ResponsiveContainer>
            )}
          </ChartCard>
        </div>
        <ChartCard title="Usage by app" flush action={<ExportButton path={`/metrics/usage/detail/apps.csv${query}`} filename="usage-by-app.csv" />}>
          <DataTable rows={report.apps} columns={APP_COLUMNS} getRowKey={(r) => r.app_name} filterable
            initialSort={{ key: "prompts", dir: "desc" }} emptyMessage="No app activity in this selection." />
        </ChartCard>
        <ChartCard title="Top users" subtitle="Up to 200 people, ranked by prompts" flush
          action={<ExportButton path={`/metrics/usage/detail/users.csv${query}`} filename="usage-by-user.csv" />}>
          <DataTable rows={report.users} columns={USER_COLUMNS} getRowKey={(r) => r.user_id} filterable
            maxBodyHeight="max(240px, calc(100vh - 24rem))"
            initialSort={{ key: "prompts", dir: "desc" }} emptyMessage="No user activity in this selection." />
        </ChartCard>
      </>}
    </div>
  );
}
