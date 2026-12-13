import { useEffect, useState } from "react";
import { api } from "../api/client";
import type { CoachingPairs } from "../api/types";
import AdoptionControls, { SegmentedButtons } from "../components/AdoptionControls";
import EmptyState from "../components/EmptyState";
import ExportButton from "../components/ExportButton";
import FilterBar from "../components/FilterBar";
import KpiCard from "../components/KpiCard";
import MultiSelect, { type Option } from "../components/MultiSelect";
import { metricsQuery, useFilters, useReportState } from "../filters/FiltersContext";
import { ReportLink } from "../filters/ReportNavigation";
import { fmtDate, num1, sharePct } from "../lib/format";

type Grouping = CoachingPairs["group_by"];
type Measure = CoachingPairs["metric"];
type Group = CoachingPairs["groups"][number];
const GROUPS = [
  { value: "department", label: "Department", plural: "Departments" },
  { value: "manager", label: "Manager", plural: "Manager teams" },
  { value: "office", label: "Office", plural: "Offices" },
] as const;

interface PairFilterChoices {
  offices: string[];
  chat_types: Option[];
}

export default function CoachingPairsPage() {
  const filters = useFilters();
  const [groupBy, setGroupBy] = useReportState<Grouping>("group", "department");
  const [metric, setMetric] = useReportState<Measure>("metric", "prompts");
  const { offices = [] } = filters;
  const [chatTypes, setChatTypes] = useReportState<string[]>("pairChatTypes", []);
  const [find, setFind] = useReportState("find", "");
  const [search, setSearch] = useState(find.trim());
  const [choices, setChoices] = useState<PairFilterChoices>();
  const [choicesFailed, setChoicesFailed] = useState(false);
  const [retry, setRetry] = useState(0);
  const [result, setResult] = useState<{ key: string; data: CoachingPairs | null }>();

  const params = new URLSearchParams(metricsQuery(filters));
  params.set("group_by", groupBy);
  params.set("metric", metric);
  chatTypes.forEach(value => params.append("chat_type", value));
  if (search) params.set("find_user", search);
  const query = `?${params}`;
  const key = `${retry}:${query}`;
  const pairs = result?.key === key ? result.data : undefined;
  const summary = pairs?.summary;
  const grouping = GROUPS.find((g) => g.value === groupBy)!;
  const groups = pairs?.groups.filter((g) => g.pairs.length > 0) ?? [];
  const localFilters = offices.length > 0 || chatTypes.length > 0 || find.length > 0;

  useEffect(() => {
    const timer = window.setTimeout(() => setSearch(find.trim()), 250);
    return () => window.clearTimeout(timer);
  }, [find]);

  useEffect(() => {
    const request = new AbortController();
    api<PairFilterChoices>("/metrics/usage/app-trends/options", { signal: request.signal })
      .then((data) => {
        if (!request.signal.aborted) {
          setChoices(data);
          setChoicesFailed(false);
        }
      })
      .catch(() => { if (!request.signal.aborted) setChoicesFailed(true); });
    return () => request.abort();
  }, [retry]);

  useEffect(() => {
    const request = new AbortController();
    api<CoachingPairs>(`/metrics/coaching-pairs${query}`, { signal: request.signal })
      .then((data) => { if (!request.signal.aborted) setResult({ key, data }); })
      .catch(() => { if (!request.signal.aborted) setResult({ key, data: null }); });
    return () => request.abort();
  }, [query, key]);

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <h1 className="text-2xl font-bold">Coaching pairs</h1>
          <p className="muted mt-1 text-sm">
            Find a colleague who could help someone on the same team get more from Copilot.
          </p>
        </div>
        <fieldset disabled={!pairs || find.trim() !== search} className="min-w-0">
          <ExportButton path={`/metrics/coaching-pairs.csv${query}`} filename={`copilot-coaching-pairs-${groupBy}.csv`} />
        </fieldset>
      </div>

      <FilterBar
        afterDates={<AdoptionControls measure={metric} onMeasure={setMetric} />}
        extraActiveCount={chatTypes.length + Number(Boolean(find.trim()))}
        onResetExtra={() => { setChatTypes([]); setFind(""); setSearch(""); }}
        extraFilters={(
          <>
            <label className="block text-xs font-medium text-slate-500 dark:text-slate-400">
              Find user
              <input type="search" value={find} maxLength={120} placeholder="Find either person"
                onChange={(e) => setFind(e.target.value)} className="input mt-1 h-[38px] w-44 block" />
            </label>
            {!!choices?.offices.length && <MultiSelect label="Office" allLabel="All offices"
              options={choices.offices.map((o) => ({ value: o, label: o }))} selected={offices} onChange={offices => filters.set({ offices })} />}
            {!!choices?.chat_types.length && <MultiSelect label="Conversation type" allLabel="All conversation types"
              options={choices.chat_types} selected={chatTypes} onChange={setChatTypes} />}
          </>
        )}
      />
      {choicesFailed && <div className="card flex items-center gap-3 p-3 text-sm" role="status">
        <span>○ Office and conversation type choices did not load.</span>
        <button type="button" className="btn-secondary px-3 py-1 text-xs" onClick={() => setRetry((n) => n + 1)}>Try again</button>
      </div>}

      <div className="card flex flex-wrap items-center gap-4 px-4 py-3">
        <span className="text-xs font-semibold uppercase tracking-wide text-slate-600 dark:text-slate-300">Compare people within</span>
        <SegmentedButtons<Grouping> label="Compare people within" value={groupBy} options={GROUPS} onChange={setGroupBy} />
        <span className="muted text-xs">Ranked by {metric} · change the measure and dates above</span>
      </div>

      <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
        <KpiCard label="Pairing opportunities" value={summary?.pairs.toLocaleString() ?? "—"}
          hint="People matched with a more active colleague" info="Each pair is within the selected grouping. No colleague is asked to coach more than the stated limit." />
        <KpiCard label={`${grouping.plural} with a gap`} value={summary?.groups_with_pairs.toLocaleString() ?? "—"}
          hint={summary ? `of ${summary.licensed_groups.toLocaleString()} with licensed users` : undefined}
          info="Groups with at least one suggested pair, out of all named groups with licence holders in this selection." />
        <KpiCard label="Leaders to learn from" value={summary?.leaders.toLocaleString() ?? "—"}
          hint="Active people available to coach" info="The busiest people in groups where the report found someone who could use help." />
        <KpiCard label="People who could use help" value={summary?.quiet.toLocaleString() ?? "—"}
          hint="Well below their group’s average" info="Includes people without a match. The threshold is shown under the pairs." />
      </div>

      <p className="rounded-lg border border-slate-200 bg-slate-50 px-4 py-2.5 text-sm text-slate-700 dark:border-slate-700 dark:bg-slate-800/60 dark:text-slate-200">
        <strong>For adoption, not performance management.</strong> Use these suggestions to make introductions. Low use is not a judgement about anyone’s work.
      </p>

      {search && pairs && <p className="muted break-words text-sm">The name search narrows suggested pairs only. Headline and group figures still cover the full selection.</p>}
      {pairs === undefined || find.trim() !== search ? (
        <div className="card muted p-6 text-sm" role="status">◐ Loading coaching pairs…</div>
      ) : pairs === null ? (
        <div className="card flex flex-wrap items-center gap-3 p-5 text-sm" role="alert">
          <span>○ Coaching pairs did not load.</span>
          <button type="button" className="btn-secondary px-3 py-1 text-xs" onClick={() => setRetry((n) => n + 1)}>Try again</button>
        </div>
      ) : !pairs.summary.licensed && filters.activeCount === 0 && !localFilters ? (
        <EmptyState show what="Copilot licences" />
      ) : groups.length === 0 ? (
        <div className="card muted p-6 text-sm" role="status">
          ○ {search ? "No suggested pair matches that name." : "No coaching pairs to suggest in this selection."}
        </div>
      ) : (
        <div className="space-y-5" aria-label="Suggested coaching pairs">
          {groups.map((g) => <TeamCard key={g.group_id} group={g} metric={pairs.metric} label={grouping.label} />)}
        </div>
      )}
      {pairs && <PairNotes report={pairs} />}
    </div>
  );
}

