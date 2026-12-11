import type { SourceAppRow, SourceReadState } from "../api/sourceComparison";
import { copilotAppName } from "./copilotApps.ts";

export type SourceStatusFilter = "all" | "both" | "audit_only" | "history_only";

export const SOURCE_STATUS_OPTIONS: { value: SourceStatusFilter; label: string }[] = [
  { value: "all", label: "All source statuses" },
  { value: "both", label: "Both sources" },
  { value: "audit_only", label: "Audit only" },
  { value: "history_only", label: "History only" },
];

export function sourceCount(value: number | null | undefined): string {
  return value == null || !Number.isFinite(value) ? "Unavailable" : value.toLocaleString("en-GB");
}

export function reportEligibilityNote(count: number | null | undefined): string {
  if (count == null || !Number.isFinite(count)) return "Audit-only prompts awaiting report confirmation: Unavailable.";
  if (count === 0) return "Audit-only prompts awaiting report confirmation: 0.";
  return `Audit-only prompts awaiting report confirmation: ${sourceCount(count)}. These prompts are included in Observed prompts, but excluded from Usage and Where it's used until their reporting scope is confirmed. They are separate from unresolved activity.`;
}

export function sourceReadLabel(state: SourceReadState): string {
  switch (state) {
    case "complete": return "\u25cf Read in full";
    case "partial": return "\u25d0 Partial";
    case "stale": return "\u25d0 Stale";
    case "unavailable": return "\u25cb Unavailable";
    default: return "\u25cb Not verified";
  }
}

/** Task type cannot describe metadata-only prompts. The bar explains the
 * carried choice, and the request contains only supported report filters. */
export function sourceComparisonQuery(globalQuery: string, search = "", status: SourceStatusFilter = "all"): string {
  const params = new URLSearchParams(globalQuery);
  params.delete("kind");
  if (search.trim()) params.set("search", search.trim());
  if (status !== "all") params.set("source_status", status);
  return params.size ? `?${params}` : "";
}

/** Keep selected apps visible when the comparison is loading or has no rows. */
export function sourceComparisonApps(options: readonly string[], selected: readonly string[]): string[] {
  return [...new Set([...options, ...selected])];
}

export function sourceAppRows(rows: SourceAppRow[], search: string, status: SourceStatusFilter): SourceAppRow[] {
  const term = search.trim().toLocaleLowerCase("en-GB");
  return rows.filter((row) => {
    const names = [row.app, copilotAppName(row.app)];
    if (!names.some((name) => name.toLocaleLowerCase("en-GB").includes(term))) return false;
    if (status === "all") return true;
    if (status === "both") return row.both != null && row.both > 0;
    const count = row[status];
    return count != null && count > 0;
  });
}

/** Candidate reasons are enums from reconciliation, never raw payloads. */
export function sourceReason(reason: string): string {
  const labels: Record<string, string> = {
    population_scope_unproven: "Product population not verified",
    report_eligibility_unproven: "Report eligibility not verified",
    identity_missing: "Prompt identity missing",
    account_unresolved: "Account mapping not verified",
  };
  const words = reason.replace(/_/g, " ");
  return labels[reason] ?? words.charAt(0).toUpperCase() + words.slice(1);
}
