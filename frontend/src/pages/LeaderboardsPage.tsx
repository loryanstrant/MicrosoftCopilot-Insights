import { useSpecialistReport } from "./useSpecialistReport";
import type { Leaderboards } from "../api/types";
import { Segmented } from "../components/Charts";
import DataTable from "../components/DataTable";
import EmptyState from "../components/EmptyState";
import FilterBar from "../components/FilterBar";
import KpiCard from "../components/KpiCard";
import RankedBars from "../components/RankedBars";
import TableCard from "../components/TableCard";
import { GROUP_BAR_LIMIT, PEOPLE_BAR_LIMIT, rankedBarData } from "../components/rankedBarData";
import { metricsQuery, useFilters, useReportState } from "../filters/FiltersContext";
import { ReportLink } from "../filters/ReportNavigation";
import { ROLLUP_SUBTITLE, personColumns, rollupColumns } from "../lib/usageColumns";

/** How many rows a board shows. 20 is the server's own default. */
const ROW_CHOICES = [20, 50, 100, 200];

const EMPTY = "No Copilot activity in this selection.";
const MEASURES = [
  { value: "conversations", label: "Conversations" },
  { value: "prompts", label: "Prompts" },
] as const;
type Measure = (typeof MEASURES)[number]["value"];
type BoardReport = Leaderboards & {
  by_prompts?: Pick<Leaderboards, "departments" | "offices" | "managers" | "people">;
};

const departmentColumns = rollupColumns("department", "Department");
departmentColumns[0].render = r => r.department === "Unknown" ? r.department :
  <ReportLink to="/usage" patch={{ departments: [r.department], offices: [], chatTypes: [] }}>{r.department}</ReportLink>;
const peopleColumns = personColumns.map(column => column.key !== "name" ? column : {
  ...column, render: (r: Leaderboards["people"][number]) =>
    <ReportLink to="/conversations" patch={{ users: [r.user_id] }}>{r.name}</ReportLink>,
});
const officeColumns = rollupColumns("office", "Office");
officeColumns[0].render = r => r.office === "No office recorded" ? r.office :
  <ReportLink to="/usage" patch={{ offices: [r.office], chatTypes: [] }}>{r.office}</ReportLink>;
const managerColumns = rollupColumns("manager", "Manager");

/** "The 20 busiest of 64 departments", or nothing when a board is whole. */
/** How much of a board is on screen. Says nothing about the ordering: every
 *  caller follows this with a sentence that already opens "Busiest first.",
 *  and saying it twice in one subtitle reads as a glitch. */
function showing(shown: number, total: number, noun: string): string {
  if (total <= shown) {
    return `All ${total.toLocaleString()} ${noun}.`;
  }
  return `The ${shown.toLocaleString()} busiest of ${total.toLocaleString()} ${noun}. The export has the same rows.`;
}

