import { lazy, Suspense } from "react";
import ComparisonBars from "./ComparisonBars";
import { Donut } from "./Charts";
import AppTrendLabel from "./AppTrendLabel";
import ChartCard from "./ChartCard";
import type { SourceReporting } from "../api/sourceComparison";
import { copilotAppName } from "../lib/copilotApps";

const LocationSunburst = lazy(() => import("./LocationSunburst"));

export type LocationMeasure = "prompts" | "conversations";
export interface LocationCount { name: string; prompts: number; conversations: number }
export interface LocationReport {
  source_reporting?: SourceReporting;
  apps: (LocationCount & { chat_type: string })[];
  app_totals: LocationCount[];
  conversation_locations: LocationCount[];
  teams_locations: LocationCount[];
  file_locations: LocationCount[];
  app_options: string[];
  offices: string[];
}

const metricLabel = (measure: LocationMeasure) => measure === "prompts" ? "Prompts" : "Conversations";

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
              <summary className={summaryStyle}><AppTrendLabel app={name} /></summary>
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
  const data = rows.map((r, i) => ({ id: String(i), name: r.name, value: r[measure] }));
  const max = Math.max(0, ...data.map((r) => r.value));
  return (
    <ChartCard title={title} subtitle={metricLabel(measure)}>
      {rows.length === 0 ? (
        <div className="px-4 py-10 text-center text-sm text-slate-500 dark:text-slate-400">{empty}</div>
      ) : (
        <ComparisonBars rows={data} scale={max} caption={`Highest shown: ${max.toLocaleString()} ${measure}`}
          format={(v) => v.toLocaleString()} />
      )}
    </ChartCard>
  );
}

export default function LocationCharts({ report, measure }: { report: LocationReport; measure: LocationMeasure }) {
  const split = report.conversation_locations.map((row) => ({ name: row.name, value: row[measure] }));
  return (
    <>
      <LocationBars title="App totals" rows={report.app_totals.map(row => ({ ...row, name: copilotAppName(row.name) }))}
        measure={measure} empty="No app labels recorded for this selection." />
      <div className="grid gap-6 lg:grid-cols-2">
        <ChartCard title="App → chat type" subtitle="Up to eight apps with a recorded chat type. A conversation can appear in more than one type.">
          {report.apps.length === 0 ? (
            <div className="py-16 text-center text-sm text-slate-400">No chat type recorded for this selection. App totals do not require a chat type.</div>
          ) : (
            <>
              <AppBreakdown rows={report.apps} measure={measure} />
              <Suspense fallback={<p role="status" className="py-16 text-center text-sm">Loading chart…</p>}>
                <LocationSunburst rows={report.apps} measure={measure} />
              </Suspense>
            </>
          )}
        </ChartCard>
        <ChartCard title="Conversation location" subtitle="App vs Chat">
          <Donut slices={split} unit={measure} />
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