function TeamCard({ group, metric, label }: { group: Group; metric: Measure; label: string }) {
  return (
    <section className="card overflow-hidden">
      <div className="flex flex-wrap items-center justify-between gap-3 border-b border-slate-200 px-5 py-3 dark:border-slate-700">
        <div>
          <p className="muted text-xs uppercase tracking-wide">{label}</p>
          <h2 className="text-base font-semibold">{group.group}</h2>
        </div>
        <dl className="flex flex-wrap gap-5 text-right">
          <TeamStat value={sharePct(group.adoption_pct)} label="adopted" />
          <TeamStat value={`${group.active.toLocaleString()} / ${group.licensed.toLocaleString()}`} label="active / licensed" />
          <TeamStat value={num1(group.average)} label={`avg ${metric}`} />
        </dl>
      </div>
      <ul className="divide-y divide-slate-100 dark:divide-slate-700">
        {group.pairs.map((p) => (
          <li key={p.user_id} className="grid items-center gap-3 px-5 py-3 lg:grid-cols-[minmax(0,1fr)_9rem_minmax(0,1fr)]">
            <Person leader id={p.coach_user_id} name={p.coach_name} jobTitle={p.coach_job_title} department={p.coach_department}
              count={metric === "prompts" ? p.coach_prompts : p.coach_conversations} metric={metric} lastUsed={p.coach_last_used_at} />
            <div className="flex flex-col items-center gap-1 text-center">
              <span className="rounded-full bg-slate-100 px-3 py-1 text-xs font-semibold text-slate-700 dark:bg-slate-700 dark:text-slate-200">could coach</span>
              <span className="muted text-xs tabular-nums">{p.gap.toLocaleString()} {metric} apart</span>
            </div>
            <Person id={p.user_id} name={p.name} jobTitle={p.job_title} department={p.department}
              count={p[metric]} metric={metric} lastUsed={p.last_used_at} />
          </li>
        ))}
      </ul>
    </section>
  );
}

