import { Cell, Pie, PieChart, PolarAngleAxis, PolarGrid, PolarRadiusAxis, Radar, RadarChart, RadialBar, RadialBarChart, ResponsiveContainer, Tooltip } from "recharts";
import ChartTooltip from "./ChartTooltip";
import { CHART_COLORS, OTHER_STYLE_INDEX, seriesFill } from "./chartTheme";
import { ChartSwatch } from "./ChartLegend";
import ComparisonBars from "./ComparisonBars";
import { countShare } from "./rankedBarData";
import { topCategories, type CategorySlice } from "../lib/chartStyles";

export type Slice = CategorySlice;

/** Preserve the total and the names inside Other. */
export function topSlices(slices: Slice[], keep = 6): Slice[] {
  return topCategories(slices, keep);
}

/**
 * A donut with its legend beside it. The legend carries each slice's share as a
 * number, so the chart never relies on colour alone.
 */
export function Donut({
  slices,
  height = 170,
  centre,
  centreLabel,
  styleIndices,
  unit,
}: {
  slices: Slice[];
  height?: number;
  /** Big figure in the hole, e.g. the total. */
  centre?: string;
  centreLabel?: string;
  styleIndices?: Record<string, number>;
  unit?: string;
}) {
  const fillOf = (s: Slice, i: number) => seriesFill(s.name === "Other" ? OTHER_STYLE_INDEX : (styleIndices?.[s.name] ?? i), slices.length);
  const total = slices.reduce((sum, s) => sum + s.value, 0);
  if (total <= 0) {
    return <p className="text-sm text-slate-500 dark:text-slate-400">Nothing in this period yet.</p>;
  }
  const caption = `Share of ${total.toLocaleString()} ${unit ?? centreLabel ?? "in total"}`;
  if (slices.length > 4) {
    return (
      <>
        {centre && <p className="mb-1 text-sm font-semibold">{centre} {centreLabel}</p>}
        <ComparisonBars caption={caption} scale={total} format={(value) => countShare(value, total)}
          rows={slices.map((s, i) => ({ ...s, id: String(i), fill: fillOf(s, i) }))} />
      </>
    );
  }
  return (
    <div className="flex flex-wrap items-center justify-center gap-3 [overflow-wrap:anywhere]">
      <div className="relative max-w-full shrink-0" style={{ height, width: height }}>
        <ResponsiveContainer width="100%" height="100%">
          <PieChart>
            <Pie
              data={slices}
              dataKey="value"
              nameKey="name"
              innerRadius="62%"
              outerRadius="95%"
              paddingAngle={slices.length > 1 ? 2 : 0}
              stroke="none"
              isAnimationActive={false}
            >
              {slices.map((s, i) => (
                <Cell key={s.name} fill={fillOf(s, i)} />
              ))}
            </Pie>
            <Tooltip content={<ChartTooltip />} />
          </PieChart>
        </ResponsiveContainer>
        {centre && (
          <div className="pointer-events-none absolute inset-0 flex flex-col items-center justify-center">
            <div className="text-xl font-bold tabular-nums text-slate-800 dark:text-slate-100">{centre}</div>
            {centreLabel && <div className="text-xs muted">{centreLabel}</div>}
          </div>
        )}
      </div>
      <div className="min-w-0 flex-[1_1_14rem] text-xs">
      <p className="mb-2 text-slate-600 dark:text-slate-300">{caption}</p>
      <ul className="space-y-1.5">
        {slices.map((s, i) => (
          <li key={s.name} className="flex flex-wrap items-start gap-2">
            <ChartSwatch fill={fillOf(s, i)} />
            <span className="flex-[1_1_5rem] leading-snug text-slate-700 dark:text-slate-200">
              {s.name}
            </span>
            <span className="ml-auto tabular-nums text-slate-700 dark:text-slate-200">
              {countShare(s.value, total)}
            </span>
          </li>
        ))}
      </ul>
      </div>
      {slices.filter((s)=>s.members?.length).map((s)=><p key={s.name} className="w-full text-xs text-slate-500 dark:text-slate-400">{s.name} includes: {s.members!.join(", ")}</p>)}
    </div>
  );
}

/** A spider chart on a 0–3 scale, e.g. the seven levers of a good brief. */
export function ScoreRadar({
  points,
  height = 260,
  name = "Average",
}: {
  points: { axis: string; value: number | null }[];
  height?: number;
  name?: string;
}) {
  if (points.every((p) => p.value == null)) {
    return <p className="text-sm text-slate-500 dark:text-slate-400">No scored briefs in this period yet.</p>;
  }
  return <RadarComparison points={points} height={height} name={name} scale={3} />;
}

