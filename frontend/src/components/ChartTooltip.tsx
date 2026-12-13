import type { TooltipProps } from "recharts";
import { ChartSwatch } from "./ChartLegend";
import { CHART_COLORS } from "./chartTheme";

/**
 * A single tooltip style shared by every Recharts surface. Uses Tailwind classes
 * so it switches automatically between light and dark, with one consistent font,
 * size and colour (the built-in Recharts tooltip renders a fixed white box with
 * inconsistent text colours that are unreadable in dark mode).
 */
export default function ChartTooltip({
  active,
  payload,
  label,
  members,
  lines = [],
}: TooltipProps<number | string, string> & { members?: Record<string, string[]>; lines?: string[] }) {
  if (!active || !payload || payload.length === 0) return null;

  return (
    <div className="max-w-[min(20rem,75vw)] whitespace-normal rounded-lg border border-slate-200 bg-white px-3 py-2 text-xs shadow-lg [overflow-wrap:anywhere] dark:border-slate-700 dark:bg-slate-800">
      {label !== undefined && label !== "" && (
        <div className="mb-1 font-medium text-slate-500 dark:text-slate-400">{label}</div>
      )}
      <div className="space-y-1">
        {payload.map((entry, i) => {
          const raw =
            (entry.color as string) ||
            (entry.payload && (entry.payload.fill || entry.payload.color)) ||
            CHART_COLORS[0];
          const value =
            typeof entry.value === "number" ? entry.value.toLocaleString() : entry.value;
          return (
            <div
              key={i}
              className="flex items-center gap-2 text-slate-700 dark:text-slate-200"
            >
              <ChartSwatch fill={raw} line={lines.includes(String(entry.dataKey))} dashed={lines.includes(String(entry.dataKey))} />
              {entry.name !== undefined && (
                <span className="min-w-0 text-slate-600 dark:text-slate-300">
                  {entry.name}
                  {(members?.[String(entry.dataKey)] ?? entry.payload?.members)?.length > 0 && (
                    <span className="block max-w-xs break-words text-[11px]">
                      Includes: {(members?.[String(entry.dataKey)] ?? entry.payload.members).join(", ")}
                    </span>
                  )}
                </span>
              )}
              <span className="ml-auto pl-3 font-semibold tabular-nums">{value}</span>
            </div>
          );
        })}
      </div>
    </div>
  );
}
