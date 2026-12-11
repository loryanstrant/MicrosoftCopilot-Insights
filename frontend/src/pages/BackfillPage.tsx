import { useEffect, useMemo, useState } from "react";
import { Link } from "react-router-dom";
import { api, ApiError } from "../api/client";
import type {
  AppConfig,
  BackfillCoverage,
  BackfillProgress,
  BackfillRun,
  IngestRunResult,
} from "../api/types";
import DataTable, { type Column } from "../components/DataTable";
import { useEventTime } from "../auth/AuthContext";
import { fmtDate as fmtDay, type EventTimeFormatter } from "../lib/format";
import { BACKFILL_WINDOWS_HELP, backfillCount, backfillRange, backfillWindows } from "../lib/backfillStats";

// Shape plus word, never colour alone.
//
// These are the raw job statuses, not the words Run history shows, so this map
// is deliberately its own rather than ``lib/runState`` — "completed" here is
// "Succeeded" there. The pair still has to be kept level: an outcome added to
// the back end and not added here reaches this page as a bare lowercase word
// with no shape on it, which is the one thing a status column must not do.
const STATUS_WORD: Record<string, string> = {
  completed: "● Completed",
  running: "◐ Running",
  // Some people were read and some were not — usually a connection Microsoft
  // dropped. What was collected is stored and counted; re-running fills the
  // gap. A cross here would send somebody hunting for history that is already
  // on the Adoption page.
  partial: "◐ Partly done",
  failed: "▲ Failed",
  cancelled: "○ Cancelled",
  idle: "○ Not running",
};

const backfillColumns = (fmtWhen: EventTimeFormatter): Column<BackfillRun>[] => [
  { key: "started", header: "Started", type: "date", accessor: (r) => r.started_at, render: (r) => fmtWhen(r.started_at) },
  { key: "status", header: "Status", type: "text", accessor: (r) => r.status, render: (r) => <StatusPill status={r.status} /> },
  {
    key: "requested",
    header: "Requested range (UTC)",
    type: "date",
    accessor: (r) => r.stats?.requested_from,
    render: (r) => backfillRange(r.stats),
    filterable: false,
  },
  {
    key: "windows",
    header: "User windows",
    type: "number",
    accessor: (r) => r.stats?.user_windows_queried,
    render: (r) => backfillWindows(r.stats),
    filterable: false,
  },
  {
    key: "prompts",
    header: "Prompts processed",
    type: "number",
    align: "right",
    accessor: (r) => r.stats?.prompts,
    render: (r) => backfillCount(r.stats?.prompts),
  },
  { key: "finished", header: "Finished", type: "date", accessor: (r) => r.finished_at, render: (r) => fmtWhen(r.finished_at) },
];

const LOOKBACK_OPTIONS = [
  { days: 30, label: "30 days" },
  { days: 90, label: "90 days" },
  { days: 180, label: "6 months" },
  { days: 365, label: "1 year" },
  { days: 730, label: "2 years" },
];