/** A spider chart of percentages, e.g. adoption by department. */
export function PercentRadar({
  points,
  height = 260,
  name,
}: {
  points: { axis: string; value: number | null }[];
  height?: number;
  name: string;
}) {
  return <RadarComparison points={points} height={height} name={name} scale={100} />;
}

function RadarComparison({ points, height, name, scale }: {
  points: { axis: string; value: number | null }[];
  height: number;
  name: string;
  scale: 3 | 100;
}) {
  const percent = scale === 100;
  const format = (v: number) => percent ? `${+v.toFixed(1)}%` : `${v.toFixed(1)} / 3`;
  const rows = points.map(({ axis, value }, i) => ({ id: String(i), name: axis, value }));
  if (!rows.length) return <p className="muted text-sm">No data.</p>;
  return (
    <>
      <ComparisonBars rows={rows} scale={scale} format={format} missing={percent ? "No data" : "Not scored"}
        caption={`${name} · ${percent ? "share of licensed people in each department" : "score out of 3"}`} />
      {points.length >= 3 && points.every((p) => p.value != null) && (
        <details className="mt-3 text-xs">
          <summary className="cursor-pointer">View radar chart</summary>
          <ResponsiveContainer width="100%" height={height}>
            <RadarChart data={points} outerRadius="65%">
              <PolarGrid stroke="var(--chart-grid)" />
              <PolarAngleAxis dataKey="axis" tick={{ fontSize: 12, fill: "var(--chart-text)" }} />
              <PolarRadiusAxis domain={[0, scale]} tickCount={percent ? 5 : 4} tick={{ fontSize: 11, fill: "var(--chart-text)" }} axisLine={false} tickFormatter={(v: number) => percent ? `${v}%` : String(v)} />
              <Radar name={name} dataKey="value" stroke="var(--chart-accent)" fill="var(--chart-accent)" fillOpacity={0.2} strokeWidth={2} isAnimationActive={false} />
              <Tooltip content={<ChartTooltip />} />
            </RadarChart>
          </ResponsiveContainer>
        </details>
      )}
    </>
  );
}

/** A single-value gauge: a share of 100, e.g. adoption. */
export function Gauge({
  value,
  label,
  detail,
  height = 220,
}: {
  value: number | null;
  label: string;
  detail?: string;
  height?: number;
}) {
  const v = value == null ? 0 : Math.max(0, Math.min(100, value));
  return (
    <div className="relative" style={{ height }}>
      <ResponsiveContainer width="100%" height="100%">
        <RadialBarChart
          innerRadius="72%"
          outerRadius="100%"
          startAngle={210}
          endAngle={-30}
          data={[{ name: label, value: v, fill: CHART_COLORS[0] }]}
        >
          <PolarAngleAxis type="number" domain={[0, 100]} tick={false} />
          <RadialBar dataKey="value" background={{ fill: "var(--chart-track)" }} cornerRadius={8} isAnimationActive={false} />
        </RadialBarChart>
      </ResponsiveContainer>
      <div className="pointer-events-none absolute inset-0 flex flex-col items-center justify-center">
        <div className="text-3xl font-bold tabular-nums text-slate-800 dark:text-slate-100">
          {value == null ? "—" : `${Math.round(value)}%`}
        </div>
        <div className="text-xs text-slate-500 dark:text-slate-400">{label}</div>
        {detail && <div className="mt-0.5 text-xs muted">{detail}</div>}
      </div>
    </div>
  );
}

/** A small segmented control for switching what a chart shows. */
export function Segmented<T extends string>({
  value,
  options,
  onChange,
  label,
}: {
  value: T;
  options: { value: T; label: string }[];
  onChange: (v: T) => void;
  label: string;
}) {
  return (
    <div role="radiogroup" aria-label={label} className="inline-flex flex-wrap rounded-lg border border-slate-200 p-0.5 dark:border-slate-600">
      {options.map((o) => (
        <button
          key={o.value}
          type="button"
          role="radio"
          aria-checked={value === o.value}
          onClick={() => onChange(o.value)}
          className={`rounded-md px-2.5 py-1 text-xs font-medium transition-colors ${
            value === o.value
              ? "bg-brand-600 text-white"
              : "text-slate-600 hover:bg-slate-100 dark:text-slate-300 dark:hover:bg-slate-700"
          }`}
        >
          {o.label}
        </button>
      ))}
    </div>
  );
}
