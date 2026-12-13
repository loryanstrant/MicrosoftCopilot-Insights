import { ReportLink as Link } from "../filters/ReportNavigation";
import { CartesianGrid, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import type { Breakdown, CoworkSummary, UsageReport } from "../api/types";
import { useAuth } from "../auth/AuthContext";
import { useFilters } from "../filters/FiltersContext";
import { LEVER_LABEL } from "../lib/analysis";
import { difference, monthlyPoints, periodPoint, previousPeriod } from "../lib/overviewDecisions";
import { num1 } from "../lib/format";
import ChartCard from "./ChartCard";
import ChartTooltip from "./ChartTooltip";
import { CHART_COLORS } from "./chartTheme";

const link = "font-semibold text-blue-700 hover:underline focus-visible:underline dark:text-blue-300";
const muted = "text-sm text-slate-600 dark:text-slate-300";
const count = (value?: number | null) => value?.toLocaleString() ?? "—";

export default function OverviewDecisions({ report, previous, breakdown, summary }: {
  report: UsageReport;
  previous?: UsageReport | null;
  breakdown: Breakdown | null;
  summary: CoworkSummary | null;
}) {
  const { user } = useAuth();
  const { dateFrom, dateTo, apps, users, departments, managers, countries } = useFilters();
  const period = previousPeriod(dateFrom, dateTo);
  const monthly = monthlyPoints(report);
  const current = period ? periodPoint(report, dateFrom, dateTo) : monthly[monthly.length - 1];
  const prior = period ? periodPoint(previous ?? null, period.dateFrom, period.dateTo) : monthly[monthly.length - 2];
  const trend = period && monthly.length < 2 ? [prior, current] : monthly;
  const scoped = users.length + departments.length + managers.length + countries.length > 0;
  const cowork = !apps.length || apps.includes("Cowork");
  const findings: { title: string; detail: string; path?: string; action: string }[] = [];
  const usagePath = user?.can_view_org ? "/usage" : undefined;
  const adoptionPath = user?.can_view_exec ? "/adoption" : undefined;
  const light = report.engagement.find(row => row.bucket === "1–4");
  const u = report.summary;
  if (current?.complete && prior?.complete && current.people != null && prior.people != null && current.people < prior.people) {
    findings.push({
      title: "Check where recorded use fell",
      detail: `${count(prior.people - current.people)} fewer people recorded activity. Check collection coverage before planning outreach.`,
      path: usagePath, action: "Explore usage",
    });
  }
  if (!findings.length && light?.people) findings.push({
    title: "Help occasional users find a repeatable task",
    detail: `People with just one to four conversations in the selection: ${count(light.people)}. Try a weekly example from their work.`,
    path: usagePath ?? (cowork ? adoptionPath : undefined), action: usagePath ? "Explore usage" : "Cowork adoption",
  });
  const weakest = breakdown?.levers.filter(row => row.average != null)
    .sort((a, b) => Number(a.average) - Number(b.average))[0];
  if (cowork && breakdown?.scored && weakest?.average != null && weakest.average < 3) {
    findings.push({
      title: `Coach on Cowork briefs: ${LEVER_LABEL[weakest.lever].toLowerCase()}`,
      detail: `Lowest average where applicable: ${num1(weakest.average)} out of 3. Scored briefs overall: ${count(breakdown.scored)}.`,
      path: user?.can_view_org ? "/prompt-quality" : undefined, action: "Review prompt quality",
    });
  }
  if (cowork && summary?.tasks) {
    findings.push({
      title: "Check whether time saved covers Cowork costs",
      detail: `${count(summary.tasks)} Cowork tasks. Measure time saved before claiming a return.`,
      path: user?.can_view_exec ? "/cost-summary" : undefined, action: "Review costs",
    });
  }
  if (!findings.length && u.conversations) findings.push({
    title: "Ask active users which tasks are worth sharing",
    detail: `${count(u.people)} active across ${count(u.conversations)} conversations.`,
    path: usagePath, action: "Explore usage",
  });
  const rows = [
    { name: "Active people", key: "people", evidence: "Distinct people with activity", path: usagePath },
    { name: "Conversations", key: "conversations", evidence: "Across the selected apps", path: usagePath },
    ...(period ? [{ name: "Adoption", key: "adoption", evidence: `${count(u.licensed_active)} of ${count(u.licensed_users)} currently licensed`, path: usagePath }] as const : []),
  ] as const;
  const comparingPeriods = period && monthly.length < 2;
  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <p className="font-medium" role="status">
          {u.conversations ? `People active in this selection: ${count(u.people)} · Conversations: ${count(u.conversations)}. ${findings[0]?.title ?? ""}` :
            "No conversations recorded for this selection."}
        </p>
        {current && prior && <p className={muted}>{current.label} compared with {prior.label}</p>}
      </div>
      <div className="grid gap-5 xl:grid-cols-[1.8fr_1fr]">
        <ChartCard size="section" title="Where to focus" subtitle="Next steps for this selection">
          <ol className="divide-y divide-slate-200 border-t border-slate-200 dark:divide-slate-700 dark:border-slate-700">
            {findings.slice(0, 3).map((finding, i) => (
              <li key={finding.title} className="flex items-start gap-3 py-4">
                <span aria-hidden className="rounded-lg bg-blue-50 px-3 py-1 font-bold text-blue-700 dark:bg-blue-950 dark:text-blue-200">{i + 1}</span>
                <div className="flex-1">
                  <div className="flex flex-wrap justify-between gap-2">
                    <h3 className="font-semibold">{finding.title}</h3>
                    {finding.path && <Link className={`${link} text-sm`} to={finding.path}>{finding.action} →</Link>}
                  </div>
                  <p className={`mt-1 ${muted}`}>{finding.detail}</p>
                </div>
              </li>
            ))}
          </ol>
          {!findings.length && <p className={muted}>Check collection coverage or widen the selection before deciding.</p>}
          {cowork && adoptionPath && <Link className={`${link} text-sm`} to={adoptionPath}>Explore adoption and engagement →</Link>}
          {scoped && <p className={muted}>Executive reports show organisation totals, not the selected people or teams.</p>}
        </ChartCard>
        <ChartCard className="min-w-0" size="section" title="Reach and activity"
          subtitle={comparingPeriods ? "Previous and selected periods" : "Monthly totals within the selection"}>
          {trend.some(row => row.people != null) ? <>
            {(["people", "conversations"] as const).map((metric, index) => {
              const label = index === 0 ? "Active people" : "Conversations";
              return <div key={metric}>
              <p className="text-sm font-medium">{label}</p>
              <ResponsiveContainer width="100%" height={110}>
                <LineChart data={trend} syncId="overview-activity" margin={{ top: 8, right: 14 }}>
                  <CartesianGrid vertical={false} stroke="currentColor" opacity={0.12} />
                  <XAxis dataKey="label" stroke="currentColor" fontSize={11}
                    tickFormatter={label => comparingPeriods ? label === current.label ? "Current" : "Previous" : label} />
                  <YAxis allowDecimals={false} stroke="currentColor" fontSize={11} width={54} />
                  <Tooltip content={<ChartTooltip />} />
                  <Line dataKey={metric} name={label} stroke={CHART_COLORS[index]} strokeWidth={3} isAnimationActive={false} />
                </LineChart>
              </ResponsiveContainer>
            </div>;
            })}
            <details className={muted}>
              <summary className="cursor-pointer">View trend figures</summary>
              {trend.map(row => <p key={row.label}>{row.label}: {count(row.people)} active · {count(row.conversations)} conversations{!row.complete && " · partial or unverified"}</p>)}
            </details>
          </> : <p className={muted}>No trend available.</p>}
          {trend.some(row => !row.complete) && <p className={`mt-2 ${muted}`}>Partial periods or unverified coverage may understate activity. Gaps are unknown.</p>}
        </ChartCard>
      </div>
      <ChartCard size="section" title="What changed" flush
        subtitle={period ? "Equal periods. Adoption changes are in percentage points (pp)." : "Latest two calendar months in the selection. Set both dates to compare equal periods."}>
        {period && previous === undefined ? <p className="px-5" role="status">Loading comparison…</p> :
          !current || !prior || (period && previous === null) ? <p className="px-5">No previous period available.</p> :
          <div className="overflow-x-auto">
            <table className="w-full text-right text-sm tabular-nums">
              <caption className="sr-only">{current.label} compared with {prior.label}</caption>
              <thead className="bg-slate-50 dark:bg-slate-800">
                <tr>{["Measure", "Current", "Previous", "Change", "Evidence"].map(name =>
                  <th key={name} scope="col" className="px-5 py-3 first:text-left last:text-left">{name}</th>)}</tr>
              </thead>
              <tbody>{rows.map(({ name, key, evidence, path }) => {
                const value = (v: number | null) => v == null ? "—" : count(v) + (key === "adoption" ? "%" : "");
                return <tr key={key} className="border-b border-slate-200 dark:border-slate-700">
                  <th scope="row" className="px-5 py-3 text-left">{path ? <Link className={link} to={path}>{name}</Link> : name}</th>
                  <td className="px-5">{value(current[key])}</td><td className="px-5">{value(prior[key])}</td>
                  <td className="px-5">{difference(current[key], prior[key], key === "adoption")}</td>
                  <td className="px-5 text-left">{evidence}</td>
                </tr>;
              })}</tbody>
            </table>
            {(!current.complete || !prior.complete) && <p className={`mt-3 px-5 ${muted}`}>Recorded counts only. The periods may differ in coverage or days included.</p>}
          </div>}
      </ChartCard>
    </div>
  );
}
