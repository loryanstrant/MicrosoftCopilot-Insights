import type { UsageReport } from "../api/types";
import { fmtDate, fmtMonth, parseDay } from "./format.ts";

const DAY = 86400000;

export function previousPeriod(from: string, to: string) {
  const start = parseDay(from)?.getTime();
  const end = parseDay(to)?.getTime();
  if (start == null || end == null || start > end) return null;
  const first = new Date(start - (end - start + DAY));
  if (first.getUTCFullYear() < 100) return null;
  return {
    dateFrom: first.toISOString().slice(0, 10),
    dateTo: new Date(start - DAY).toISOString().slice(0, 10),
  };
}

export type Observation = {
  label: string;
  people: number | null;
  conversations: number | null;
  adoption: number | null;
  complete: boolean;
};

export function periodPoint(report: UsageReport | null, from: string, to: string): Observation {
  const coverage = report?.monthly_coverage;
  const complete = !!coverage?.length && coverage.every(row => row.state === "complete");
  const summary = report?.summary;
  const known = summary && (summary.conversations > 0 || complete);
  return {
    label: `${fmtDate(from)} – ${fmtDate(to)}`,
    people: known ? summary.people : null,
    conversations: known ? summary.conversations : null,
    adoption: known ? summary.adoption_pct : null,
    complete,
  };
}

export function monthlyPoints(report: UsageReport): Observation[] {
  const coverage = new Map(report.monthly_coverage?.map(row => [row.month, row]));
  return report.monthly.map(row => {
    const read = coverage.get(row.month);
    const known = row.conversations > 0 || read?.state === "complete";
    return {
      label: fmtMonth(row.month),
      people: known ? row.people : null,
      conversations: known ? row.conversations : null,
      adoption: null,
      complete: read?.state === "complete" && !read.selection_partial,
    };
  });
}

export function difference(now: number | null, was: number | null, points = false) {
  if (now == null || was == null) return "—";
  const delta = Math.round((now - was) * 100) / 100;
  return `${delta > 0 ? "+" : ""}${delta.toLocaleString()}${points ? " pp" : ""}`;
}
