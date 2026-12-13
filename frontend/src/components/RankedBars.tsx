import { useId } from "react";
import ChartCard from "./ChartCard";
import ComparisonBars from "./ComparisonBars";
import { seriesFill } from "./chartTheme";
import type { RankedBar } from "./rankedBarData";

export type RankingStatus = "loading" | "ready" | "error";

/** Preserve API rank. A capped leaderboard is not a population denominator. */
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
  const max = Math.max(0, ...rows.map((row) => row.value));
  return (
    <ChartCard id={id} title={title} subtitle={`${measure} / ${scope}`} className="min-w-0">
      {status !== "ready" || rows.length === 0 ? (
        <p className="text-sm muted" role="status">
          {status === "loading" ? "Loading chart…" : status === "error" ? "Could not load chart data." : empty}
        </p>
      ) : (
        <ComparisonBars ranked={false} scale={max}
          rows={rows.map((row) => ({ ...row, fill: seriesFill(colour, 1) }))}
          caption={`Highest shown: ${max.toLocaleString()} ${measure.toLowerCase()}`}
          format={(value) => value.toLocaleString()} />
      )}
    </ChartCard>
  );
}