function TeamStat({ label, value }: { label: string; value: string }) {
  return <div><dt className="muted text-xs">{label}</dt><dd className="text-sm font-semibold tabular-nums">{value}</dd></div>;
}

function Person({ leader = false, id, name, jobTitle, department, count, metric, lastUsed }: {
  id: string;
  leader?: boolean;
  name: string;
  jobTitle: string | null;
  department: string | null;
  count: number;
  metric: Measure;
  lastUsed: string | null;
}) {
  const details = [jobTitle, department].filter(Boolean).join(" · ") || "Role and department not recorded";
  return (
    <div className={`min-w-0 rounded-lg border px-3 py-2.5 ${leader
      ? "border-brand-200 bg-brand-50 dark:border-brand-800 dark:bg-brand-950/40"
      : "border-amber-200 bg-amber-50 dark:border-amber-900 dark:bg-amber-950/30"}`}>
      <div className="flex items-start justify-between gap-2">
        <div className="min-w-0">
          <p className="break-words text-sm font-semibold">{name}</p>
          {count > 0 && <ReportLink to="/people-coaching" person={id}>Coaching · all dates and apps</ReportLink>}
          <p className="muted break-words text-xs">{details}</p>
        </div>
        <span className={`shrink-0 rounded-full px-2 py-0.5 text-[11px] font-semibold ${leader
          ? "bg-brand-100 text-brand-800 dark:bg-brand-900 dark:text-brand-100"
          : "bg-amber-100 text-amber-900 dark:bg-amber-900 dark:text-amber-100"}`}>
          {leader ? "Leader" : "Learner"}
        </span>
      </div>
      <div className="mt-2 flex flex-wrap items-baseline gap-x-2 gap-y-1">
        <span className="text-xl font-bold tabular-nums">{count.toLocaleString()}</span>
        <span className="muted text-xs">{count === 1 ? metric.slice(0, -1) : metric}</span>
        <span className="muted ml-auto text-xs">{lastUsed ? `Last used ${fmtDate(lastUsed)}` : "No use recorded in selection"}</span>
      </div>
    </div>
  );
}

function PairNotes({ report }: { report: CoachingPairs }) {
  const s = report.summary;
  return (
    <details className="card px-4 py-3 text-sm">
      <summary className="cursor-pointer font-semibold">How Coaching pairs works</summary>
      <div className="muted mt-2 space-y-1">
        <p>Quiet means under {report.quiet_share_pct}% of the group’s average {report.metric} per licence holder. Each colleague is matched with at most {report.max_per_coach} people.</p>
        <p>Adoption means the share of licence holders with a recorded conversation in the selection. Last used is the most recent activity in that selection.</p>
        {s.unpaired > 0 && <p>◐ {s.unpaired.toLocaleString()} people had no more active coach available in their group.</p>}
        {s.groups_with_nobody_quiet > 0 && <p>● {s.groups_with_nobody_quiet.toLocaleString()} groups had nobody below the threshold.</p>}
        {s.small_groups > 0 && <p>○ {s.small_groups.toLocaleString()} groups were below the minimum of {report.min_group} licence holders.</p>}
        {s.groups_without_a_coach > 0 && <p>○ {s.groups_without_a_coach.toLocaleString()} groups had no {report.metric} in the selection.</p>}
        {s.ungrouped > 0 && <p>○ {s.ungrouped.toLocaleString()} people could not be grouped because their directory group was not recorded.</p>}
      </div>
    </details>
  );
}
