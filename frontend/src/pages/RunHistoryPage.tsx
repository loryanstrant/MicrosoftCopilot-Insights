import { useEffect, useMemo, useState } from "react";
import { api } from "../api/client";
import type { RunRecord } from "../api/types";
import ChartCard from "../components/ChartCard";
import DataTable, { type Column } from "../components/DataTable";
import { useEventTime } from "../auth/AuthContext";
import { runState } from "../lib/runState";
import { BACKFILL_WINDOWS_HELP, backfillCount, backfillRange, backfillWindows } from "../lib/backfillStats";

function fmtDuration(seconds: number | null): string {
  if (seconds == null) return "—";
  if (seconds < 60) return `${seconds}s`;
  const m = Math.floor(seconds / 60);
  const s = seconds % 60;
  return m < 60
    ? `${m}m ${String(s).padStart(2, "0")}s`
    : `${Math.floor(m / 60)}h ${m % 60}m`;
}

// The stats blob is keyed by internal table names. Left raw it reads as
// "40 entra users", which is the schema talking rather than the product.
const STAT_LABEL: Record<string, [string, string]> = {
  conversations: ["conversation", "conversations"],
  prompts: ["prompt", "prompts"],
  messages: ["message", "messages"],
  audit_records: ["audit record", "audit records"],
  scanned: ["record scanned", "records scanned"],
  windows: ["search window", "search windows"],
  unmatched_conversations: ["conversation not yet collected", "conversations not yet collected"],
  // Runs recorded before collection widened past Cowork wrote these two keys
  // instead, and a historical row has to keep reading as what it was: back then
  // every collected conversation really was a Cowork task.
  tasks: ["Cowork task", "Cowork tasks"],
  unmatched_tasks: ["task not yet collected", "tasks not yet collected"],
  schedules: ["schedule", "schedules"],
  repeated: ["repeated brief", "repeated briefs"],
  findings: ["finding", "findings"],
  users: ["person", "people"],
  users_failed: ["person could not be read", "people could not be read"],
  entra_users: ["directory user", "directory users"],
  licensed_users: ["licensed user", "licensed users"],
  license_counts: ["licence total", "licence totals"],
  copilot_skus: ["Copilot subscription", "Copilot subscriptions"],
  errors: ["error", "errors"],
  lookback_days: ["day looked back", "days looked back"],
  days: ["day", "days"],
  candidates: ["task considered", "tasks considered"],
  analysed: ["task analysed", "tasks analysed"],
  unchanged: ["unchanged task skipped", "unchanged tasks skipped"],
  failed: ["failed analysis", "failed analyses"],
  deferred: ["task left for the next run", "tasks left for the next run"],
  // Back-pressure. "Owed" rather than "missed": the next run drains these
  // newest first, and nothing was written against them.
  backlog: ["task still owed", "tasks still owed"],
  waiting_for_quota: ["task waiting for quota", "tasks waiting for quota"],
  rate_limited: ["rate limit hit", "rate limits hit"],
  retry_after_seconds: ["second to wait before retrying", "seconds to wait before retrying"],
  not_typed: ["clicked prompt, nothing to score", "clicked prompts, nothing to score"],
  sample_per_week: [
    "conversation sampled per person each week",
    "conversations sampled per person each week",
  ],
  prompts_judged: ["prompt checked for names and sensitive text", "prompts checked for names and sensitive text"],
  superseded: ["superseded schedule run dropped", "superseded schedule runs dropped"],
  labels: ["use-case label", "use-case labels"],
  new_labels: ["new label placed", "new labels placed"],
  use_cases: ["catalogue entry", "catalogue entries"],
  assessed: ["opportunity assessed", "opportunities assessed"],
  subscriptions: ["subscription", "subscriptions"],
  window_days: ["day re-read", "days re-read"],
  imported: ["row imported", "rows imported"],
  skipped: ["row skipped", "rows skipped"],
  replaced: ["earlier export replaced", "earlier exports replaced"],
};

/** The interesting numbers a run wrote, as a short phrase.
 *
 * A collection nests its collected counts under ``copilot``; they are lifted to
 * the top level here so the row reads "12 conversations · 3 prompts", not
 * "copilot". Runs recorded before collection widened past Cowork nest them under
 * ``cowork`` instead, so both keys are read — otherwise every historical row
 * would lose its numbers. */
