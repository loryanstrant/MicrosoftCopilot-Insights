import { useEffect, useMemo, useState } from "react";
import { ApiError } from "../api/client";
import { fetchFrustration, type FrustrationFindingFilter, type FrustrationReport, type FrustrationRow } from "../api/frustration";
import { useAuth } from "../auth/AuthContext";
import DataTable, { type Column } from "../components/DataTable";
import FilterBar from "../components/FilterBar";
import FrustrationAssessment from "../components/FrustrationAssessment";
import InfoTip from "../components/InfoTip";
import KpiCard from "../components/KpiCard";
import TaskDrawer from "../components/TaskDrawer";
import { filterDeps, metricsQuery, useFilters, useReportState } from "../filters/FiltersContext";
import { copilotAppName } from "../lib/copilotApps";
import {
  FINDING_FILTERS,
  assessmentRank,
  DEFAULT_FINDING,
  frustrationActiveCount,
  findingCoverage,
  frustrationDenominator,
  frustrationRowKey,
  frustrationShare,
  isFindingFilter,
  listedRowsNote,
  matchesFrustrationSearch,
} from "../lib/frustration";

/**
 * Frustrated prompts — where somebody told Copilot it had got it wrong.
 *
 * Two findings, recorded independently: frustration aimed at Copilot, and a
 * corrective instruction that the surrounding conversation supports. A prompt
 * can carry both, so the two counts overlap and are never added together.
 *
 * The counts come from the whole selection rather than from the rows listed,
 * and the percentage counts only the prompts that could be judged
 * (``docs/specs/frustrated-prompts.md``).
 */
