import type { BackfillRunStats } from "../api/types";
import { fmtDate } from "./format.ts";

export const BACKFILL_WINDOWS_HELP =
  "Counts are totals across licensed users. Each window covers one user's history in a seven-day slice or shorter. " +
  "Queried includes failed attempts; skipped means already covered for that user. " +
  "An empty read returned no records, which does not prove no activity.";

export function backfillCount(value: unknown): string {
  return typeof value === "number" ? value.toLocaleString() : "Not recorded";
}

export function backfillRange(stats: BackfillRunStats | null): string {
  if (stats?.requested_from && stats.requested_until) {
    return `${fmtDate(stats.requested_from)} – ${fmtDate(stats.requested_until)}`;
  }
  const days = stats?.lookback_days;
  return days == null ? "Not recorded" : `${days} ${days === 1 ? "day" : "days"} (dates not recorded)`;
}

export function backfillWindows(stats: BackfillRunStats | null): string {
  const queried = stats?.user_windows_queried;
  const skipped = stats?.user_windows_skipped;
  const empty = stats?.user_windows_empty;
  if (queried == null || skipped == null || empty == null) return "Not recorded";
  return `${backfillCount(queried)} queried (${backfillCount(empty)} empty) · ${backfillCount(skipped)} skipped`;
}
