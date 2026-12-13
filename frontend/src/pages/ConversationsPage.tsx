import { useEffect, useMemo, useState } from "react";
import InfoTip from "../components/InfoTip";
import { useSpecialistReport } from "./useSpecialistReport";
import type { TaskRow } from "../api/types";
import { useAuth } from "../auth/AuthContext";
import DataTable from "../components/DataTable";
import EmptyState from "../components/EmptyState";
import FilterBar from "../components/FilterBar";
import SourceNote from "../components/SourceNote";
import TaskDrawer from "../components/TaskDrawer";
import { metricsQuery, useFilters, useReportState } from "../filters/FiltersContext";
import { TASK_TABLE_NOTE, taskColumns } from "../lib/taskColumns";
import { useCreditPrice } from "../lib/useCreditPrice";

const LIMIT = 2000;

export default function ConversationsPage() {
  const filters = useFilters();
  const { user, eventTime: { fmtDateTime } } = useAuth();
  const [selected, setSelected] = useState<string | null>(null);
  // Searching what people typed belongs to the prompt reader, like the text
  // itself (issue #19). Without the role the box is absent rather than
  // disabled, and no request ever carries `search`, so the API's 403 is not
  // reachable from this page.
  const canSearch = user?.can_read_prompts ?? false;
  const [search, setSearch] = useReportState("search", "");
  const [term, setTerm] = useState(search.trim());
  const price = useCreditPrice();
  const params = new URLSearchParams(metricsQuery(filters));
  params.set("limit", String(LIMIT));
  if (canSearch && term) params.set("search", term);
  const { data, status } = useSpecialistReport<TaskRow[]>(`/metrics/tasks?${params}`, "conversations");
  const rows = data ?? [];
  const hasCredits = rows.some((r) => r.credits != null);
  const columns = useMemo(
    () => taskColumns({ fmtDateTime, showPerson: true, showApp: true, showCredits: hasCredits, price }),
    [fmtDateTime, hasCredits, price],
  );

  // Debounced, so typing a phrase is one search of every prompt rather than
  // one per keystroke.
  useEffect(() => {
    const id = window.setTimeout(() => setTerm(search.trim()), 300);
    return () => window.clearTimeout(id);
  }, [search]);

  return (
    <div className="space-y-8">
      <div>
        <h1 className="text-2xl font-bold">
          Conversations
          <InfoTip>
            One row per Copilot conversation, in every app: what was asked, the Brief score from
            Azure OpenAI, and — for a task handed over to Cowork — the tools it
            used. The App column names the app and, underneath it, where the person was when they
            asked. A handed-over task is marked &ldquo;◆ task&rdquo; there too, and the columns
            only it can answer are empty on everything else. Scheduled runs are included; test
            activity is left out unless included in the filters.
          </InfoTip>
        </h1>
        <p className="mt-1 text-sm text-slate-500 dark:text-slate-400">
          Recorded conversations in this selection, newest first. Select a row for details.
          {!canSearch && " Reading or searching other people’s prompts requires the Prompt reader role."}
        </p>
      </div>

      <FilterBar extraActiveCount={Number(canSearch && !!search.trim())}
        onResetExtra={() => { setSearch(""); setTerm(""); }} />

      {canSearch && (
        <div className="card flex flex-wrap items-end gap-3 p-4">
          <div className="min-w-0 grow basis-64">
            <label
              htmlFor="task-search"
              className="mb-1 block text-xs font-medium text-slate-500 dark:text-slate-400"
            >
              Search what people typed
            </label>
            <input
              id="task-search"
              type="search"
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              placeholder="A word or phrase from a prompt, or a person's name"
              className="input h-[38px]"
            />
          </div>
          {search && (
            <button onClick={() => setSearch("")} className="btn-secondary h-[38px]">
              Clear
            </button>
          )}
        </div>
      )}

      {canSearch && search.trim() !== term ? <p role="status">Updating search…</p> : status ?? <>
      <EmptyState what="Copilot conversations" show={rows.length === 0 && filters.activeCount === 0 && !term} />

      {hasCredits && (
        <SourceNote tone="preview" className="max-w-3xl">
          Credit figures come from Microsoft&rsquo;s Copilot cost management API, which is a preview
          release. Microsoft can change it without notice, and what it reports can change with it.
        </SourceNote>
      )}

      <div className="card overflow-hidden">
        <DataTable
          rows={rows}
          columns={columns}
          getRowKey={(r) => r.conversation_id}
          initialSort={{ key: "started", dir: "desc" }}
          filterable
          emptyMessage="No conversations match. Clear the search or widen the filters."
          maxBodyHeight="max(240px, calc(100vh - 22rem))"
          rowClassName={(r) =>
            `cursor-pointer transition-colors hover:bg-slate-50 dark:hover:bg-slate-700/40 ${
              r.conversation_id === selected ? "bg-brand-50 dark:bg-brand-900/20" : ""
            }`
          }
          onRowClick={(r) => setSelected(r.conversation_id)}
        />
        <p className="border-t border-slate-100 px-5 py-3 text-xs text-slate-500 dark:border-slate-700 dark:text-slate-400">
          {TASK_TABLE_NOTE}
        </p>
      </div>

      {rows.length >= LIMIT && (
        <p className="text-xs text-slate-400 dark:text-slate-500">
          Showing the newest {LIMIT.toLocaleString()} conversations. Narrow the dates to see older
          ones.
        </p>
      )}

      </>}

      {selected && <TaskDrawer taskId={selected} onClose={() => setSelected(null)} />}
    </div>
  );
}