export default function FrustratedPromptsPage() {
  const filters = useFilters();
  const { eventTime: { fmtDayTime } } = useAuth();
  const [finding, setFinding] = useReportState<FrustrationFindingFilter>("finding", DEFAULT_FINDING);
  const [find, setFind] = useReportState("find", "");
  const [search, setSearch] = useState(find.trim());
  const [retry, setRetry] = useState(0);
  const [selected, setSelected] = useState<string | null>(null);
  const [result, setResult] = useState<{
    key: string;
    data: FrustrationReport | null;
    denied: boolean;
  } | null>(null);

  const query = metricsQuery(filters);
  const key = `${retry}:${query}:${finding}`;
  const report = result?.key === key ? result.data : undefined;
  const denied = result?.key === key && result.denied;

  // Debounced, so typing a name is one pass over the rows rather than one per
  // keystroke. The rows are already here: this search never leaves the browser.
  useEffect(() => {
    const id = window.setTimeout(() => setSearch(find.trim()), 250);
    return () => window.clearTimeout(id);
  }, [find]);

  useEffect(() => {
    const controller = new AbortController();
    let active = true;
    (async () => {
      try {
        const data = await fetchFrustration(query, finding, controller.signal);
        if (active) setResult({ key, data, denied: false });
      } catch (err) {
        if (controller.signal.aborted) return;
        if (active) {
          setResult({ key, data: null, denied: err instanceof ApiError && err.status === 403 });
        }
      }
    })();
    return () => {
      active = false;
      controller.abort();
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [filterDeps(filters), finding, retry]);

  const rows = useMemo(
    () =>
      (report?.rows ?? []).filter((r) =>
        matchesFrustrationSearch(r, copilotAppName(r.app), search),
      ),
    [report, search],
  );

  const columns = useMemo<Column<FrustrationRow>[]>(
    () => [
      {
        key: "sent",
        header: "Sent",
        type: "date",
        accessor: (r) => r.created_at,
        render: (r) => <span className="whitespace-nowrap">{fmtDayTime(r.created_at)}</span>,
        filterable: false,
      },
      {
        key: "person",
        header: "Person",
        accessor: (r) => r.user_name ?? "",
        render: (r) => (
          <span className="whitespace-nowrap font-medium text-slate-800 dark:text-slate-100">
            {r.user_name || "Not named"}
          </span>
        ),
      },
      {
        key: "app",
        header: "App",
        accessor: (r) => copilotAppName(r.app),
        filter: "select",
      },
      {
        key: "assessment",
        header: "Assessment",
        type: "number",
        accessor: (r) => assessmentRank(r),
        render: (r) => <FrustrationAssessment row={r} />,
        // The chooser above the table already cuts on the findings; a text box
        // here would filter the rank number rather than the words.
        filterable: false,
      },
      {
        key: "conversation",
        header: "Conversation",
        render: (r) => (
          <button
            type="button"
            onClick={() => setSelected(r.conversation_id)}
            className="whitespace-nowrap text-xs font-medium text-brand-600 hover:underline dark:text-brand-400"
          >
            Open conversation →
          </button>
        ),
      },
    ],
    [fmtDayTime],
  );

  const share = frustrationShare(report?.summary ?? null);
  const extraActiveCount = frustrationActiveCount(finding, search);
  const listNote = report ? listedRowsNote(report.rows.length, report.total_rows) : null;

  return (
    <div className="space-y-8">
      <div>
        <h1 className="text-2xl font-bold">
          Frustrated prompts
          <InfoTip>
            Two separate findings, recorded one prompt at a time: clear frustration aimed at
            Copilot, and a repeated or corrective request supported by earlier and current
            user prompts. No Copilot response is read, and a correction is not proof of failure. A prompt can carry
            both, so the two counts overlap. Percentages use only prompts whose frustration could be judged.
          </InfoTip>
        </h1>
        <p className="mt-1 text-sm text-slate-500 dark:text-slate-400">
          Clear frustration directed at Copilot, and corrective instructions supported by the
          conversation.
        </p>
      </div>

      {/* Every Copilot app, so the app slicer is live here and the bar's
          default scope is the right one. Said out loud because the pages
          either side of it in the menu are not all the same. */}
      <FilterBar
        appScope="all"
        extraActiveCount={extraActiveCount}
        onResetExtra={() => {
          setFinding(DEFAULT_FINDING);
          setFind("");
          // Cleared here as well as through the debounce, so the Reset count
          // drops the moment it is pressed rather than a quarter-second later.
          setSearch("");
        }}
      />

      <div className="card border-l-4 border-l-brand-500 p-5 text-sm text-slate-600 dark:text-slate-300">
        <span className="font-semibold text-slate-800 dark:text-slate-100">
          Separate from the Brief score
        </span>{" "}
        — These are model assessments of the recorded exchange, not a measure of a person&rsquo;s
        performance or proof that Copilot failed. Swearing alone is not frustration.
      </div>

      {denied ? (
        <div className="card p-5 text-sm" role="alert">
          <span aria-hidden>○ </span>
          These findings are not available to your account.
        </div>
      ) : report === undefined ? (
        <div className="card muted p-6 text-sm" role="status">
          <span aria-hidden>◐ </span>
          Loading frustrated prompts…
        </div>
      ) : report === null ? (
        <div className="card flex items-center gap-3 p-5 text-sm" role="alert">
          <span>
            <span aria-hidden>○ </span>
            Frustrated prompts did not load.
          </span>
          <button
            type="button"
            className="btn-secondary px-3 py-1 text-xs"
            onClick={() => setRetry((n) => n + 1)}
          >
            Try again
          </button>
        </div>
      ) : (
        <>
          <div className="grid gap-5 sm:grid-cols-2 lg:grid-cols-4">
            <KpiCard
              label="Frustration"
              value={report.summary.frustration.toLocaleString()}
              hint="Prompts directed at Copilot"
              info="Prompts where the person made their frustration with Copilot plain. Strong language on its own does not count; frustration aimed at something else does not either."
            />
            <KpiCard
              label="Corrective instructions"
              value={report.summary.correction.toLocaleString()}
              hint="Earlier and current user prompts checked"
              info="Prompts telling Copilot to put something right. Counted from the user prompts, without reading Copilot responses or claiming Copilot failed."
            />
            <KpiCard
              label="Prompts showing frustration"
              value={share ?? "Unavailable"}
              hint={frustrationDenominator(report.summary)}
            />
            <KpiCard
              label="People with a frustrated prompt"
              value={report.summary.people_with_frustration.toLocaleString()}
              hint={`Among ${report.summary.people_assessable.toLocaleString()} people with assessable prompts`}
            />
          </div>

          <p className="text-xs text-slate-600 dark:text-slate-300">
            {findingCoverage(report.summary)}
          </p>

          <div className="card flex flex-wrap items-end gap-3 p-4">
            <div>
              <label
                htmlFor="frustration-finding"
                className="mb-1 block text-xs font-medium text-slate-500 dark:text-slate-400"
              >
                Show prompts
              </label>
              <select
                id="frustration-finding"
                value={finding}
                onChange={(e) => {
                  if (isFindingFilter(e.target.value)) setFinding(e.target.value);
                }}
                className="input h-[38px] w-56"
              >
                {FINDING_FILTERS.map((f) => (
                  <option key={f.value} value={f.value}>
                    {f.label}
                  </option>
                ))}
              </select>
            </div>
            <div className="min-w-[16rem] grow">
              <label
                htmlFor="frustration-find"
                className="mb-1 block text-xs font-medium text-slate-500 dark:text-slate-400"
              >
                Filter people and apps
              </label>
              <input
                id="frustration-find"
                type="search"
                value={find}
                onChange={(e) => setFind(e.target.value)}
                placeholder="A person, an app, or a finding"
                className="input h-[38px]"
              />
            </div>
            {find && (
              <button type="button" onClick={() => setFind("")} className="btn-secondary h-[38px]">
                Clear
              </button>
            )}
            {/* Says what the box can and cannot reach, so nobody searches for a
                phrase from a prompt and reads the empty result as "nobody said
                that" (docs/specs/access-model.md). */}
            <p className="basis-full text-xs text-slate-600 dark:text-slate-300">
              <span aria-hidden>○ </span>
              This box filters the listed rows by person, app and finding. It does not search
              what anybody typed. The counts above cover the whole selection, whichever findings
              you choose to list — neither this box nor <em>Show prompts</em> changes them.
            </p>
          </div>

          <div className="card overflow-hidden">
            <DataTable
              rows={rows}
              columns={columns}
              getRowKey={frustrationRowKey}
              initialSort={{ key: "sent", dir: "desc" }}
              showSortDirection
              filterable
              emptyMessage={
                search || finding !== "all"
                  ? "No prompt matches this search."
                  : report.summary.eligible === 0
                    ? "No prompts in this selection could be assessed yet."
                    : "No prompts with a finding in this selection."
              }
              maxBodyHeight="max(240px, calc(100vh - 28rem))"
              rowClassName={(r) =>
                `transition-colors hover:bg-slate-50 dark:hover:bg-slate-700/40 ${
                  r.conversation_id === selected ? "bg-brand-50 dark:bg-brand-900/20" : ""
                }`
              }
            />
          </div>

          {listNote && (
            <p className="text-xs text-slate-600 dark:text-slate-300">{listNote}</p>
          )}
        </>
      )}

      {selected && <TaskDrawer taskId={selected} onClose={() => setSelected(null)} />}
    </div>
  );
}
