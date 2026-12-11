import { useId } from "react";
import { Bar, BarChart, LabelList, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import ChartCard from "./ChartCard";
import ChartTooltip from "./ChartTooltip";
import { seriesFill } from "./chartTheme";
import type { RankedBar } from "./rankedBarData";

export type RankingStatus = "loading" | "ready" | "error";

function axisLabel(name: string): string {
  const characters = Array.from(name);
  return characters.length > 18 ? `${characters.slice(0, 17).join("")}\u2026` : name;
}

/** One solid series, with counts printed beside the bars and full names on hover. */
export default function RankedBars({ title, rows, measure, scope, status, empty, colour = 0 }: {
  title: string;
  rows: RankedBar[];
  measure: string;
  scope: string;
  status: RankingStatus;
  empty: string;
  colour?: number;
}) {
  const id = useId();
  const name = (key: string) => rows.find((row) => row.id === key)?.name ?? "";
  return (
    <ChartCard id={id} title={title} subtitle={`${measure} / ${scope}`} className="min-w-0">
      {status !== "ready" || rows.length === 0 ? (
        <p className="text-sm muted" role="status">
          {status === "loading" ? "Loading chart…" : status === "error" ? "Could not load chart data." : empty}
        </p>
      ) : (
        <>
          <ol className="sr-only">
            {rows.map((row) => <li key={row.id}>{row.name}: {row.value.toLocaleString()} {measure.toLowerCase()}</li>)}
          </ol>
          <div aria-hidden="true">
            <ResponsiveContainer width="100%" height={Math.max(104, rows.length * 23 + 24)}>
              <BarChart data={rows} layout="vertical" margin={{ right: 61, left: 4, top: 2 }}>
                <XAxis type="number" allowDecimals={false} tickCount={4} minTickGap={14} tickFormatter={(n: number) => n.toLocaleString()} tick={{ fontSize: 11, fill: "currentColor" }} className="text-slate-500 dark:text-slate-400" axisLine={false} tickLine={false} />
                <YAxis type="category" dataKey="id" interval={0} width={125} axisLine={false} tickLine={false}
                  tick={({ x, y, payload }) => (
                    <text x={x} y={y} textAnchor="end" dominantBaseline="central" fontSize={11} fill="currentColor" className="text-slate-600 dark:text-slate-300">
                      <title>{name(payload.value)}</title>
                      {axisLabel(name(payload.value))}
                    </text>
                  )}
                />
                <Tooltip cursor={{ fill: "currentColor", opacity: 0.06 }} labelFormatter={name} content={<ChartTooltip />} />
                <Bar dataKey="value" name={measure} fill={seriesFill(colour, 1)} maxBarSize={14} radius={[0, 3, 3, 0]} isAnimationActive={false}>
                  <LabelList dataKey="value" position="right" formatter={(value: number) => value.toLocaleString()} fontSize={11} fill="currentColor" className="text-slate-700 dark:text-slate-200" />
                </Bar>
              </BarChart>
            </ResponsiveContainer>
          </div>
        </>
      )}
    </ChartCard>
  );
}