export default function LeaderboardsPage() {
  const filters = useFilters();
  const [limit, setLimit] = useReportState("limit", ROW_CHOICES[0]);
  const [measure, setMeasure] = useReportState<Measure>("measure", "conversations");

  const base = metricsQuery(filters);
  const query = `${base ? `${base}&` : "?"}limit=${limit}`;
  const { data: boards, status } = useSpecialistReport<BoardReport>(
    `/metrics/leaderboards${query}&chart_rankings=true`, "leaderboards",
  );
  const chartStatus = boards === undefined ? "loading" : boards ? "ready" : "error";
  const groupRows = measure === "prompts" ? boards?.by_prompts : boards;
  const groupStatus = chartStatus === "ready" && !groupRows ? "error" : chartStatus;
  const promptStatus = chartStatus === "ready" && !boards?.by_prompts ? "error" : chartStatus;
  const groupMeasure = measure === "prompts" ? "Prompts" : "Conversations";
  const groupScope = `Up to ${GROUP_BAR_LIMIT} groups with activity`;
  const peopleScope = `Up to ${PEOPLE_BAR_LIMIT} people with activity`;

  const t = boards?.totals;
  const hasData = (boards?.people.length ?? 0) > 0 || (t?.departments ?? 0) > 0;
  const top = (rows: { conversations: number }[] | undefined, name: (r: never) => string) =>
    rows && rows.length > 0 && rows[0].conversations > 0
      ? `Busiest: ${name(rows[0] as never)}`
      : undefined;

  return (
    <div className="space-y-8">
      <div>
        <h1 className="text-2xl font-bold">Leaderboards</h1>
        <p className="mt-1 text-sm text-slate-500 dark:text-slate-400">
          Compare recorded activity in this selection, not productivity or value.
          Select a department or office for Usage, or a person for their conversations.
        </p>
      </div>

      {/* The warning the page needs most. A board sorted on volume alone is a
          board sorted on how many people are in each group, and somebody acting
          on it would congratulate the biggest department for being big. */}
      <div className="rounded-lg border border-slate-200 bg-slate-50 px-4 py-3 text-sm text-slate-600 dark:border-slate-700 dark:bg-slate-800/60 dark:text-slate-300">
        <span className="font-semibold">Read the adoption column, not just the ranking.</span>{" "}
        Larger groups can rank higher on volume alone. Compare adoption and conversations per person. A
        team&rsquo;s row is the use of the people who report to that manager, not the
        manager&rsquo;s own.
      </div>

      <FilterBar />

      <div className="card flex flex-wrap items-center gap-3 p-4">
        <label className="text-sm font-medium text-slate-600 dark:text-slate-300">
          Rows in each board
          <select
            value={limit}
            onChange={(e) => setLimit(Number(e.target.value))}
            className="ml-2 rounded-lg border border-slate-200 bg-white px-2 py-1.5 text-sm text-slate-700 outline-none focus:border-brand-400 dark:border-slate-600 dark:bg-slate-800 dark:text-slate-200"
          >
            {ROW_CHOICES.map((n) => (
              <option key={n} value={n}>
                {n}
              </option>
            ))}
          </select>
        </label>
        <p className="text-xs text-slate-400 dark:text-slate-500">
          Each board says how many groups it is not showing. The slicers above apply
          everywhere.
        </p>
      </div>

      {status ?? <>
      <EmptyState
        show={Boolean(boards) && !hasData && filters.activeCount === 0}
        what="Copilot activity"
      />

      <div className="grid gap-5 sm:grid-cols-2 lg:grid-cols-4">
        <KpiCard
          label="Departments"
          info="Departments with Copilot activity or Copilot licences in the selection. A department holding licences that used nothing is counted, because it is still a department worth asking about."
          value={t?.departments.toLocaleString() ?? "—"}
          hint={top(boards?.departments, (r: Leaderboards["departments"][number]) => r.department)}
        />
        <KpiCard
          label="Offices"
          info="Offices with Copilot activity or Copilot licences, from the office location on each person's directory record."
          value={t?.offices.toLocaleString() ?? "—"}
          hint={top(boards?.offices, (r: Leaderboards["offices"][number]) => r.office)}
        />
        <KpiCard
          label="Teams"
          info="Managers whose direct reports have Copilot activity or Copilot licences. Grouped by the manager's directory record, so two managers who share a name stay two teams."
          value={t?.managers.toLocaleString() ?? "—"}
          hint={top(boards?.managers, (r: Leaderboards["managers"][number]) => r.manager)}
        />
        <KpiCard
          label="People"
          info="Everyone with at least one Copilot conversation in the selection, in any Copilot app."
          value={t?.people.toLocaleString() ?? "—"}
          hint={
            boards && boards.people.length > 0
              ? `Busiest: ${boards.people[0].name}`
              : undefined
          }
        />
      </div>

      <section aria-labelledby="group-ranking-title" className="space-y-4">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div>
            <h2 id="group-ranking-title" className="text-lg font-semibold">Top groups by volume</h2>
            <p className="text-sm muted">See the tables for adoption and conversations per person.</p>
          </div>
          <Segmented value={measure} onChange={setMeasure} options={[...MEASURES]} label="Group chart measure" />
        </div>
        <div className="grid gap-5 lg:grid-cols-3">
          <RankedBars title="Top departments" measure={groupMeasure} scope={groupScope}
            rows={rankedBarData(groupRows?.departments ?? [], (r) => r.department, (r) => r[measure], GROUP_BAR_LIMIT)}
            status={groupStatus} empty={`No ${groupMeasure.toLowerCase()} in this selection.`} />
          <RankedBars title="Top offices" measure={groupMeasure} scope={groupScope}
            rows={rankedBarData(groupRows?.offices ?? [], (r) => r.office, (r) => r[measure], GROUP_BAR_LIMIT)}
            status={groupStatus} empty={`No ${groupMeasure.toLowerCase()} in this selection.`} />
          <RankedBars title="Top teams" measure={groupMeasure} scope={groupScope}
            rows={rankedBarData(groupRows?.managers ?? [], (r) => r.manager, (r) => r[measure], GROUP_BAR_LIMIT, (r) => r.manager_id)}
            status={groupStatus} empty={`No ${groupMeasure.toLowerCase()} in this selection.`} />
        </div>
      </section>

      <div className="grid gap-5 lg:grid-cols-2">
        <RankedBars title="Most active by prompts" measure="Prompts" scope={peopleScope}
          rows={rankedBarData(boards?.by_prompts?.people ?? [], (r) => r.name, (r) => r.prompts, PEOPLE_BAR_LIMIT, (r) => r.user_id)}
          status={promptStatus} empty="No prompts in this selection." />
        <RankedBars title="Most active by conversations" measure="Conversations" scope={peopleScope}
          rows={rankedBarData(boards?.people ?? [], (r) => r.name, (r) => r.conversations, PEOPLE_BAR_LIMIT, (r) => r.user_id)}
          status={chartStatus} empty={EMPTY} />
      </div>

      <TableCard
        title="By department"
        info="Copilot use by the department on each person's directory record, busiest first. Somebody whose department is blank counts under Unknown."
        subtitle={`${showing(boards?.departments.length ?? 0, t?.departments ?? 0, "departments")} ${ROLLUP_SUBTITLE}`}
        exportPath={`/metrics/leaderboards/departments.csv${query}`}
        exportFilename="copilot-leaderboard-departments.csv"
      >
        <DataTable
          rows={boards?.departments ?? []}
          columns={departmentColumns}
          getRowKey={(r) => r.department}
          initialSort={{ key: "conversations", dir: "desc" }}
          filterable
          maxBodyHeight="max(240px, calc(100vh - 28rem))"
          emptyMessage={EMPTY}
        />
      </TableCard>

      <TableCard
        title="By office"
        info="The same figures grouped by the office location on each person's directory record — where the person sits, not where they were when they used Copilot."
        subtitle={`${showing(boards?.offices.length ?? 0, t?.offices ?? 0, "offices")} ${ROLLUP_SUBTITLE}`}
        exportPath={`/metrics/leaderboards/offices.csv${query}`}
        exportFilename="copilot-leaderboard-offices.csv"
      >
        <DataTable
          rows={boards?.offices ?? []}
          columns={officeColumns}
          getRowKey={(r) => r.office}
          initialSort={{ key: "conversations", dir: "desc" }}
          filterable
          maxBodyHeight="max(240px, calc(100vh - 28rem))"
          emptyMessage={EMPTY}
        />
      </TableCard>

      <TableCard
        title="By team"
        info="Each manager's direct reports, grouped on the manager's own directory record rather than their name. People whose manager has left the directory are one row called 'No manager recorded' rather than a scatter of unlabelled rows."
        subtitle={`${showing(boards?.managers.length ?? 0, t?.managers ?? 0, "teams")} A row is the team's use, not the manager's own. ${ROLLUP_SUBTITLE}`}
        exportPath={`/metrics/leaderboards/managers.csv${query}`}
        exportFilename="copilot-leaderboard-teams.csv"
      >
        <DataTable
          rows={boards?.managers ?? []}
          columns={managerColumns}
          getRowKey={(r) => r.manager_id}
          initialSort={{ key: "conversations", dir: "desc" }}
          filterable
          maxBodyHeight="max(240px, calc(100vh - 28rem))"
          emptyMessage={EMPTY}
        />
      </TableCard>

      {/* No export here on purpose: these are the rows the Usage page already
          exports in full at /metrics/usage/people.csv, and a second copy cut to
          twenty would be a worse export of the same thing. */}
      <TableCard
        title="By person"
        info="Everyone with Copilot activity in the selection, busiest first, with how many different Copilot apps each of them used. The same rows the Usage page shows."
        subtitle={`${showing(boards?.people.length ?? 0, t?.people ?? 0, "people")} Busiest first. The Usage page exports every person, without a row limit.`}
      >
        <DataTable
          rows={boards?.people ?? []}
          columns={peopleColumns}
          getRowKey={(r) => r.user_id}
          initialSort={{ key: "conversations", dir: "desc" }}
          filterable
          maxBodyHeight="max(240px, calc(100vh - 24rem))"
          emptyMessage={EMPTY}
        />
      </TableCard>

      {/* All three have to be empty before this is the right thing to say. A
          tenant whose directory has offices but no departments still has two
          boards worth ranking, and telling it there is nothing to rank would
          be wrong. The shape carries the status alongside the words, never a
          colour on its own (`docs/ui-standard.md`). */}
      {boards && t && t.departments === 0 && t.offices === 0 && t.managers === 0 && (
        <p className="text-sm text-slate-500 dark:text-slate-400">
          <span aria-hidden>○</span> Nothing to rank — nothing in this selection has a
          department, an office or a manager on its directory record. Run a directory
          collection in Settings, or widen the slicers above.
        </p>
      )}
      </>}
    </div>
  );
}
