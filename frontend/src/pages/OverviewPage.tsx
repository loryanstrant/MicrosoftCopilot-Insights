import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import OverviewDecisions from "../components/OverviewDecisions";
import { previousPeriod } from "../lib/overviewDecisions";
import {
  Bar,
  BarChart,
  Cell,
  CartesianGrid,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import { api } from "../api/client";
import { useAuth } from "../auth/AuthContext";
import type { Breakdown, CoworkSummary, DailyPoint, UsageReport } from "../api/types";
import ActivityTimeline from "../components/ActivityTimeline";
import ChartCard from "../components/ChartCard";
import ChartTooltip from "../components/ChartTooltip";
import { Donut, ScoreRadar, Segmented, topSlices } from "../components/Charts";
import EmptyState from "../components/EmptyState";
import FilterBar from "../components/FilterBar";
import KpiCard from "../components/KpiCard";
import SourceNote from "../components/SourceNote";
import { CHART_COLORS } from "../components/chartTheme";
import { copilotAppName } from "../lib/copilotApps";
import { overviewApps } from "../lib/overviewApps";
import { filterDeps, metricsQuery, useFilters } from "../filters/FiltersContext";
import { FUNCTION_LABEL, LEVER_LABEL, label } from "../lib/analysis";
import { UNAVAILABLE, UNAVAILABLE_HINT, unavailableNote } from "../lib/promptsOnly";
import { num1, sharePct } from "../lib/format";
import { KIND_LABEL } from "../lib/kinds";
import type { TaskKind } from "../api/types";

const TOP = 10;

/** The divider between the two halves of the Overview.
 *
 *  The page shows every Copilot app and then Cowork on its own, and without a
 *  heading between them the second row of figures reads as more of the first —
 *  which would be wrong in the one way that matters, since "conversations"
 *  above means every app and "tasks" below means Cowork alone.
 */
function SectionHeading({ title, hint }: { title: string; hint: string }) {
  return (
    <div className="border-b border-slate-200 pb-2 dark:border-slate-700">
      <h2 className="text-lg font-semibold text-slate-800 dark:text-slate-100">{title}</h2>
      <p className="text-sm text-slate-500 dark:text-slate-400">{hint}</p>
    </div>
  );
}

export default function OverviewPage() {
  const filters = useFilters();
  const { user } = useAuth();
  const orgView = user?.can_view_org ?? false;
  const invalid = filters.dateFrom && filters.dateTo && filters.dateFrom > filters.dateTo;
  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <h1 className="text-2xl font-bold">Overview</h1>
        {user?.can_view_exec && <Link className="text-sm font-semibold text-blue-700 hover:underline dark:text-blue-300" to="/briefing">
          Read the executive briefing →
        </Link>}
      </div>
      <FilterBar showPeople={orgView} appScope="mixed" />
      <div role="group" aria-label="Overview app scope" className="flex gap-6 border-b border-slate-200 dark:border-slate-700">
        {[{ label: "All Copilot apps", apps: [] }, { label: "Cowork only", apps: ["Cowork"] }].map(option => (
          <button key={option.label} type="button" onClick={() => filters.set({ apps: option.apps })}
            aria-pressed={JSON.stringify(filters.apps) === JSON.stringify(option.apps)}
            className="border-b-[3px] border-transparent pb-2 text-sm font-semibold aria-pressed:border-blue-500 aria-pressed:text-blue-700 dark:aria-pressed:text-blue-300">
            {option.label}
          </button>
        ))}
      </div>
      {invalid ? <p role="alert">Choose an end date on or after the start date.</p> :
        <OverviewReports key={`${orgView}:${filterDeps(filters)}`} orgView={orgView} />}
    </div>
  );
}