function fmtStats(raw: Record<string, unknown>, omit: readonly string[] = []): string {
  const nestedRaw = raw.copilot ?? raw.cowork;
  const nested = nestedRaw && typeof nestedRaw === "object" ? (nestedRaw as Record<string, unknown>) : {};
  // The analysis that follows each run reports its own totals, counted over the
  // Cowork subset rather than everything collected. Lifted into the same line
  // they would read as a contradiction — "412 conversations · 38 tasks" of the
  // same run — so only the two figures that are about something else are kept.
  const analysis = raw.analysis && typeof raw.analysis === "object" ? (raw.analysis as Record<string, unknown>) : {};
  const stats: Record<string, unknown> = {
    ...nested,
    ...raw,
    schedules: analysis.schedules,
    findings: analysis.findings,
  };
  delete stats.copilot;
  delete stats.cowork;
  delete stats.analysis;
  const parts = Object.entries(stats)
    .filter(([k, v]) => typeof v === "number" && v !== 0 && !omit.includes(k))
    .map(([k, v]) => {
      const n = Number(v);
      const words = STAT_LABEL[k];
      const word = words ? (n === 1 ? words[0] : words[1]) : k.replace(/_/g, " ");
      return `${n.toLocaleString()} ${word}`;
    });
  return parts.join(" · ");
}

const BACKFILL_HIGHLIGHTS = [
  "lookback_days", "user_windows_queried", "user_windows_skipped", "user_windows_empty", "prompts",
];

function formatResult(r: RunRecord): string {
  if (r.raw_kind !== "backfill") return fmtStats(r.stats) || "—";
  return [
    `Requested (UTC): ${backfillRange(r.stats)}`,
    `User windows: ${backfillWindows(r.stats)}`,
    `Prompts processed: ${backfillCount(r.stats.prompts)}`,
    fmtStats(r.stats, BACKFILL_HIGHLIGHTS),
  ].filter(Boolean).join(" · ");
}

/**
 * Every collection, user refresh and backfill this report has run, so "did last
 * night's pull actually work?" has an answer in the UI.
 */
export default function RunHistoryPage() {
  const { fmtDayTime: fmtWhen } = useEventTime();
  const [runs, setRuns] = useState<RunRecord[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let active = true;
    (async () => {
      try {
        const rows = await api<RunRecord[]>("/admin/run-history");
        if (active) setRuns(rows);
      } catch {
        if (active) setError("We couldn't load the run history just now.");
      } finally {
        if (active) setLoading(false);
      }
    })();
    return () => {
      active = false;
    };
  }, []);

  const columns: Column<RunRecord>[] = useMemo(
    () => [
      {
        key: "started_at",
        header: "Started",
        type: "date",
        accessor: (r) => r.started_at,
        render: (r) => fmtWhen(r.started_at),
      },
      { key: "kind", header: "Kind", accessor: (r) => r.kind },
      {
        key: "state",
        header: "Status",
        accessor: (r) => runState(r.state)?.word ?? r.raw_status,
        render: (r) => {
          const s = runState(r.state);
          return (
            <span className="whitespace-nowrap">
              <span aria-hidden>{s ? `${s.mark} ` : ""}</span>
              {s ? s.word : r.raw_status}
            </span>
          );
        },
      },
      {
        key: "duration_seconds",
        header: "Duration",
        type: "number",
        align: "right",
        accessor: (r) => r.duration_seconds,
        render: (r) => fmtDuration(r.duration_seconds),
        filterable: false,
      },
      {
        key: "stats",
        header: "Result",
        accessor: formatResult,
      },
      {
        key: "error",
        header: "Detail",
        accessor: (r) => r.error ?? "",
        render: (r) =>
          r.error ? (
            <span className="text-rose-700 dark:text-rose-400">{r.error}</span>
          ) : (
            <span className="text-slate-400">—</span>
          ),
      },
    ],
    [fmtWhen],
  );

  if (loading) {
    return <div className="text-slate-500 dark:text-slate-400">Loading…</div>;
  }

  return (
    <div>
      <h1 className="text-2xl font-bold text-slate-900 dark:text-slate-100">
        Run history
      </h1>
      <p className="mb-5 mt-1 text-sm text-slate-500 dark:text-slate-400">
        Every collection, user refresh and backfill, newest first. Backfill counts prompts processed,
        including prompts already stored. Audit enrichment has its own row. {BACKFILL_WINDOWS_HELP}
      </p>

      {error && (
        <div className="card mb-5 p-5 text-sm text-amber-700 dark:text-amber-300">
          {error}
        </div>
      )}

      <ChartCard
        title={`${runs.length.toLocaleString()} ${runs.length === 1 ? "run" : "runs"}`}
        subtitle="Scheduled and manual collections, user refreshes and historical backfills"
        flush
      >
        <DataTable
          columns={columns}
          rows={runs}
          getRowKey={(r) => r.id}
          initialSort={{ key: "started_at", dir: "desc" }}
          filterable
          maxBodyHeight="max(240px, calc(100vh - 17rem))"
          emptyMessage="Nothing has run yet. Open Settings and use Run now, or wait for the next scheduled collection."
        />
      </ChartCard>
    </div>
  );
}
