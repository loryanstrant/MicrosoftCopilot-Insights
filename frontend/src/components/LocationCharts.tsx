import { lazy, Suspense } from "react";
import {
  Bar, BarChart, Cell, Legend, Pie, PieChart, ResponsiveContainer, Tooltip, XAxis, YAxis,
} from "recharts";
import AppTrendLabel from "./AppTrendLabel";
import ChartCard from "./ChartCard";
import ChartTooltip from "./ChartTooltip";
import type { SourceReporting } from "../api/sourceComparison";

const LocationSunburst = lazy(() => import("./LocationSunburst"));
const COLORS = ["#2f5ae0", "#22c55e", "#f59e0b", "#a855f7", "#ef4444", "#06b6d4"];

export type LocationMeasure = "prompts" | "conversations";
export interface LocationCount { name: string; prompts: number; conversations: number }
export interface LocationReport {
  source_reporting?: SourceReporting;
  apps: (LocationCount & { chat_type: string })[];
  conversation_locations: LocationCount[];
  teams_locations: LocationCount[];
  file_locations: LocationCount[];
  app_options: string[];
  offices: string[];
}

const metricLabel = (measure: LocationMeasure) => measure === "prompts" ? "Prompts" : "Conversations";

function ChartData({ rows, measure }: { rows: LocationCount[]; measure: LocationMeasure }) {
  return (
    <ul className="sr-only">
      {rows.map((row, i) => <li key={i}>{row.name}: {row[measure].toLocaleString()} {measure}</li>)}
    </ul>
  );
}

function AppBreakdown({ rows, measure }: { rows: LocationReport["apps"]; measure: LocationMeasure }) {
  const apps = new Map<string, { chatType: string; count: number }[]>();
  for (const row of rows) {
    const bucket = { chatType: row.chat_type, count: row[measure] };
    const counts = apps.get(row.name);
    if (counts) counts.push(bucket);
    else apps.set(row.name, [bucket]);
  }
  const showCount = (count: number) => `${count.toLocaleString()} ${count === 1 ? measure.slice(0, -1) : measure}`;
  const summaryStyle = "cursor-pointer rounded-md px-2 py-1 focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-brand-500";
  return (
    <details className="text-sm text-slate-700 dark:text-slate-200">
      <summary className={`${summaryStyle} font-medium`}>Explore app breakdown</summary>
      <ul className="mt-1 space-y-1 pl-4">
        {[...apps].map(([name, counts]) => (
          <li key={name}>
            <details>
              <summary className={summaryStyle}><AppTrendLabel app={name} />: {showCount(counts.reduce((sum, row) => sum + row.count, 0))}</summary>
              <ul className="space-y-1 py-1 pl-6 tabular-nums">
                {counts.map(({ chatType, count }) => <li key={chatType}>{chatType}: {showCount(count)}</li>)}
              </ul>
            </details>
          </li>
        ))}
      </ul>
    </details>
  );
}

function LocationBars({ title, rows, measure, empty = "No data." }: { title: string; rows: LocationCount[]; measure: LocationMeasure; empty?: string }) {
  const data = rows.map((r) => ({ name: r.name, value: r[measure] }));
  return (
    <ChartCard title={title} subtitle={metricLabel(measure)}>
      {rows.length === 0 ? (
        <div className="px-4 py-10 text-center text-sm text-slate-500 dark:text-slate-400">{empty}</div>
      ) : (
        <>
          <ChartData rows={rows} measure={measure} />
          <ResponsiveContainer width="100%" height={260}>
            <BarChart data={data} layout="vertical" margin={{ left: 10, right: 12, top: 4 }}>
              <XAxis type="number" tick={{ fontSize: 11 }} stroke="#94a3b8" allowDecimals={false} />
              <YAxis type="category" dataKey="name" tick={{ fontSize: 10 }} stroke="#94a3b8" width={140} />
              <Tooltip cursor={{ fill: "rgba(59,110,245,0.06)" }} content={<ChartTooltip />} />
              <Bar dataKey="value" name={metricLabel(measure)} fill={COLORS[0]} radius={[0, 6, 6, 0]} isAnimationActive={false} />
            </BarChart>
          </ResponsiveContainer>
        </>
      )}
    </ChartCard>
  );
}

export default function LocationCharts({ report, measure }: { report: LocationReport; measure: LocationMeasure }) {
  const split = report.conversation_locations.map((row) => ({ name: row.name, value: row[measure] }));
  return (
    <>
      <div className="grid gap-6 lg:grid-cols-2">
        <ChartCard title="App → chat type" subtitle="How each surface breaks down (sunburst)">
          {report.apps.length === 0 ? (
            <div className="py-16 text-center text-sm text-slate-400">No data.</div>
          ) : (
            <>
              <AppBreakdown rows={report.apps} measure={measure} />
              <Suspense fallback={<p role="status" className="py-16 text-center text-sm">Loading chart…</p>}>
                <LocationSunburst rows={report.apps} measure={measure} colors={COLORS} />
              </Suspense>
            </>
          )}
        </ChartCard>
        <ChartCard title="Conversation location" subtitle="App vs Chat">
          <ChartData rows={report.conversation_locations} measure={measure} />
          <ResponsiveContainer width="100%" height={260}>
            <PieChart>
              <Pie data={split} dataKey="value" nameKey="name" outerRadius={90} isAnimationActive={false}>
                {split.map((row, i) => <Cell key={row.name} fill={COLORS[i % COLORS.length]} />)}
              </Pie>
              <Legend />
              <Tooltip content={<ChartTooltip />} />
            </PieChart>
          </ResponsiveContainer>
        </ChartCard>
      </div>
      <div className="grid gap-6 lg:grid-cols-2">
        <LocationBars title="Top Teams locations" rows={report.teams_locations} measure={measure}
          empty="No Teams location context is recorded for the selected prompts. Teams usage can still appear in app totals; chat, channel or meeting cannot be inferred from the app alone." />
        <LocationBars title="Top file locations" rows={report.file_locations} measure={measure} />
      </div>
    </>
  );
}
