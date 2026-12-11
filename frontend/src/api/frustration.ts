import { api } from "./client";

/**
 * Frustrated prompts — the two findings the classifier records against a
 * prompt, and the counts that describe a whole selection.
 * Contract: docs/specs/frustrated-prompts.md.
 */

/** A finding on one dimension. "pending" is not "absent": it has not been
 *  assessed yet, so it is excluded from every count and every percentage. */
export type FrustrationFinding = "present" | "absent" | "not_assessable" | "pending";

export interface FrustrationSummary {
  /** Prompts in this selection that the classifier is allowed to look at. */
  eligible: number;
  /** Of those, how many carry a current assessment of either dimension. */
  checked: number;
  frustration: number;
  correction: number;
  people_with_frustration: number;
  people_assessable: number;
  people_percentage: number | null;
  /** The percentage denominators: prompts with a present-or-absent label. */
  frustration_assessable: number;
  correction_assessable: number;
  not_assessable: number;
  pending: number;
  /** Frustration as a share of frustration_assessable, 0..100. Null when
   *  nothing assessable was found — unavailable, which is not 0%. */
  percentage: number | null;
}

export interface FrustrationRow {
  conversation_id: string;
  message_id: string;
  created_at: string | null;
  app: string;
  frustration: FrustrationFinding;
  correction: FrustrationFinding;
  /** Who sent it. Optional because the organisation report carries it and the
   *  personal report has no need of it. */
  user_id?: string | null;
  user_name?: string | null;
}

export interface FrustrationReport {
  summary: FrustrationSummary;
  /** The newest rows of the selection. `total_rows` says how many there are. */
  rows: FrustrationRow[];
  total_rows: number;
}

/** The executive aggregate: counts only, and nothing at all below the
 *  minimum group size. */
export interface ExecFrustrationReport {
  summary: Pick<FrustrationSummary, "frustration" | "correction" | "frustration_assessable" | "correction_assessable" | "percentage" | "people_with_frustration" | "people_assessable" | "people_percentage"> | null;
  withheld: boolean;
  min_group: number;
}

/** Which prompts the report should list. The counts always describe the whole
 *  selection, never the listed slice. */
export type FrustrationFindingFilter = "all" | "frustration" | "correction" | "not_assessable";

export function fetchFrustration(
  query: string,
  finding: FrustrationFindingFilter,
  signal?: AbortSignal,
): Promise<FrustrationReport> {
  const params = new URLSearchParams(query.replace(/^\?/, ""));
  params.set("finding", finding);
  return api<FrustrationReport>(`/metrics/frustration?${params.toString()}`, { signal });
}

export function fetchMyFrustration(signal?: AbortSignal): Promise<FrustrationReport> {
  return api<FrustrationReport>("/metrics/me/frustration", { signal });
}

export function fetchExecFrustration(
  query: string,
  signal?: AbortSignal,
): Promise<ExecFrustrationReport> {
  return api<ExecFrustrationReport>(`/metrics/exec/frustration${query}`, { signal });
}

export interface FrustrationStatus {
  eligible: number;
  processed: number;
  waiting: number;
  missing_wording: number;
  failed: number;
  frustration_not_assessable: number;
  correction_not_assessable: number;
  gaps: { reason: string; label: string; frustration: number; correction: number }[];
}
