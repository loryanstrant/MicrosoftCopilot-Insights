import { useEffect, useState } from "react";
import { api } from "../api/client";
import LocationCharts, { type LocationMeasure, type LocationReport } from "../components/LocationCharts";
import LocationToolbar, { locationQuery } from "../components/LocationToolbar";
import { useFilters, useReportState } from "../filters/FiltersContext";
import { ReportNavigation } from "../filters/ReportNavigation";
import UsageSourceNote from "../components/UsageSourceNote";

type RequestState =
  | { query: string; report: LocationReport }
  | { query: string; failed: true };

export default function WhereUsedPage() {
  const { options, dateFrom, dateTo, apps, departments, managers, offices = [], chatTypes = [], set } = useFilters();
  const [userSearch, setSearch] = useReportState("search", "");
  const filters = { dateFrom, dateTo, apps, departments, managers, offices, chatTypes, userSearch };
  const [measure, setMeasure] = useReportState<LocationMeasure>("measure", "prompts");
  const [choices, setChoices] = useState({ apps: [] as string[], offices: [] as string[] });
  const [result, setResult] = useState<RequestState>();
  const [attempt, setAttempt] = useState(0);
  const params = locationQuery(filters);
  const search = params.has("user_search");
  const query = params.toString();

  useEffect(() => {
    const request = new AbortController();
    // Coalesce typing before requesting the report.
    const timer = window.setTimeout(() => {
      api<LocationReport>(`/metrics/where-used/locations?${query}`, { signal: request.signal })
        .then((report) => {
          if (request.signal.aborted) return;
          setChoices({ apps: report.app_options, offices: report.offices });
          setResult({ query, report });
        })
        .catch(() => {
          if (!request.signal.aborted) setResult({ query, failed: true });
        });
    }, search ? 220 : 0);
    return () => { window.clearTimeout(timer); request.abort(); };
  }, [query, attempt, search]);

  const current = result?.query === query ? result : null;
  return (
    <div className="space-y-8">
      <header>
        <h1 className="text-2xl font-bold">Where Copilot is used</h1>
        <p className="mt-1 text-sm text-slate-500 dark:text-slate-400">
          Conversation locations, chat types, and the Teams &amp; file surfaces prompts touch.
        </p>
      </header>
      <UsageSourceNote source={current && "report" in current ? current.report.source_reporting : undefined} />
      <LocationToolbar filters={filters} onChange={({ userSearch, ...patch }) => {
        if (userSearch !== undefined) setSearch(userSearch);
        if (Object.keys(patch).length) set(patch);
      }}
        measure={measure} onMeasure={setMeasure} directory={options} apps={choices.apps} offices={choices.offices} />
      <ReportNavigation />
      {current && "failed" in current ? (
        <div role="alert" className="card flex flex-wrap items-center gap-3 p-4 text-sm">
          <p>Couldn&rsquo;t load where Copilot is used.</p>
          <button type="button" className="btn-secondary" onClick={() => { setResult(undefined); setAttempt((n) => n + 1); }}>Try again</button>
        </div>
      ) : current ? (
        <LocationCharts report={current.report} measure={measure} />
      ) : (
        <p role="status" className="card flex items-center gap-2 p-4 text-sm text-slate-600 dark:text-slate-300">
          <span aria-hidden="true" className="h-4 w-4 animate-spin rounded-full border-2 border-brand-500 border-t-transparent motion-reduce:animate-none" />
          Loading locations&hellip;
        </p>
      )}
    </div>
  );
}
