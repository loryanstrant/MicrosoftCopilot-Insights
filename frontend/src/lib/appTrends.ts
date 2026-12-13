import type { AppTrendReport } from "../api/types";
import type { AdoptionMeasure } from "../components/AdoptionControls";

import { copilotAppName } from "./copilotApps.ts";

export type AppTrendSort = "usage" | "name";
export type TrendPoint = {
  month: string;
  prompts: number | null;
  conversations: number | null;
  trend: number | null;
  isolatedPrompts: number | null;
  isolatedConversations: number | null;
};

export function appTrendPanels(report: AppTrendReport & {
  apps?: { app_name: string; prompts: number; conversations: number }[];
}, measure: AdoptionMeasure, sort: AppTrendSort) {
  // A conversation can span months. Usage supplies distinct selection totals.
  const totals = new Map(report.apps?.map(row => [row.app_name, row[measure]]));
  const byApp = new Map<string, Map<string, AppTrendReport["rows"][number]>>();
  for (const row of report.rows) {
    const months = byApp.get(row.app_name) ?? new Map();
    months.set(row.month, row);
    byApp.set(row.app_name, months);
  }
  return [...byApp].map(([app, months]) => {
    const points: TrendPoint[] = report.monthly_coverage.map(({ month, state }) => ({
      month,
      prompts: months.get(month)?.prompts ?? (state === "complete" ? 0 : null),
      conversations: months.get(month)?.conversations ?? (state === "complete" ? 0 : null),
      trend: null,
      isolatedPrompts: null,
      isolatedConversations: null,
    }));
    // An area needs adjacent points to have any width. Draw an isolated
    // observation as a bar instead of bridging a gap in the recorded data.
    for (const [i, point] of points.entries()) {
      for (const [key, isolated] of [
        ["prompts", "isolatedPrompts"], ["conversations", "isolatedConversations"],
      ] as const) {
        if ((point[key] ?? 0) > 0 && points[i - 1]?.[key] == null && points[i + 1]?.[key] == null) {
          point[isolated] = point[key];
        }
      }
    }
    // Fit only full months. Incomplete observations can still be viewed, but
    // do not bias the fitted line down or get a made-up point drawn over them.
    const samples = points.flatMap((point, x) => {
      const { state, selection_partial } = report.monthly_coverage[x];
      const y = point[measure];
      return state === "complete" && !selection_partial && y !== null ? [{ x, y }] : [];
    });
    if (samples.length > 1) {
      const xMean = samples.reduce((sum, p) => sum + p.x, 0) / samples.length;
      const yMean = samples.reduce((sum, p) => sum + p.y, 0) / samples.length;
      const slope = samples.reduce((sum, p) => sum + (p.x - xMean) * (p.y - yMean), 0)
        / samples.reduce((sum, p) => sum + (p.x - xMean) ** 2, 0);
      for (const { x } of samples) {
        points[x].trend = Math.max(0, Math.round((yMean + slope * (x - xMean)) * 10) / 10);
      }
    }
    return { app, points, total: totals.get(app) ?? [...months.values()].reduce((sum, row) => sum + row[measure], 0) };
  }).sort((a, b) => (sort === "usage" ? b.total - a.total : 0) || copilotAppName(a.app).localeCompare(copilotAppName(b.app)));
}
