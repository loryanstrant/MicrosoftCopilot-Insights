import { copilotAppName } from "../lib/copilotApps";
// The use-case catalogue: what people use Copilot for, named consistently across
// people, with who does it, how much, and whether it's spreading.
//
// Every app since phase 7b, not Cowork alone — which is why each entry says
// which apps it happens in and how many of its conversations anybody actually
// handed over. A use case nobody delegates is still a use case worth knowing
// about, and the Cowork-shaped suggestions are not honest answers for it
// (docs/specs/phase-7-every-app.md).
import { useEffect, useMemo, useState } from "react";
import { createPortal } from "react-dom";
import { Link } from "react-router-dom";
import { Bar, BarChart, CartesianGrid, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { api, ApiError } from "../api/client";
import type { CatalogueReport, UseCaseDetail } from "../api/types";
import { useAuth, useEventTime } from "../auth/AuthContext";
import ChartTooltip from "../components/ChartTooltip";
import DataTable, { type Column } from "../components/DataTable";
import FilterBar from "../components/FilterBar";
import KpiCard from "../components/KpiCard";
import SourceNote from "../components/SourceNote";
import TaskDrawer from "../components/TaskDrawer";
import { CHART_COLORS } from "../components/chartTheme";
import { filterDeps, metricsQuery, useFilters } from "../filters/FiltersContext";
import {
  DECISION,
  FUNCTION_LABEL,
  ROUTE,
  RouteTag,
  SOURCE_LABEL,
  ScoreTag,
  TASK_TYPE_LABEL,
  TrendTag,
  label,
} from "../lib/analysis";
import { fmtCreditsMoney, fmtDate } from "../lib/format";
import { useCreditPrice } from "../lib/useCreditPrice";
import { taskColumns } from "../lib/taskColumns";
import { UNAVAILABLE, UNAVAILABLE_HINT, unavailableNote } from "../lib/promptsOnly";

type Row = CatalogueReport["use_cases"][number];

const COLUMNS: Column<Row>[] = [
  {
    key: "name",
    header: "Use case",
    accessor: (r) => r.name,
    render: (r) => (
      <span className="block max-w-[18rem]" title={r.description ?? undefined}>
        <span className="font-medium text-slate-800 dark:text-slate-100">{r.name}</span>
        {r.candidate && (
          <span className="ml-2 whitespace-nowrap text-xs text-brand-600 dark:text-brand-400" title="Done separately by enough people to suggest delivering it once">
            ◆ opportunity
          </span>
        )}
      </span>
    ),
  },
  { key: "people", header: "People", type: "number", align: "right", accessor: (r) => r.people, filterable: false },
  {
    key: "apps",
    header: "Apps",
    accessor: (r) => (r.apps ?? []).map(copilotAppName).join(", "),
    render: (r) => {
      const apps = (r.apps ?? []).map(copilotAppName);
      return (
        <div className="max-w-[14rem]">
          <div className="truncate" title={apps.join(" · ") || undefined}>
            {apps.length > 0 ? apps.join(", ") : <span className="text-slate-400">—</span>}
          </div>
          {/* Said in words, because it changes what the suggested route on the
              right can honestly mean: nobody hands this work over, so building
              a shared Cowork skill for it would be answering a question nobody
              asked. */}
          {(r.cowork_tasks ?? 0) === 0 && (
            <div
              className="text-xs text-slate-400 dark:text-slate-500"
              title="No conversation in this use case was handed over to Cowork — people type the question and read the answer"
            >
              ○ nobody hands it over
            </div>
          )}
        </div>
      );
    },
  },
  { key: "typed", header: "Typed", type: "number", align: "right", accessor: (r) => r.typed, filterable: false },
  {
    key: "runs",
    header: "Scheduled runs",
    type: "number",
    align: "right",
    accessor: (r) => r.scheduled_runs,
    render: (r) =>
      r.scheduled_runs ? (
        <span>{r.scheduled_runs.toLocaleString()}</span>
      ) : (
        <span className="text-slate-400">—</span>
      ),
    filterable: false,
  },
  { key: "type", header: "Type", accessor: (r) => label(TASK_TYPE_LABEL, r.task_type) },
  { key: "function", header: "Function", accessor: (r) => label(FUNCTION_LABEL, r.business_function) },
  {
    key: "trend",
    header: "Trend",
    accessor: (r) => r.trend,
    render: (r) => <TrendTag trend={r.trend} />,
  },
  {
    key: "score",
    header: "Brief",
    type: "number",
    align: "right",
    accessor: (r) => r.average_score,
    render: (r) => <ScoreTag score={r.average_score == null ? null : Math.round(r.average_score * 10) / 10} compact />,
    filterable: false,
  },
  {
    key: "route",
    header: "Suggested route",
    accessor: (r) => (r.route ? ROUTE[r.route].short : ""),
    render: (r) => <RouteTag route={r.route} />,
  },
];

function Section({ title, children }: { title: string; children: React.ReactNode }) {
  return (
    <section className="space-y-2">
      <h3 className="text-xs font-semibold uppercase tracking-wide text-slate-400">{title}</h3>
      {children}
    </section>
  );
}

function MergeControl({
  current,
  options,
  onMerged,
}: {
  current: string;
  options: Row[];
  onMerged: (into: string) => void;
}) {
  const [into, setInto] = useState("");
  const [busy, setBusy] = useState(false);
  const [note, setNote] = useState<string | null>(null);
  const choices = options.filter((o) => o.use_case_id !== current).sort((a, b) => a.name.localeCompare(b.name));
  async function merge() {
    if (!into) return;
    setBusy(true);
    setNote(null);
    try {
      const res = await api<{ merged: number; name: string }>(
        `/admin/use-cases/${encodeURIComponent(current)}/merge`,
        { method: "POST", body: JSON.stringify({ into }) },
      );
      setNote(`● Merged into ${res.name}.`);
      onMerged(into);
    } catch (err) {
      setNote(`○ Not merged — ${err instanceof ApiError ? err.message : "the merge failed."}`);
    } finally {
      setBusy(false);
    }
  }
  return (
    <div className="space-y-2 rounded-lg border border-slate-200 p-3 text-sm dark:border-slate-700">
      <div className="font-medium text-slate-700 dark:text-slate-200">Same work as another entry?</div>
      <p className="text-xs text-slate-500 dark:text-slate-400">
        Merge it in, and its labels count towards that entry from now on. Rebuilding the catalogue
        in Settings regroups everything from scratch.
      </p>
      <div className="flex flex-wrap gap-2">
        <select className="input max-w-xs" value={into} onChange={(e) => setInto(e.target.value)} aria-label="Merge into">
          <option value="">Choose a use case…</option>
          {choices.map((o) => (
            <option key={o.use_case_id} value={o.use_case_id}>
              {o.name}
            </option>
          ))}
        </select>
        <button type="button" className="btn-secondary" onClick={merge} disabled={!into || busy}>
          {busy ? "◐ Merging…" : "Merge"}
        </button>
      </div>
      {note && <div role="status" className="text-xs text-slate-600 dark:text-slate-300">{note}</div>}
    </div>
  );
}

function UseCaseDrawer({
  id,
  query,
  all,
  isAdmin,
  onClose,
  onChanged,
}: {
  id: string;
  query: string;
  all: Row[];
  isAdmin: boolean;
  onClose: () => void;
  onChanged: (next: string | null) => void;
}) {
  const { fmtDateTime } = useEventTime();
  const [detail, setDetail] = useState<UseCaseDetail | null>(null);
  const [error, setError] = useState(false);
  const [task, setTask] = useState<string | null>(null);
  const price = useCreditPrice();
  // The drawer is narrower than the Conversations page, so only what identifies
  // a conversation.
  // The detail response flags withheld wording once, on its envelope rather
  // than on each recent task, so the task column is told (issue #19).
  const cols = useMemo(
    () =>
      taskColumns({ fmtDateTime, showPerson: true, textHidden: detail?.text_hidden }).filter((c) =>
        ["started", "person", "title"].includes(c.key),
      ),
    [fmtDateTime, detail?.text_hidden],
  );

  useEffect(() => {
    let cancelled = false;
    setDetail(null);
    setError(false);
    api<UseCaseDetail>(`/metrics/use-cases/${encodeURIComponent(id)}${query}`)
      .then((d) => !cancelled && setDetail(d))
      .catch(() => !cancelled && setError(true));
    return () => {
      cancelled = true;
    };
  }, [id, query]);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && !task && onClose();
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose, task]);

  const d = detail;
  const weekly = (d?.weekly ?? []).map((w) => ({ ...w, label: fmtDate(w.week) }));
  const opp = d?.opportunity;

  return createPortal(
    <div className="fixed inset-0 z-30 flex justify-end" role="dialog" aria-modal="true" aria-label="Use case">
      <button type="button" aria-label="Close" className="absolute inset-0 bg-slate-900/40" onClick={onClose} />
      <div className="relative flex h-full w-full max-w-4xl flex-col bg-white shadow-xl dark:bg-slate-800">
        <div className="flex items-start justify-between gap-4 border-b border-slate-200 px-6 py-5 dark:border-slate-700">
          <div className="min-w-0">
            <div className="text-xs font-semibold uppercase tracking-wide text-slate-400">Use case</div>
            <h2 className="mt-1 text-lg font-semibold text-slate-900 dark:text-slate-100">{d?.name ?? "…"}</h2>
            {d?.description && <p className="mt-0.5 text-sm text-slate-500 dark:text-slate-400">{d.description}</p>}
          </div>
          <button type="button" onClick={onClose} className="btn-secondary shrink-0">
            Close
          </button>
        </div>
        <div className="flex-1 space-y-6 overflow-y-auto px-6 py-5">
          {!d && !error && <div className="muted text-sm">Loading…</div>}
          {error && <div className="muted text-sm">This use case couldn&rsquo;t be loaded.</div>}
          {d && (
            <>
              <div className="grid gap-3 sm:grid-cols-4">
                <Stat label="People" value={d.people} />
                <Stat label="Typed conversations" value={d.typed ?? 0} />
                <Stat label="Scheduled runs" value={d.scheduled_runs ?? 0} />
                {/* The tile keeps its place in the row of four with the words
                    in place of the share, and the reason is printed under the
                    row rather than hidden in a hover: whether a task finished
                    with a result was read from Cowork's answer, so there is no
                    share to show and a 0% would be a measurement. */}
                <Stat label="Completed" value={UNAVAILABLE} hint={UNAVAILABLE_HINT} />
              </div>
              <p className="text-xs text-slate-400 dark:text-slate-500">
                {unavailableNote("Completion rates and empty-run figures")}
              </p>
              {d.credits != null && (
                <>
                  <p className="text-sm text-slate-600 dark:text-slate-300">
                    <span className="font-medium">Estimated cost: </span>
                    {fmtCreditsMoney(d.credits, price)} in total, about {fmtCreditsMoney(d.credits_per_month, price)} a month.
                  </p>
                  <SourceNote tone="preview">
                    Credit figures come from Microsoft&rsquo;s Copilot cost management API, which is a
                    preview release. Microsoft can change it without notice, and what it reports can
                    change with it.
                  </SourceNote>
                </>
              )}
              <div className="flex flex-wrap items-center gap-3 text-sm">
                {d.trend && <TrendTag trend={d.trend} />}
                {/* Which apps, and whether anybody hands the work over. The
                    second half is what the suggested route below depends on:
                    a shared Cowork skill is no answer for work nobody
                    delegates. */}
                {(d.apps ?? []).length > 0 && (
                  <>
                    <span className="text-slate-400">·</span>
                    <span className="text-slate-600 dark:text-slate-300">
                      In {(d.apps ?? []).map(copilotAppName).join(", ")}
                    </span>
                  </>
                )}
                <span className="text-slate-400">·</span>
                <span className="text-slate-600 dark:text-slate-300">
                  {(d.cowork_tasks ?? 0) > 0
                    ? `${(d.cowork_tasks ?? 0).toLocaleString()} of ${(d.tasks ?? 0).toLocaleString()} handed over to Cowork`
                    : "○ Nobody hands this over to Cowork"}
                </span>
                <span className="text-slate-400">·</span>
                <span className="text-slate-600 dark:text-slate-300">{label(TASK_TYPE_LABEL, d.task_type)}</span>
                <span className="text-slate-400">·</span>
                <span className="text-slate-600 dark:text-slate-300">{label(FUNCTION_LABEL, d.business_function)}</span>
                {(d.sources ?? []).length > 0 && (
                  <>
                    <span className="text-slate-400">·</span>
                    <span className="text-slate-600 dark:text-slate-300">
                      Looks in {(d.sources ?? []).map((s) => label(SOURCE_LABEL, s)).join(", ")}
                    </span>
                  </>
                )}
              </div>

              {opp && opp.status === "ok" && opp.route && (
                <div className="rounded-xl border border-brand-200 bg-brand-50 p-4 text-sm dark:border-brand-900/40 dark:bg-brand-900/20">
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="font-semibold text-brand-700 dark:text-brand-300">{opp.headline}</span>
                    <RouteTag route={opp.route} />
                    <span className="text-xs text-slate-500">
                      {DECISION[opp.decision].mark} {DECISION[opp.decision].word}
                    </span>
                  </div>
                  <p className="mt-1 text-slate-700 dark:text-slate-200">{opp.proposal}</p>
                  <Link to="/opportunities" className="mt-2 inline-block text-xs font-medium text-brand-600 hover:underline dark:text-brand-400">
                    See it on Opportunities →
                  </Link>
                </div>
              )}

              {weekly.length > 1 && (
                <Section title="Tasks per week">
                  <ResponsiveContainer width="100%" height={180}>
                    <BarChart data={weekly} margin={{ left: -16, right: 8, top: 4 }}>
                      <CartesianGrid strokeDasharray="3 3" vertical={false} stroke="#e2e8f0" />
                      <XAxis dataKey="label" stroke="#94a3b8" fontSize={11} />
                      <YAxis allowDecimals={false} stroke="#94a3b8" fontSize={11} />
                      <Tooltip content={<ChartTooltip />} cursor={{ fill: "rgba(148,163,184,0.12)" }} />
                      <Bar dataKey="tasks" name="Tasks" fill={CHART_COLORS[0]} radius={[4, 4, 0, 0]} />
                    </BarChart>
                  </ResponsiveContainer>
                </Section>
              )}

              <Section title="Who does it">
                <ul className="divide-y divide-slate-100 rounded-lg border border-slate-200 text-sm dark:divide-slate-700 dark:border-slate-700">
                  {d.people_list.map((p) => (
                    <li key={p.user_id} className="flex flex-wrap items-baseline justify-between gap-2 px-3 py-2">
                      <span>
                        <span className="font-medium text-slate-800 dark:text-slate-100">{p.name}</span>
                        {p.department && <span className="text-slate-500 dark:text-slate-400"> · {p.department}</span>}
                      </span>
                      <span className="text-xs text-slate-500 dark:text-slate-400">
                        {p.typed} typed{p.scheduled_runs ? ` · ${p.scheduled_runs} scheduled runs` : ""} · last{" "}
                        {fmtDate(p.last_task_at)}
                      </span>
                    </li>
                  ))}
                </ul>
              </Section>

              <Section title="Recent conversations">
                <div className="overflow-hidden rounded-lg border border-slate-200 dark:border-slate-700">
                  <DataTable
                    rows={d.recent_tasks}
                    columns={cols}
                    getRowKey={(r) => r.conversation_id}
                    initialSort={{ key: "started", dir: "desc" }}
                    rowClassName={() => "cursor-pointer hover:bg-slate-50 dark:hover:bg-slate-700/40"}
                    onRowClick={(r) => setTask(r.conversation_id)}
                  />
                </div>
              </Section>

              <Section title="Labels grouped here">
                <p className="text-sm text-slate-600 dark:text-slate-300">{d.labels.join(" · ") || "—"}</p>
              </Section>

              {isAdmin && (
                <MergeControl current={d.use_case_id} options={all} onMerged={(into) => onChanged(into)} />
              )}
            </>
          )}
        </div>
      </div>
      {task && <TaskDrawer taskId={task} onClose={() => setTask(null)} />}
    </div>,
    document.body,
  );
}

