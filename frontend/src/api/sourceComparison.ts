/** Aggregate-only validation report. Null counts were not verified, not zero. */
export type SourceReadState = "complete" | "partial" | "unavailable" | "unverified" | "stale";

export interface SourceReporting {
  mode: "validation_only" | "active";
  revision: string | null;
  note: string;
}

export interface SourceCounts {
  history: number | null;
  audit: number | null;
  both: number | null;
  combined: number | null;
  content_available: number | null;
  history_only: number | null;
  audit_only: number | null;
}

export interface SourceAppRow extends SourceCounts {
  app: string;
}

export interface SourceReadCoverage {
  status: SourceReadState;
  window_start: string | null;
  window_end: string | null;
  fetched_at: string | null;
  selected_accounts: number | null;
  successful_accounts: number | null;
  unread_accounts: number | null;
  refused_accounts: number | null;
}

export interface SourceComparisonReport {
  mode: "validation_only" | "active";
  revision: string | null;
  status: SourceReadState;
  summary: SourceCounts;
  apps: SourceAppRow[];
  app_options: string[];
  event_hosts?: { app: string; events: number }[];
  /** Valid audit-only prompts not yet confirmed for Usage/Where it's used. */
  report_eligibility_gap: number | null;
  coverage: { history: SourceReadCoverage; audit: SourceReadCoverage };
  unresolved: {
    events: number | null;
    candidates: number | null;
    reasons: { reason: string; count: number }[];
  };
  notes: string[];
}
