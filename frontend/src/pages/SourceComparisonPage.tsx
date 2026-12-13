import { useEffect, useState } from "react";
import { api } from "../api/client";
import type { SourceAppRow, SourceComparisonReport, SourceCounts, SourceReadCoverage } from "../api/sourceComparison";
import { useEventTime } from "../auth/AuthContext";
import AppTrendLabel from "../components/AppTrendLabel";
import ChartCard from "../components/ChartCard";
import DataTable, { type Column } from "../components/DataTable";
import ExportButton from "../components/ExportButton";
import FilterBar from "../components/FilterBar";
import KpiCard from "../components/KpiCard";
import SourceNote from "../components/SourceNote";
import { metricsQuery, useFilters, useReportState } from "../filters/FiltersContext";
import { copilotAppName } from "../lib/copilotApps";
import { fmtDate } from "../lib/format";
import { reportEligibilityNote, sourceAppRows, sourceComparisonApps, sourceComparisonQuery, sourceCount, sourceReadLabel, sourceReason, SOURCE_STATUS_OPTIONS, type SourceStatusFilter } from "../lib/sourceComparison";

const COUNT_COLUMNS: [keyof SourceCounts, string][] = [
  ["history", "History prompts"], ["audit", "Audit prompts"],
  ["both", "Both sources"], ["combined", "Combined prompts"],
  ["content_available", "Text available"],
];
const COLUMNS: Column<SourceAppRow>[] = [
  { key: "app", header: "App", fill: true, accessor: (r) => copilotAppName(r.app), render: (r) => <AppTrendLabel app={r.app} /> },
  ...COUNT_COLUMNS.map(([key, header]): Column<SourceAppRow> => ({
    key, header, type: "number", align: "right", accessor: (r) => r[key], render: (r) => sourceCount(r[key]),
  })),
];

function Coverage({ name, coverage }: { name: string; coverage: SourceReadCoverage }) {
  const { fmtDateTime } = useEventTime();
  return (
    <div className="space-y-1 text-xs text-slate-600 dark:text-slate-300">
      <p className="font-semibold">{name}: {sourceReadLabel(coverage.status)}</p>
      <p>Recorded successful-read bounds (UTC): {coverage.window_start && coverage.window_end ? `${fmtDate(coverage.window_start)} to ${fmtDate(coverage.window_end)}` : "Not verified"}</p>
      <p>Fetched: {coverage.fetched_at ? fmtDateTime(coverage.fetched_at) : "Not recorded"}</p>
      <p>Selected accounts: {sourceCount(coverage.selected_accounts)}; read: {sourceCount(coverage.successful_accounts)}; unread: {sourceCount(coverage.unread_accounts)}; refused: {sourceCount(coverage.refused_accounts)}</p>
    </div>
  );
}

type Result = { key: string; report: SourceComparisonReport } | { key: string; failed: true };