export default function BackfillPage() {
  const { fmtStamp: fmtWhen } = useEventTime();
  const columns = useMemo(() => backfillColumns(fmtWhen), [fmtWhen]);
  const [coverage, setCoverage] = useState<BackfillCoverage | null>(null);
  const [progress, setProgress] = useState<BackfillProgress | null>(null);
  const [history, setHistory] = useState<BackfillRun[]>([]);
  const [lookback, setLookback] = useState(365);
  // How many of those collected days to analyse. Blank means all of them, which
  // is a different answer from any number, so it is held as a string.
  const [analysisDays, setAnalysisDays] = useState("");
  const [banner, setBanner] = useState<string | null>(null);

  async function refresh() {
    try {
      const [c, p, h] = await Promise.all([
        api<BackfillCoverage>("/admin/backfill/coverage"),
        api<BackfillProgress>("/admin/backfill/progress"),
        api<BackfillRun[]>("/admin/backfill/history"),
      ]);
      setCoverage(c);
      setProgress(p);
      setHistory(h);
    } catch {
      /* ignore */
    }
  }

  useEffect(() => {
    refresh();
    const t = setInterval(refresh, 3000);
    return () => clearInterval(t);
  }, []);

  // The saved default, read once. Deliberately not in refresh(): that polls
  // every three seconds and would overwrite the number as it is being typed.
  useEffect(() => {
    let active = true;
    api<AppConfig>("/admin/config")
      .then((cfg) => {
        if (active && cfg.analysis_backfill_days != null) {
          setAnalysisDays(String(cfg.analysis_backfill_days));
        }
      })
      .catch(() => {
        /* non-fatal: the field just starts blank, which means "analyse all of it" */
      });
    return () => {
      active = false;
    };
  }, []);

  const running = progress?.status === "running";
  async function start() {
    setBanner(null);
    try {
      // 0 is how the API is told "analyse all of what this run collects". The
      // max attribute on the field is advisory only — these inputs are not in a
      // form, so nothing enforces it — and asking to analyse more days than this
      // run collects is not a thing that can happen.
      const typed = analysisDays.trim() === "" ? 0 : Number(analysisDays);
      const analyse = typed > 0 ? Math.min(typed, lookback) : 0;
      const res = await api<IngestRunResult>(
        `/admin/backfill/run?lookback_days=${lookback}&analysis_lookback_days=${analyse}`,
        { method: "POST" },
      );
      setBanner(res.detail);
      await refresh();
    } catch (err) {
      setBanner(err instanceof ApiError ? err.message : "Backfill failed to start");
    }
  }

  async function cancel() {
    try {
      await api<IngestRunResult>("/admin/backfill/cancel", { method: "POST" });
      await refresh();
    } catch {
      /* ignore */
    }
  }

  const pctUsers = progress?.users_total
    ? Math.round((progress.users_done / progress.users_total) * 100)
    : 0;

  return (
    <div className="space-y-8">
      <div className="flex items-start justify-between gap-4">
        <div>
          <h1 className="text-2xl font-bold">Historical backfill</h1>
          <p className="mt-1 text-sm text-slate-500 dark:text-slate-400">
            Pull older Copilot history in one intelligent, resumable pass. Normally a
            one-time operation — the recurring refresh keeps things current afterwards.
          </p>
        </div>
        <Link to="/settings" className="btn-secondary whitespace-nowrap">
          ← Back to settings
        </Link>
      </div>

      {banner && (
        <div className="rounded-lg bg-brand-50 px-4 py-3 text-sm text-brand-700 dark:bg-brand-900/20 dark:text-brand-400">
          {banner}
        </div>
      )}

      {/* Coverage summary */}
      <div className="grid gap-5 sm:grid-cols-3">
        <div className="card p-5">
          <div className="text-xs uppercase tracking-wide text-slate-400">Earliest stored prompt</div>
          <div className="mt-1 text-lg font-semibold text-slate-900 dark:text-white">
            {coverage ? (coverage.earliest_prompt ? `${fmtDay(coverage.earliest_prompt)} UTC` : "No dated prompts stored") : "—"}
          </div>
          <div className="mt-1 text-xs text-slate-500 dark:text-slate-400">
            Across all stored Copilot apps
          </div>
        </div>
        <div className="card p-5">
          <div className="text-xs uppercase tracking-wide text-slate-400">Conversations stored</div>
          <div className="mt-1 text-3xl font-bold tabular-nums text-slate-900 dark:text-white">
            {coverage?.total_conversations?.toLocaleString() ?? "—"}
          </div>
        </div>
        <div className="card p-5">
          <div className="text-xs uppercase tracking-wide text-slate-400">Last backfill</div>
          <div className="mt-1 text-lg font-semibold text-slate-900 dark:text-white">
            {coverage ? (coverage.has_run ? fmtWhen(coverage.last_run_at) : "Never run") : "—"}
          </div>
          <div className="mt-1 text-xs text-slate-500 dark:text-slate-400">
            {coverage && (coverage.earliest_covered
              ? `Coverage reaches ${fmtDay(coverage.earliest_covered)} UTC for at least one user`
              : "No backfill window recorded yet")}
          </div>
        </div>
      </div>

      {/* Run controls */}
      <div className="card space-y-4 p-6">
        <h3 className="text-sm font-semibold text-slate-700 dark:text-slate-200">
          Run a backfill
        </h3>
        <div className="flex flex-wrap items-end gap-3">
          <div>
            <label htmlFor="lookback" className="mb-1 block text-xs font-medium text-slate-500 dark:text-slate-400">
              How far back
            </label>
            <select
              id="lookback"
              value={lookback}
              onChange={(e) => setLookback(Number(e.target.value))}
              className="input w-48"
              disabled={running}
            >
              {LOOKBACK_OPTIONS.map((o) => (
                <option key={o.days} value={o.days}>
                  {o.label}
                </option>
              ))}
            </select>
          </div>
          {/* Two spans, deliberately separate: collecting a conversation is
              cheap and counts towards adoption, sending it to Azure OpenAI to
              be judged is the part that costs money
              (docs/consolidation.md → Collection and analysis volume). */}
          <div>
            <label
              htmlFor="analysedays"
              className="mb-1 block text-xs font-medium text-slate-500 dark:text-slate-400"
            >
              Of that, analyse the most recent
            </label>
            <input
              id="analysedays"
              type="number"
              min={0}
              max={lookback}
              value={analysisDays}
              onChange={(e) => setAnalysisDays(e.target.value)}
              placeholder="all of it"
              className="input w-48"
              disabled={running}
            />
          </div>
          <button onClick={start} disabled={running} className="btn-primary">
            {running ? "Running…" : "Run backfill"}
          </button>
          {running && (
            <button onClick={cancel} className="btn-secondary">
              Cancel
            </button>
          )}
        </div>

        <p className="text-xs text-slate-400 dark:text-slate-500">
          Backfill skips windows inside recorded coverage for each licensed user and queries the remaining
          windows in the selected range. Coverage alone does not count as activity.
          Leave the second field blank to score all collected history, or enter the number of
          recent days to score. Older stored history still counts towards adoption.
        </p>

        {progress && progress.status !== "idle" && (
          <div className="space-y-2 border-t border-slate-100 pt-4 text-sm dark:border-slate-700">
            <div className="flex justify-between">
              <span className="text-slate-500 dark:text-slate-400">Status</span>
              <span className="font-semibold text-slate-700 dark:text-slate-200">
                {STATUS_WORD[progress.status] ?? progress.status}
              </span>
            </div>
            <div className="h-2 w-full overflow-hidden rounded-full bg-slate-100 dark:bg-slate-700">
              <div
                className="h-full rounded-full bg-gradient-to-r from-brand-500 to-brand-600 transition-all"
                style={{ width: `${pctUsers}%` }}
              />
            </div>
            <div className="flex flex-wrap justify-between gap-x-3 gap-y-1 text-xs text-slate-500 dark:text-slate-400">
              <span>
                {progress.users_done}/{progress.users_total} users completed
              </span>
              <span>{backfillCount(progress.prompts)} prompts processed</span>
            </div>
            <div className="text-xs text-slate-500 dark:text-slate-400">
              Requested (UTC): {backfillRange(progress)} · User windows: {backfillWindows(progress)}
            </div>
          </div>
        )}
      </div>

      {/* History */}
      <div className="card">
        <div className="border-b border-slate-100 px-5 py-4 dark:border-slate-700">
          <h3 className="text-sm font-semibold text-slate-700 dark:text-slate-200">
            Backfill history
          </h3>
          <p className="mt-1 text-xs text-slate-500 dark:text-slate-400">
            {BACKFILL_WINDOWS_HELP} Prompts processed can include prompts already stored.
          </p>
          <p className="mt-1 text-xs text-slate-500 dark:text-slate-400">
            Collection status does not guarantee complete history. Check <Link className="underline" to="/run-history">Run history</Link> for the separate audit enrichment result.
          </p>
        </div>
        <DataTable
          rows={history}
          getRowKey={(r) => r.id}
          initialSort={{ key: "started", dir: "desc" }}
          filterable
          emptyMessage={history.length ? "No runs match these filters. Clear a filter to see more." : "No backfill has run yet."}
          columns={columns}
        />
      </div>
    </div>
  );
}

function StatusPill({ status }: { status: string }) {
  const cls =
    {
      completed: "bg-green-100 text-green-700 dark:bg-green-900/30 dark:text-green-400",
      running: "bg-brand-100 text-brand-700 dark:bg-brand-900/30 dark:text-brand-400",
      partial: "bg-amber-100 text-amber-700 dark:bg-amber-900/30 dark:text-amber-400",
      failed: "bg-red-100 text-red-700 dark:bg-red-900/30 dark:text-red-400",
      cancelled: "bg-slate-100 text-slate-600 dark:bg-slate-700 dark:text-slate-300",
    }[status] ?? "bg-slate-100 text-slate-600 dark:bg-slate-700 dark:text-slate-300";
  // The shape and the word carry the meaning; the colour only reinforces it.
  return (
    <span className={`rounded-full px-2 py-0.5 text-xs font-medium ${cls}`}>
      {STATUS_WORD[status] ?? status}
    </span>
  );
}