function Stat({ label, value, hint }: { label: string; value: number | string; hint?: string }) {
  return (
    <div className="rounded-lg border border-slate-200 p-3 dark:border-slate-700">
      <div className="text-xs text-slate-400">{label}</div>
      <div className="text-xl font-semibold text-slate-900 dark:text-slate-100">
        {typeof value === "number" ? value.toLocaleString() : value}
      </div>
      {hint && <div className="text-xs text-slate-500 dark:text-slate-400">{hint}</div>}
    </div>
  );
}

export default function UseCasesPage() {
  const filters = useFilters();
  const { user } = useAuth();
  const [report, setReport] = useState<CatalogueReport | null>(null);
  const [loaded, setLoaded] = useState(false);
  const [open, setOpen] = useState<string | null>(null);
  const [reload, setReload] = useState(0);
  const query = metricsQuery(filters);

  useEffect(() => {
    let active = true;
    (async () => {
      try {
        const r = await api<CatalogueReport>(`/metrics/use-cases${query}`);
        if (active) setReport(r);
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
  }, [filterDeps(filters), reload]);

  const rows = report?.use_cases ?? [];
  const shared = rows.filter((r) => r.people >= 2).length;
  const fresh = rows.filter((r) => r.trend === "new" || r.trend === "growing").length;
  const candidates = rows.filter((r) => r.candidate).length;

  return (
    <div className="space-y-8">
      <div>
        <h1 className="text-2xl font-bold">Use cases</h1>
        <p className="mt-1 text-sm text-slate-500 dark:text-slate-400">
          What people use Microsoft Copilot for, in every app, named the same way across people —
          who does it, how much, and whether it&rsquo;s spreading. The Apps column says where each
          one happens, and marks the work nobody hands over to Cowork.
        </p>
      </div>

      <FilterBar />

      {loaded && rows.length === 0 && (
        <div className="card p-10 text-center">
          <h2 className="mb-2 text-lg font-semibold text-slate-800 dark:text-slate-100">No use cases yet</h2>
          <p className="mx-auto max-w-lg text-sm text-slate-500 dark:text-slate-400">
            Use cases come from the Azure OpenAI analysis of each task, grouped into a catalogue after
            every collection. Add your Azure OpenAI details in Settings, then use{" "}
            <strong>Run analysis</strong>.
          </p>
        </div>
      )}

      {report && rows.length > 0 && (
        <>
          <div className="grid gap-5 sm:grid-cols-2 lg:grid-cols-4">
            <KpiCard label="Use cases" info="Kinds of work people bring to Microsoft Copilot, in every app. Azure OpenAI labels each conversation, and similar labels are grouped so the same work done by different people counts once." value={rows.length.toLocaleString()} hint="In the catalogue, within this selection" />
            <KpiCard label="Done by two or more people" info="Use cases that more than one person does separately." value={shared.toLocaleString()} hint="The same work, done separately" />
            <KpiCard label="New or growing" info="Use cases with more people in the last four weeks than the four before, or first seen in the last four weeks." value={fresh.toLocaleString()} hint="People using it in the last four weeks vs the four before" />
            <KpiCard
              label="Opportunities" info="Use cases done separately by at least the number of people set in Settings (three by default). They could be built once for everyone; see Opportunities."
              value={candidates.toLocaleString()}
              hint={`Done by ${report.min_people}+ people — see Opportunities`}
            />
          </div>

          {report.catalogue === "fallback" && (
            <div className="rounded-lg bg-amber-50 px-4 py-3 text-sm text-amber-800 dark:bg-amber-900/20 dark:text-amber-400">
              ◐ Each label is its own use case for now, because Azure OpenAI isn&rsquo;t set up to group them.
            </div>
          )}
          {report.unplaced_labels > 0 && (
            <div className="text-xs text-slate-500 dark:text-slate-400">
              ◐ {report.unplaced_labels} new label{report.unplaced_labels === 1 ? "" : "s"} will be placed in the
              catalogue after the next collection.
            </div>
          )}

          <p className="text-xs text-slate-500 dark:text-slate-400">{unavailableNote("Empty-run shares")}</p>

          <div className="card overflow-hidden">
            <DataTable
              rows={rows}
              columns={COLUMNS}
              getRowKey={(r) => r.use_case_id}
              initialSort={{ key: "people", dir: "desc" }}
              rowClassName={() => "cursor-pointer hover:bg-slate-50 dark:hover:bg-slate-700/40"}
              onRowClick={(r) => setOpen(r.use_case_id)}
              maxBodyHeight="max(320px, calc(100vh - 26rem))"
            />
          </div>
        </>
      )}

      {open && (
        <UseCaseDrawer
          id={open}
          query={query}
          all={rows}
          isAdmin={user?.role === "admin"}
          onClose={() => setOpen(null)}
          onChanged={(next) => {
            setReload((n) => n + 1);
            setOpen(next);
          }}
        />
      )}
    </div>
  );
}