export default function SourceComparisonPage() {
  const filters = useFilters();
  const [result, setResult] = useState<Result>();
  const [attempt, setAttempt] = useState(0);
  const [search, setSearch] = useReportState("search", "");
  const [status, setStatus] = useReportState<SourceStatusFilter>("status", "all");
  const query = sourceComparisonQuery(metricsQuery(filters));
  const key = `${query}|${attempt}`;

  useEffect(() => {
    const request = new AbortController();
    api<SourceComparisonReport>(`/metrics/source-comparison${query}`, { signal: request.signal }).then(
      (report) => { if (!request.signal.aborted) setResult({ key, report }); },
      () => { if (!request.signal.aborted) setResult({ key, failed: true }); },
    );
    return () => request.abort();
  }, [query, key]);

  const current = result?.key === key ? result : null;
  const report = current && "report" in current ? current.report : null;
  const sourceFilterKnown = !!report && report.apps.every((r) => r.history_only != null && r.audit_only != null && r.both != null);
  const tableStatus = sourceFilterKnown ? status : "all";
  const rows = sourceAppRows(report?.apps ?? [], search, tableStatus);
  const summary = report?.summary;
  const exportQuery = sourceComparisonQuery(query, search, tableStatus);
  const noObserved = report?.status === "complete" && summary?.combined === 0;

  return (
    <div className="space-y-6">
      <header>
        <h1 className="text-2xl font-bold">Source comparison</h1>
        <p className="mt-1 text-sm text-slate-500 dark:text-slate-400">Which prompts each source recorded, and where the sources overlap.</p>
      </header>
      <SourceNote>Prompts found in both sources count once. Audit events are not prompt counts.</SourceNote>
      <FilterBar subject="observed-prompts" appOptions={sourceComparisonApps(report?.app_options ?? [], filters.apps)} />
      <p className="text-xs muted">Report dates use UTC. Date, person, department, manager, country, office, app and test-activity filters apply. Task type and chat type do not narrow this comparison.</p>
      {!current && <p role="status" className="card flex items-center gap-2 p-4 text-sm text-slate-600 dark:text-slate-300">
        <span aria-hidden="true" className="h-4 w-4 animate-spin rounded-full border-2 border-brand-500 border-t-transparent motion-reduce:animate-none" />
        Loading source comparison...
      </p>}
      {current && "failed" in current && <div role="alert" className="card flex items-center gap-3 p-4 text-sm">
        <p>Could not load source comparison</p>
        <button type="button" className="btn-secondary" onClick={() => setAttempt((n) => n + 1)}>Try again</button>
      </div>}
      {report && <>
        {report.mode === "validation_only" && <SourceNote tone="preview"><strong>Validation only.</strong> These two-source figures do not replace the History-based reports. Production replay coverage has not been validated.</SourceNote>}
        {report.status !== "complete" && <SourceNote tone={report.status === "partial" ? "partial" : "info"}>{report.status !== "partial" && <strong>{sourceReadLabel(report.status)}. </strong>}Counts describe stored evidence only. Unavailable source counts are not zero.</SourceNote>}
        <div className="grid grid-cols-5 gap-4">
          <KpiCard label="Observed prompts" value={sourceCount(summary?.combined)} hint="Each prompt counted once" info="Distinct validated prompt identities found in either source, for the report filters above. Audit events and unresolved candidates are excluded." />
          <KpiCard label="Both sources" value={sourceCount(summary?.both)} hint="Exact identity matches" info="Prompts with the complete validated identity in both sources. The overlap is counted once in Observed prompts." />
          <KpiCard label="Audit only" value={sourceCount(summary?.audit_only)} hint="Prompt text may be unavailable" info="Validated prompts found in Audit but not in History, using audit event time until History supplies a send time." />
          <KpiCard label="History only" value={sourceCount(summary?.history_only)} hint="App may not be confirmed" info="Validated prompts found in History but not in Audit. Without an exact audit host, their History app label is not confirmed." />
          <KpiCard label="Prompt text available" value={sourceCount(summary?.content_available)} hint="Collected wording, not reading access" info="Prompts whose original wording was collected. This does not grant permission to read that wording; missing wording is not the same as permission-hidden wording." />
        </div>
        <section aria-label="Source coverage" className="card space-y-3 p-4">
          <div className="grid grid-cols-2 gap-6">
            <Coverage name="History" coverage={report.coverage.history} />
            <Coverage name="Audit" coverage={report.coverage.audit} />
          </div>
          <p className="text-xs muted">{reportEligibilityNote(report.report_eligibility_gap)}</p>
          <details className="text-xs muted"><summary className="cursor-pointer font-medium">Source qualifications</summary><ul className="mt-2 list-inside list-disc space-y-1">{report.notes.map((note, i) => <li key={i}>{note}</li>)}</ul></details>
          <p className="text-xs muted">Reconciliation revision: {report.revision ?? "Not available"}. Read bounds can contain gaps; successful reads do not guarantee publication completeness. Audit-only prompts use audit event time; later History can revise dates and app labels.</p>
        </section>
        {noObserved && <div className="card space-y-3 p-5 text-sm">
          <p>No observed prompts in this selection</p><p className="muted">A recent empty read is not proof of no usage.</p>
          <button type="button" className="btn-secondary" onClick={filters.reset}>Clear filters</button>
        </div>}
        <ChartCard title="Prompts by app" subtitle="App labels use exact matched audit hosts where available. Unknown counts mean that source was not verified." flush
          action={<ExportButton path={`/metrics/source-comparison.csv${exportQuery}`} filename="source-comparison.csv" label="Export CSV" />}>
          <div className="space-y-3 border-b border-slate-100 p-4 dark:border-slate-700">
            <label className="block max-w-sm text-xs font-medium text-slate-500 dark:text-slate-400" htmlFor="source-search">Search apps
              <input id="source-search" className="input mt-1" type="search" placeholder="Search apps" value={search} maxLength={256} onChange={(e) => setSearch(e.target.value)} />
            </label>
            <div className="flex flex-wrap items-center gap-2" role="group" aria-label="Source status">
              {SOURCE_STATUS_OPTIONS.map((option) => <button key={option.value} type="button" aria-pressed={tableStatus === option.value}
                disabled={option.value !== "all" && !sourceFilterKnown}
                className={tableStatus === option.value ? "btn-primary px-3 py-1.5 text-xs" : "btn-secondary px-3 py-1.5 text-xs"}
                onClick={() => setStatus(option.value)}>{tableStatus === option.value ? "\u25cf " : "\u25cb "}{option.label}</button>)}
            </div>
            {!sourceFilterKnown && <p className="text-xs muted">Source-status filters are unavailable until source-presence counts are verified for every app.</p>}
            <p className="text-xs muted">Summary cards cover all apps in the report filters. Search and source status narrow app rows and the CSV only; each row keeps its full source counts.</p>
          </div>
          <DataTable rows={rows} columns={COLUMNS} getRowKey={(r) => r.app} initialSort={{ key: "app", dir: "asc" }} showSortDirection
            emptyMessage={noObserved ? "No observed prompts in this selection" : rows.length === 0 && (search.trim() || status !== "all") ? "No apps match your search" : "No app counts available for this selection."} />
          <div aria-live="polite" className="flex items-center gap-3 px-5 py-3 text-xs muted">
            <span>{rows.length} of {report.apps.length} apps</span>
            {(search || status !== "all") && <button type="button" className="font-medium text-brand-600 underline dark:text-brand-400" onClick={() => { setSearch(""); setStatus("all"); }}>Clear search</button>}
          </div>
        </ChartCard>
        <section className="card space-y-3 p-5" aria-labelledby="unresolved-heading">
          <h2 id="unresolved-heading" className="text-sm font-semibold text-slate-700 dark:text-slate-200">Unresolved activity</h2>
          <p className="text-sm">Audit events: <strong>{sourceCount(report.unresolved.events)}</strong>. Unresolved prompt candidates: <strong>{sourceCount(report.unresolved.candidates)}</strong>.</p>
          <p className="text-xs muted">These are separate measures. They are not added together or included in observed prompt totals. No prompt text or raw audit payload is shown or exported.</p>
          {!!report.event_hosts?.length && <>
            <h3 className="text-sm font-medium">Audit events without message references by recorded host</h3>
            <p className="text-xs muted">Only in-scope events with a recognised host are shown, by audit event date. These are part of the unresolved events above, not additional prompts or conversations. Missing records do not rule out usage.</p>
            <ul className="space-y-1 text-sm tabular-nums">
              {report.event_hosts.map(({ app, events }) => <li key={app}><AppTrendLabel app={app} />: {sourceCount(events)}</li>)}
            </ul>
          </>}
          {report.unresolved.reasons.length > 0 && <DataTable rows={report.unresolved.reasons} getRowKey={(r) => r.reason} initialSort={{ key: "reason", dir: "asc" }} filterable showSortDirection columns={[
            { key: "reason", header: "Reason", accessor: (r) => sourceReason(r.reason), fill: true },
            { key: "count", header: "Prompt candidates", type: "number", align: "right", filterable: false, accessor: (r) => r.count, render: (r) => sourceCount(r.count) },
          ]} />}
        </section>
      </>}
    </div>
  );
}
