import { useEffect, useMemo, useState } from "react";
import InfoTip from "../components/InfoTip";
import { api } from "../api/client";
import type { TaskRow } from "../api/types";
import { useAuth } from "../auth/AuthContext";
import DataTable from "../components/DataTable";
import EmptyState from "../components/EmptyState";
import FilterBar from "../components/FilterBar";
import SourceNote from "../components/SourceNote";
import TaskDrawer from "../components/TaskDrawer";
import { filterDeps, metricsQuery, useFilters } from "../filters/FiltersContext";
import { TASK_TABLE_NOTE, taskColumns } from "../lib/taskColumns";
import { useCreditPrice } from "../lib/useCreditPrice";

const LIMIT = 2000;

export default function ConversationsPage() {
  const filters = useFilters();
  const { user, eventTime: { fmtDateTime } } = useAuth();
  const [rows, setRows] = useState<TaskRow[]>([]);
  const [loaded, setLoaded] = useState(false);
  const [selected, setSelected] = useState<string | null>(null);
  // Searching what people typed belongs to the prompt reader, like the text
  // itself (issue #19). Without the role the box is absent rather than
  // disabled, and no request ever carries `search`, so the API's 403 is not
  // reachable from this page.
  const canSearch = user?.can_read_prompts ?? false;
  const [search, setSearch] = useState("");
  const [term, setTerm] = useState("");
  const price = useCreditPrice();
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

  useEffect(() => {
    let active = true;
    (async () => {
      try {
        const params = new URLSearchParams(metricsQuery(filters).replace(/^\?/, ""));
        params.set("limit", String(LIMIT));
        if (canSearch && term) params.set("search", term);
        const data = await api<TaskRow[]>(`/metrics/tasks?${params.toString()}`);
        if (active) setRows(data);
      } catch {
        /* the empty state covers it */
      } finally {
        if (active) setLoaded(true);
      }
    })();
    return () => {
      active = false;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [filterDeps(filters), canSearch, term]);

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
            activity is left out.
          </InfoTip>
        </h1>
        <p className="mt-1 text-sm text-slate-500 dark:text-slate-400">
          Every Microsoft Copilot conversation, newest first — a question typed into Copilot Chat
          as much as a task handed over to Cowork. Select a row to read the user prompts, follow-ups and
          coaching.
        </p>
      </div>

      <FilterBar />

      {canSearch && (
        <div className="card flex flex-wrap items-end gap-3 p-4">
          <div className="min-w-[16rem] grow">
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

      <EmptyState show={loaded && rows.length === 0 && filters.activeCount === 0 && !term} />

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
          emptyMessage={
            loaded ? "No conversations match this selection." : "Loading conversations…"
          }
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

      {/* Says why the box is there, or why it isn't: a reader who was about to
          search should not have to guess (docs/specs/access-model.md). */}
      <p className="text-xs text-slate-400 dark:text-slate-500">
        {canSearch
          ? "Text search across prompts is available."
          : "Text search across prompts is also hidden."}
      </p>

      {selected && <TaskDrawer taskId={selected} onClose={() => setSelected(null)} />}
    </div>
  );
}