function OverviewReports({ orgView }: { orgView: boolean }) {
  const filters = useFilters();
  // Executives see the same headline figures from endpoints that name nobody;
  // naming people is for the organisation view only.
  const [previous, setPrevious] = useState<UsageReport | null | undefined>();
  const period = previousPeriod(filters.dateFrom, filters.dateTo);
  const [who, setWho] = useState<"departments" | "people">("departments");
  const [measure, setMeasure] = useState<"tasks" | "credits">("tasks");
  const [summary, setSummary] = useState<CoworkSummary | null>(null);
  const [daily, setDaily] = useState<DailyPoint[]>([]);
  const [breakdown, setBreakdown] = useState<Breakdown | null>(null);
  const [usage, setUsage] = useState<UsageReport | null>(null);
  const [loaded, setLoaded] = useState(false);

  useEffect(() => {
    const controller = new AbortController();
    const { signal } = controller;
    (async () => {
      try {
        const q = metricsQuery(filters);
        const base = orgView ? "/metrics" : "/metrics/exec";
        const read = <T,>(path: string) => api<T>(path, { signal }).catch(() => null);
        const [s, d, b, u] = await Promise.all([
          read<CoworkSummary>(`${base}/summary${q}`),
          read<DailyPoint[]>(`${base}/daily${q}`),
          read<Breakdown>(`${base}/breakdown${q}`),
          read<UsageReport>(`${base}/usage${q}`),
        ]);
        if (signal.aborted) return;
        setSummary(s);
        setDaily(d ?? []);
        setBreakdown(b);
        setUsage(u);
        if (u && period) {
          void read<UsageReport>(`${base}/usage${metricsQuery({ ...filters, ...period })}`)
            .then(result => { if (!signal.aborted) setPrevious(result); });
        }
      } finally {
        if (!signal.aborted) setLoaded(true);
      }
    })();
    return () => {
      controller.abort();
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [filterDeps(filters), orgView]);

  const hasData = (summary?.tasks ?? 0) > 0;
  const u = usage?.summary ?? null;
  const hasUsage = (u?.conversations ?? 0) > 0;
  const topApp = usage?.apps[0] ?? null;
  const { apps, note: appNote } = overviewApps(usage?.apps ?? [], usage?.app_names ?? []);
  const showPeople = orgView && who === "people";
  const showCredits = (breakdown?.has_credits ?? false) && measure === "credits";
  const ranked = (showPeople ? breakdown?.people ?? [] : breakdown?.departments ?? [])
    .map((r) => ({
      name: "name" in r ? r.name : r.department,
      value: showCredits ? r.credits : r.tasks,
    }))
    .filter((r) => r.value > 0)
    .sort((a, b) => b.value - a.value)
    .slice(0, TOP);
  const kinds = topSlices(
    (breakdown?.kinds ?? []).map((k) => ({ name: KIND_LABEL[k.key as TaskKind] ?? k.key, value: k.tasks })),
  );
  const functions = topSlices(
    (breakdown?.business_functions ?? []).map((f) => ({ name: label(FUNCTION_LABEL, f.key), value: f.tasks })),
  );
  const levers = (breakdown?.levers ?? []).map((lv) => ({ axis: LEVER_LABEL[lv.lever], value: lv.average }));
  const useCases = (breakdown?.use_cases ?? []).map((u) => ({ name: u.name, tasks: u.tasks }));

  return (
    <div className="space-y-8">
      {!loaded && <p role="status">Loading overview…</p>}
      {loaded && (!summary || !usage || !breakdown || (hasData && !daily.length)) &&
        <p role="alert">Some reports could not be loaded. Refresh to try again.</p>}
      <EmptyState show={!!summary && !!usage && !hasData && !hasUsage && filters.activeCount === 0} />
      {usage && <OverviewDecisions report={usage} previous={previous} breakdown={breakdown} summary={summary} />}

      <SectionHeading
        title={filters.apps.length ? "Selected Copilot apps" : "Every Copilot app"}
        hint="Conversation counts reflect the selected apps and dates."
      />

      <div className="grid gap-5 sm:grid-cols-2 lg:grid-cols-4">
        <KpiCard
          label="Copilot conversations" info="Conversations people had with Copilot in any app during the period, counted from the tenant's own Copilot interaction history."
          value={u?.conversations.toLocaleString() ?? "—"}
          hint={
            u?.prompts
              ? `${u.prompts.toLocaleString()} prompts across ${u.apps_used.toLocaleString()} ${u.apps_used === 1 ? "app" : "apps"}`
              : undefined
          }
        />
        <KpiCard
          label="People using Copilot" info="People who had at least one Copilot conversation in any app during the period. The percentage is out of everyone holding a Copilot licence today."
          value={u?.people.toLocaleString() ?? "—"}
          hint={
            u?.adoption_pct != null
              ? `${sharePct(u.adoption_pct)} of ${u.licensed_users.toLocaleString()} licensed people`
              : undefined
          }
        />
        <KpiCard
          label="Most used Copilot app" info="The Copilot app with the most conversations in the period, and its share of all Copilot use."
          value={topApp ? copilotAppName(topApp.app_name) : "—"}
          hint={
            topApp
              ? `${topApp.conversations.toLocaleString()} conversations · ${sharePct(topApp.share_pct)} of use`
              : undefined
          }
        />
        <KpiCard
          label="Cowork's share" info="Cowork conversations as a share of every Copilot conversation in the period. Cowork is one Copilot app among several; the section below covers it in detail."
          value={u?.cowork_pct != null ? sharePct(u.cowork_pct) : "—"}
          hint={
            u
              ? `${u.cowork_conversations.toLocaleString()} of ${u.conversations.toLocaleString()} conversations`
              : undefined
          }
        />
      </div>

      {apps.length > 0 && (
        <ChartCard
          title="Copilot apps people use"
          info="Conversations per Copilot app in the period. Cowork is one of them. More than eight apps are shown as the seven largest plus Other; every conversation remains counted."
          subtitle="Conversations in this period"
        >
          <ResponsiveContainer width="100%" height={Math.max(200, apps.length * 30)}>
            <BarChart data={apps} layout="vertical" margin={{ left: 8, right: 24, top: 4 }}>
              <CartesianGrid strokeDasharray="3 3" horizontal={false} stroke="#e2e8f0" />
              <XAxis type="number" allowDecimals={false} stroke="#94a3b8" fontSize={11} />
              <YAxis type="category" dataKey="name" tickFormatter={copilotAppName} width={180} stroke="#94a3b8" fontSize={11} />
              <Tooltip<number | string, string>
                content={(props) => <ChartTooltip {...props} label={copilotAppName(String(props.label ?? ""))} payload={props.payload?.map((entry) => ({ ...entry, color: entry.payload?.fill ?? entry.color }))} />}
                cursor={{ fill: "rgba(148,163,184,0.12)" }}
              />
              <Bar dataKey="value" name="Conversations" fill={CHART_COLORS[0]} radius={[0, 4, 4, 0]}>
                {apps.map((a) => <Cell key={a.name} fill={a.fill} />)}
              </Bar>
            </BarChart>
          </ResponsiveContainer>
          {appNote && <p className="mt-2 text-xs text-slate-500 dark:text-slate-400">{appNote}</p>}
        </ChartCard>
      )}

      <SectionHeading
        title="Copilot Cowork"
        hint="The one Copilot app that works on a task on its own, and the only one with briefs to score."
      />

      <div className="grid gap-5 sm:grid-cols-2 lg:grid-cols-3">
        <KpiCard
          label="Cowork tasks" info="Cowork conversations started in the selected period, including scheduled runs. Test activity matched in Settings is left out unless you include it."
          value={summary?.tasks.toLocaleString() ?? "—"}
          hint={
            summary?.active_days
              ? `Across ${summary.active_days.toLocaleString()} active ${summary.active_days === 1 ? "day" : "days"}`
              : undefined
          }
        />
        <KpiCard
          label="People using Cowork" info="People who started at least one Cowork task in the period. The percentage is adoption: people with a Copilot licence today who used Cowork, out of everyone licensed."
          value={summary?.people.toLocaleString() ?? "—"}
          hint={
            summary?.adoption_pct != null
              ? `${sharePct(summary.adoption_pct)} of ${summary.licensed_users.toLocaleString()} licensed people`
              : undefined
          }
        />
        <KpiCard
          label="Tasks per person" info="Cowork tasks divided by the people who used it in the period."
          value={num1(summary?.tasks_per_person)}
          hint="Among people who used Cowork in this period"
        />
        <KpiCard
          label="Scheduled runs"
          info={
            <>
              Tasks Cowork ran on a schedule rather than ones someone typed. A schedule is recognised
              from its second run at a regular time. {unavailableNote("Runs that found nothing")}
            </>
          }
          value={summary?.scheduled_tasks.toLocaleString() ?? "—"}
          hint={
            summary?.scheduled_tasks
              ? `${sharePct(summary.scheduled_pct)} of tasks · runs that found nothing: ${UNAVAILABLE}`
              : "Recurring tasks Cowork ran on a schedule"
          }
        />
        <KpiCard
          label="Tasks with a follow-up" info="Share of tasks where the person sent a second message, to steer or correct Cowork."
          value={sharePct(summary?.follow_up_pct)}
          hint="People came back to steer the task"
        />
        <KpiCard
          label="Median working time"
          value={UNAVAILABLE}
          hint={UNAVAILABLE_HINT}
          info={unavailableNote("Working time, waiting time and elapsed time")}
        />
      </div>

      <div className="grid gap-6 lg:grid-cols-3">
        <ChartCard
          title="Tasks per day" info="Cowork tasks started each day. The line smooths the daily count over the previous seven days."
          subtitle="With a seven-day trailing average"
          className="lg:col-span-2"
        >
          <ActivityTimeline
            points={daily}
            series={[{ key: "tasks", label: "Tasks", color: CHART_COLORS[0] }]}
            height={260}
          />
        </ChartCard>

        <ChartCard
          title="Types of task"
          info="Tasks people typed, runs of recognised schedules, briefs repeated without a regular cadence, and tasks that set up a schedule."
          subtitle="How tasks were started"
        >
          <Donut slices={kinds} centre={summary ? summary.tasks.toLocaleString() : undefined} centreLabel="tasks" />
        </ChartCard>
      </div>

      <div className="grid gap-6 lg:grid-cols-3">
        <ChartCard
          title={showPeople ? "Busiest people" : "Busiest departments"}
          info={
            orgView
              ? "The ten departments or people with the most Cowork tasks, or the most estimated credits once Microsoft has reported them. Switch with the buttons."
              : `The departments with the most Cowork tasks, or the most estimated credits. Departments with fewer than ${breakdown?.min_group ?? 5} people using Cowork are grouped together.`
          }
          subtitle={`Top ${TOP} by ${showCredits ? "estimated credits" : "tasks"}`}
          className="lg:col-span-2"
          action={
            <div className="flex flex-wrap justify-end gap-2">
              {orgView && (
                <Segmented
                  label="Show"
                  value={who}
                  onChange={setWho}
                  options={[
                    { value: "departments", label: "Departments" },
                    { value: "people", label: "People" },
                  ]}
                />
              )}
              {breakdown?.has_credits && (
                <Segmented
                  label="Measure"
                  value={measure}
                  onChange={setMeasure}
                  options={[
                    { value: "tasks", label: "Tasks" },
                    { value: "credits", label: "Credits" },
                  ]}
                />
              )}
            </div>
          }
        >
          {ranked.length === 0 ? (
            <p className="text-sm text-slate-500 dark:text-slate-400">No tasks in this period.</p>
          ) : (
            <ResponsiveContainer width="100%" height={Math.max(240, ranked.length * 30)}>
              <BarChart data={ranked} layout="vertical" margin={{ left: 8, right: 24, top: 4 }}>
                <CartesianGrid strokeDasharray="3 3" horizontal={false} stroke="#e2e8f0" />
                <XAxis type="number" allowDecimals={showCredits} stroke="#94a3b8" fontSize={11} />
                <YAxis type="category" dataKey="name" width={160} stroke="#94a3b8" fontSize={11} />
                <Tooltip content={<ChartTooltip />} cursor={{ fill: "rgba(148,163,184,0.12)" }} />
                <Bar
                  dataKey="value"
                  name={showCredits ? "Estimated credits" : "Tasks"}
                  fill={showCredits ? CHART_COLORS[2] : CHART_COLORS[0]}
                  radius={[0, 4, 4, 0]}
                />
              </BarChart>
            </ResponsiveContainer>
          )}
        </ChartCard>

        <ChartCard title="How tasks turned out" subtitle={UNAVAILABLE}>
          <p className="text-sm text-slate-500 dark:text-slate-400">
            {unavailableNote("Task outcomes and completion rates")}
          </p>
        </ChartCard>
      </div>

      {breakdown?.has_credits && (
        <SourceNote tone="preview" className="max-w-3xl">
          Credit figures come from Microsoft&rsquo;s Copilot cost management API, which is a preview
          release. Microsoft can change it without notice, and what it reports can change with it.
        </SourceNote>
      )}

      <div className="grid gap-6 lg:grid-cols-3">
        <ChartCard
          title="The seven levers"
          info="Average score out of 3 for each part of a good brief, across briefs that needed it. The further out, the stronger. The lowest lever is where coaching helps most."
          subtitle={breakdown?.scored ? `${breakdown.scored.toLocaleString()} scored briefs` : "Scored briefs"}
        >
          <ScoreRadar points={levers} />
        </ChartCard>

        <ChartCard
          title="Business functions"
          info="Which part of the business each analysed task served, as classified by Azure OpenAI."
          subtitle="Analysed tasks"
        >
          <Donut slices={functions} />
        </ChartCard>

        <ChartCard
          title="Top use cases"
          info={
            orgView
              ? "The kinds of work with the most tasks, from Azure OpenAI's labels."
              : `The kinds of work with the most tasks, from Azure OpenAI's labels. Only use cases at least ${breakdown?.use_case_min_people ?? 5} people do are shown.`
          }
          subtitle="By tasks"
        >
          {useCases.length === 0 ? (
            <p className="text-sm text-slate-500 dark:text-slate-400">No use cases in this period yet.</p>
          ) : (
            <ResponsiveContainer width="100%" height={260}>
              <BarChart data={useCases} layout="vertical" margin={{ left: 8, right: 16, top: 4 }}>
                <XAxis type="number" allowDecimals={false} hide />
                <YAxis type="category" dataKey="name" width={150} stroke="#94a3b8" fontSize={11} tickFormatter={(v: string) => (v.length > 24 ? `${v.slice(0, 23)}…` : v)} />
                <Tooltip content={<ChartTooltip />} cursor={{ fill: "rgba(148,163,184,0.12)" }} />
                <Bar dataKey="tasks" name="Tasks" fill={CHART_COLORS[3]} radius={[0, 4, 4, 0]} />
              </BarChart>
            </ResponsiveContainer>
          )}
        </ChartCard>
      </div>
    </div>
  );
}
