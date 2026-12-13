import { useMemo } from "react";
import InfoTip from "../components/InfoTip";
import {
  Bar,
  BarChart,
  CartesianGrid,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import { useSpecialistReport } from "./useSpecialistReport";
import { ReportLink } from "../filters/ReportNavigation";
import type { ToolsReport } from "../api/types";
import ChartCard from "../components/ChartCard";
import ChartTooltip from "../components/ChartTooltip";
import ChartLegend from "../components/ChartLegend";
import { Donut, topSlices } from "../components/Charts";
import DataTable, { type Column } from "../components/DataTable";
import EmptyState from "../components/EmptyState";
import FilterBar from "../components/FilterBar";
import KpiCard from "../components/KpiCard";
import { seriesFill } from "../components/chartTheme";
import { metricsQuery, useFilters } from "../filters/FiltersContext";
import { sharePct } from "../lib/format";

type ToolRow = ToolsReport["tools"][number];
type ApprovalRow = ToolsReport["approvals"][number];

const toolColumns: Column<ToolRow>[] = [
  { key: "group", header: "Group", accessor: (r) => r.group },
  {
    key: "label",
    header: "Tool",
    accessor: (r) => r.label,
    render: (r) => (
      <span title={r.plugin_id ? `Plugin ${r.plugin_id}` : r.key}>
        {r.label}
        {r.plugin_id && (
          <span className="ml-2 text-xs text-slate-400">plugin {r.plugin_id.slice(0, 8)}</span>
        )}
      </span>
    ),
  },
  { key: "tasks", header: "Tasks", type: "number", align: "right", accessor: (r) => r.tasks, filterable: false },
  { key: "people", header: "People", type: "number", align: "right", accessor: (r) => r.people, filterable: false },
  { key: "uses", header: "Uses", type: "number", align: "right", accessor: (r) => r.uses, filterable: false },
];

/**
 * How each approval was settled. Read across a row: lots of "asked" and
 * "allowed once" against few "always" is people clicking through the same
 * prompt again and again.
 */
const approvalColumns: Column<ApprovalRow>[] = [
  { key: "label", header: "Action", fill: true, accessor: (r) => r.label, render: (r) => <span className="block truncate" title={r.label}>{r.label}</span> },
  { key: "tasks", header: "Tasks", type: "number", align: "right", accessor: (r) => r.tasks, filterable: false },
  { key: "requested", header: "Asked", type: "number", align: "right", accessor: (r) => r.requested, filterable: false },
  { key: "once", header: "Allowed once", type: "number", align: "right", accessor: (r) => r.granted_once, filterable: false },
  { key: "always", header: "Allowed always", type: "number", align: "right", accessor: (r) => r.granted_always, filterable: false },
  { key: "reused", header: "Covered by earlier grant", type: "number", align: "right", accessor: (r) => r.reused_grant, filterable: false },
  {
    key: "declined",
    header: "Declined or superseded",
    type: "number",
    align: "right",
    accessor: (r) => r.denied + r.preempted,
    filterable: false,
  },
];

export default function ToolsPage() {
  const filters = useFilters();
  const { data: report, status } = useSpecialistReport<ToolsReport>(
    `/metrics/tools${metricsQuery(filters)}`, "tools and models",
  );

  const groups = report?.groups ?? [];
  const models = useMemo(
    () => (report?.models ?? []).map((m) => ({ name: m.label, value: m.tasks })),
    [report],
  );
  const files = report?.files ?? [];
  const cov = report?.coverage;
  const hasData = (cov?.tasks ?? 0) > 0;

  return (
    <div className="space-y-8">
      <div>
        <h1 className="text-2xl font-bold">Tools &amp; models</h1>
        <p className="mt-1 text-sm text-slate-500 dark:text-slate-400">
          What Cowork actually did for people — the tools it called, the models
          that ran it, the files it made and the approvals it needed — from the
          Purview audit log.
        </p>
      </div>

      <FilterBar appScope="cowork" />

      {status}
      <EmptyState show={!!report && !hasData && filters.activeCount === 0} />
      {report && !hasData && filters.activeCount > 0 && (
        <p role="status" className="card p-4 text-sm">No Cowork tasks match. Widen the dates or reset the filters.</p>
      )}

      {cov && cov.tasks > 0 && cov.enriched < cov.tasks && (
        <div className="rounded-lg bg-brand-50 px-4 py-3 text-sm text-brand-800 dark:bg-brand-900/20 dark:text-brand-300">
          <span aria-hidden>◐ </span>
          {cov.enriched.toLocaleString()} of {cov.tasks.toLocaleString()} tasks are matched
          to the audit log ({sharePct(cov.pct)}). {cov.enriched
            ? "Figures cover only matched tasks."
            : "Tool, model, file and approval figures are unavailable, not zero."} Purview can lag by up to a day.
        </div>
      )}

      {hasData && <ReportLink to="/conversations" patch={{ apps: ["Cowork"] }}>
        Inspect Cowork conversations, including unmatched tasks
      </ReportLink>}
      {cov && cov.enriched > 0 && <>
      <div className="grid gap-5 sm:grid-cols-2 lg:grid-cols-3">
        <KpiCard
          label="Tool calls" info="Times Cowork used a tool (searching mail, reading files, browsing, and so on), from the Purview audit log."
          value={report?.tool_calls.toLocaleString() ?? "—"}
          hint={
            cov?.enriched
              ? `${((report?.tool_calls ?? 0) / cov.enriched).toFixed(1)} per matched task`
              : undefined
          }
        />
        <KpiCard
          label="Files created" info="Files Cowork created, from the audit log."
          value={report?.files_created.toLocaleString() ?? "—"}
          hint="Documents, decks, sheets and other outputs"
        />
        <KpiCard
          label="Approvals asked for" info="Times Cowork asked the person to allow an action before going ahead."
          value={report?.approvals_requested.toLocaleString() ?? "—"}
          hint={
            report
              ? `${report.approvals_reused.toLocaleString()} more allowed by an earlier "always"`
              : undefined
          }
        />
        <KpiCard
          label="Tasks using skills" info="Tasks where Cowork loaded a skill."
          value={report?.tasks_with_skills.toLocaleString() ?? "—"}
          hint="Cowork loaded a skill (e.g. Word, Excel, PowerPoint)"
        />
        <KpiCard
          label="Tasks using sub-agents" info="Tasks where Cowork handed part of the work to a sub-agent."
          value={report?.tasks_with_subagents.toLocaleString() ?? "—"}
          hint="Cowork split the work across helpers"
        />
        <KpiCard
          label="Matched to the audit log" info="Share of tasks matched to audit records. The audit log can lag by up to a day, so recent tasks may not be matched yet."
          value={sharePct(cov?.pct)}
          hint={cov ? `${cov.enriched.toLocaleString()} of ${cov.tasks.toLocaleString()} tasks` : undefined}
        />
      </div>

      <div className="grid gap-6 lg:grid-cols-3">
        <ChartCard
          title="What Cowork worked with" info="How many tasks used each kind of tool."
          subtitle="Tasks that used each kind of tool"
          className="lg:col-span-2"
        >
          {groups.length === 0 ? (
            <p className="text-sm text-slate-500 dark:text-slate-400">No tool use recorded yet.</p>
          ) : (
            <>
            <ResponsiveContainer width="100%" height={Math.max(220, groups.length * 28)}>
              <BarChart data={groups} layout="vertical" margin={{ left: 8, right: 16, top: 4 }}>
                <CartesianGrid strokeDasharray="3 3" horizontal={false} stroke="#e2e8f0" />
                <XAxis type="number" allowDecimals={false} stroke="#94a3b8" fontSize={11} />
                <YAxis type="category" dataKey="group" width={150} stroke="#94a3b8" fontSize={11} />
                <Tooltip content={<ChartTooltip />} cursor={{ fill: "rgba(148,163,184,0.12)" }} />
                <Bar dataKey="tasks" name="Tasks" fill={seriesFill(0, 2)} radius={[0, 4, 4, 0]} />
                <Bar dataKey="people" name="People" fill={seriesFill(5, 2)} radius={[0, 4, 4, 0]} />
              </BarChart>
            </ResponsiveContainer>
            <ChartLegend items={[{name:"Tasks",fill:seriesFill(0,2)},{name:"People",fill:seriesFill(5,2)}]} />
            </>
          )}
        </ChartCard>

        <ChartCard title="Models" info="Tasks by the AI model that ran them, from the audit log." subtitle="Tasks by the model that ran them">
          {models.length === 0 ? (
            <p className="text-sm text-slate-500 dark:text-slate-400">No models recorded yet.</p>
          ) : (
            <>
              {models.length > 8 && <p className="mb-2 text-xs text-slate-500 dark:text-slate-400">Top 7 models shown; everything else grouped as Other.</p>}
              <Donut slices={topSlices(models, 8)} height={180} />
            </>
          )}
        </ChartCard>
      </div>

      <ChartCard title="Every model" subtitle="All recorded models, including those grouped as Other in the chart">
        <DataTable
          rows={models}
          columns={[
            {key:"name",header:"Model",accessor:(m)=>m.name,fill:true},
            {key:"value",header:"Tasks",accessor:(m)=>m.value,type:"number",align:"right",filterable:false},
          ]}
          getRowKey={(m)=>m.name}
          initialSort={{key:"value",dir:"desc"}}
          filterable
          emptyMessage="No models recorded yet."
        />
      </ChartCard>

      <div className="card overflow-hidden">
        <div className="border-b border-slate-100 px-5 py-4 dark:border-slate-700">
          <h3 className="text-sm font-semibold text-slate-700 dark:text-slate-200">Tools<InfoTip>Each tool Cowork used, with the number of calls and tasks.</InfoTip></h3>
          <p className="text-xs text-slate-400 dark:text-slate-500">
            Internal planning steps are left out. Custom plugins show by id — their names
            aren&rsquo;t available from Microsoft Graph without Agent 365 licensing.
          </p>
        </div>
        <DataTable
          rows={report?.tools ?? []}
          columns={toolColumns}
          getRowKey={(r) => r.key}
          initialSort={{ key: "tasks", dir: "desc" }}
          filterable
          maxBodyHeight="max(240px, calc(100vh - 24rem))"
          emptyMessage="No tool use recorded yet."
        />
      </div>

      <div className="grid gap-6 lg:grid-cols-3">
        <div className="card overflow-hidden lg:col-span-2">
          <div className="border-b border-slate-100 px-5 py-4 dark:border-slate-700">
            <h3 className="text-sm font-semibold text-slate-700 dark:text-slate-200">Approvals<InfoTip>Actions Cowork asked permission for, and how people answered.</InfoTip></h3>
            <p className="text-xs text-slate-400 dark:text-slate-500">
              Actions Cowork had to ask before taking. Many &ldquo;allowed once&rdquo; for the
              same action may warrant a review of how often approval is needed.
            </p>
          </div>
          <DataTable
            rows={report?.approvals ?? []}
            columns={approvalColumns}
            getRowKey={(r) => r.action}
            initialSort={{ key: "requested", dir: "desc" }}
            emptyMessage="No approvals recorded."
          />
        </div>

        <ChartCard title="Files" info="Files by type: ones Cowork created, and ones it read or was given." subtitle="By type: created by Cowork, or read and given to it">
          {files.length === 0 ? (
            <p className="text-sm text-slate-500 dark:text-slate-400">No files recorded yet.</p>
          ) : (
            <>
            <ResponsiveContainer width="100%" height={Math.max(220, files.length * 30)}>
              <BarChart data={files} layout="vertical" margin={{ left: 8, right: 16, top: 4 }}>
                <CartesianGrid strokeDasharray="3 3" horizontal={false} stroke="#e2e8f0" />
                <XAxis type="number" allowDecimals={false} stroke="#94a3b8" fontSize={11} />
                <YAxis type="category" dataKey="file_type" width={90} stroke="#94a3b8" fontSize={11} />
                <Tooltip content={<ChartTooltip />} cursor={{ fill: "rgba(148,163,184,0.12)" }} />
                <Bar dataKey="created" name="Created" stackId="f" fill={seriesFill(0, 2)} />
                <Bar dataKey="read" name="Read or given" stackId="f" fill={seriesFill(3, 2)} radius={[0, 4, 4, 0]} />
              </BarChart>
            </ResponsiveContainer>
            <ChartLegend items={[{name:"Created",fill:seriesFill(0,2)},{name:"Read or given",fill:seriesFill(3,2)}]} />
            </>
          )}
        </ChartCard>
      </div>
      </>}
    </div>
  );
}
