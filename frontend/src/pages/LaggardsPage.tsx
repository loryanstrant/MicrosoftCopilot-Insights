import { useEffect, useState } from "react";
import { api } from "../api/client";
import type { LaggardsReport, RollupRow } from "../api/types";
import DataTable, { type Column } from "../components/DataTable";
import EmptyState from "../components/EmptyState";
import FilterBar from "../components/FilterBar";
import KpiCard from "../components/KpiCard";
import RankedBars from "../components/RankedBars";
import TableCard from "../components/TableCard";
import { GROUP_BAR_LIMIT, rankedBarData } from "../components/rankedBarData";
import { metricsQuery, useFilters } from "../filters/FiltersContext";
import { fmtDate, sharePct } from "../lib/format";
import { rollupColumns } from "../lib/usageColumns";

const EMPTY = "Nothing in this selection.";

type Person = LaggardsReport["people"][number];
type UnusedRow<Key extends string> = RollupRow<Key> & {
  unused: number;
  unused_pct: number | null;
};

const peopleColumns: Column<Person>[] = [
  { key: "name", header: "Person", fill: true, accessor: (r) => r.name },
  { key: "job_title", header: "Job title", accessor: (r) => r.job_title ?? "" },
  {
    key: "department",
    header: "Department",
    accessor: (r) => r.department ?? "",
    filter: "select",
  },
  { key: "office", header: "Office", accessor: (r) => r.office ?? "", filter: "select" },
  {
    key: "last_used_at",
    header: "Last used, ever",
    type: "date",
    align: "right",
    accessor: (r) => r.last_used_at ?? "",
    // Blank here means never, and never is the row somebody came to this page
    // to find — so it is said in a word rather than left as the table's em
    // dash for a figure that is merely missing.
    render: (r) => (
      <span className="whitespace-nowrap">
        {r.last_used_at ? fmtDate(r.last_used_at) : "Never"}
      </span>
    ),
    filterable: false,
  },
  {
    key: "days_since_last",
    header: "Days since",
    type: "number",
    align: "right",
    // Never used sorts above everybody who has merely lapsed, which is the
    // order the server already put the list in.
    accessor: (r) => r.days_since_last ?? Number.MAX_SAFE_INTEGER,
    render: (r) => (r.days_since_last === null ? "—" : r.days_since_last.toLocaleString()),
    filterable: false,
  },
  {
    key: "conversations_ever",
    header: "Conversations ever",
    type: "number",
    align: "right",
    accessor: (r) => r.conversations_ever,
    filterable: false,
  },
];

/** The shared group rollup with this page's own figure put in front of it.
 *
 *  The same columns as every other rollup table (`lib/usageColumns.tsx`), so
 *  one figure is never headed two different things on two pages, with "used
 *  nothing" and its share inserted straight after the group's name — this page
 *  is ranked on that, so it is the column to read first. */
function unusedColumns<Key extends string>(
  key: Key,
  header: string,
): Column<UnusedRow<Key>>[] {
  const [name, ...rest] = rollupColumns(key, header) as Column<UnusedRow<Key>>[];
  return [
    name,
    {
      key: "unused",
      header: "Used nothing",
      type: "number",
      align: "right",
      accessor: (r) => r.unused,
      filterable: false,
    },
    {
      key: "unused_pct",
      header: "Share of the group",
      type: "number",
      align: "right",
      // -1 keeps a group holding no licence below a group sitting at 0%, the
      // same way the adoption column does.
      accessor: (r) => r.unused_pct ?? -1,
      render: (r) => sharePct(r.unused_pct),
      filterable: false,
    },
    ...rest,
  ];
}

const departmentColumns = unusedColumns("department", "Department");
const officeColumns = unusedColumns("office", "Office");

/** What "used nothing" means on the page right now, in the reader's words.
 *
 *  With no dates chosen the report answers the harsher question — a licence
 *  nobody has ever used — and which of the two questions is on screen is the
 *  difference between a useful list and a list somebody acts on wrongly
 *  (`api/laggards.py`). */
function period(window: LaggardsReport["window"] | undefined): string {
  if (!window) return "";
  if (window.all_time) {
    return "No dates are chosen, so this is everything ever collected: these people have never used Copilot once.";
  }
  const from = window.date_from ? fmtDate(window.date_from) : null;
  const to = window.date_to ? fmtDate(window.date_to) : null;
  const dates = from && to ? `${from} to ${to}` : from ? `${from} onwards` : `up to ${to}`;
  return `These are the dates you chose, ${dates}. Somebody here may have used Copilot outside them — the "Last used, ever" column says so.`;
}

export default function LaggardsPage() {
  const filters = useFilters();
  const base = metricsQuery(filters);
  const [result, setResult] = useState<{ query: string; report: LaggardsReport | null }>();
  const current = result?.query === base ? result : undefined;
  const report = current?.report;
  const chartStatus = !current ? "loading" : report ? "ready" : "error";

  useEffect(() => {
    let active = true;
    (async () => {
      try {
        const r = await api<LaggardsReport>(`/metrics/laggards${base}`);
        if (active) setResult({ query: base, report: r });
      } catch {
        if (active) setResult({ query: base, report: null });
      }
    })();
    return () => {
      active = false;
    };
  }, [base]);

  const s = report?.summary;
  const shown = report?.people.length ?? 0;
  const unused = s?.unused ?? 0;
  const hasData = (s?.licensed ?? 0) > 0;
  const chartEmpty = hasData ? "No unused licences in this selection." : "No licence holders in this selection.";
  const chartScope = `Up to ${GROUP_BAR_LIMIT} groups with unused licences`;

  return (
    <div className="space-y-8">
      <div>
        <h1 className="text-2xl font-bold">Laggards</h1>
        <p className="mt-1 text-sm text-slate-500 dark:text-slate-400">
          Licences nobody is using, and which departments and offices they are sitting in.
          This page counts <span className="font-medium">every</span> Copilot app, the same
          as Usage.
        </p>
      </div>

      {/* The warning this page needs most. The privacy decision is not a
          footnote here: a list of named colleagues who used nothing is exactly
          the thing somebody could carry into a performance review
          (`docs/implementation/07-privacy-and-data.md` → P3). */}
      <div className="rounded-lg border border-slate-200 bg-slate-50 px-4 py-3 text-sm text-slate-600 dark:border-slate-700 dark:bg-slate-800/60 dark:text-slate-300">
        <span className="font-semibold">This is for adoption, not for performance.</span>{" "}
        Nobody here is labelled a laggard, and nothing on this page may be used to manage
        anybody&rsquo;s performance — a quiet person may be new, may be on leave, or may
        simply not need Copilot to do their job. The useful thing to do with this page is to
        take back a licence nobody wants.
      </div>

      <FilterBar />

      <EmptyState
        show={Boolean(report) && !hasData && filters.activeCount === 0}
        what="Copilot licences"
      />

      <div className="grid gap-5 sm:grid-cols-2 lg:grid-cols-3">
        <KpiCard
          label="Licence holders"
          info="Everyone holding a Copilot licence today, narrowed by the person slicers above. Dates and task types pick activity rather than people, so they do not change this figure."
          value={s?.licensed.toLocaleString() ?? "—"}
        />
        <KpiCard
          label="Used nothing"
          info="Licence holders with no Copilot conversation at all in the dates shown, in any Copilot app."
          value={s?.unused.toLocaleString() ?? "—"}
          hint={
            s?.unused_pct != null ? `${sharePct(s.unused_pct)} of licence holders` : undefined
          }
        />
        <KpiCard
          label="Never used it once"
          info="Of those, the people with no recorded Copilot use ever, in any app and on any date. These are the licences worth asking about first."
          value={s?.never_used.toLocaleString() ?? "—"}
          hint={s?.lapsed ? `${s.lapsed.toLocaleString()} more have stopped` : undefined}
        />
      </div>

      <div className="grid gap-5 lg:grid-cols-2">
        <RankedBars title="Most unused licences by department" measure="Unused licences" scope={chartScope}
          rows={rankedBarData(report?.departments ?? [], (r) => r.department, (r) => r.unused, GROUP_BAR_LIMIT)}
          status={chartStatus} empty={chartEmpty} colour={1} />
        <RankedBars title="Most unused licences by office" measure="Unused licences" scope={chartScope}
          rows={rankedBarData(report?.offices ?? [], (r) => r.office, (r) => r.unused, GROUP_BAR_LIMIT)}
          status={chartStatus} empty={chartEmpty} colour={1} />
      </div>

      <TableCard
        title="Licences nobody is using"
        info="Every licence holder with no Copilot conversation in the selection. Built outwards from the licence list rather than from the conversations, so somebody who used nothing at all is a row here instead of being quietly missing."
        subtitle={`${
          shown < unused
            ? `The ${shown.toLocaleString()} quietest of ${unused.toLocaleString()} people — the export has every one of them.`
            : `All ${unused.toLocaleString()} of them.`
        } ${period(report?.window)} Last used ignores the slicers on purpose: narrowed by the same dates, it would be blank for everybody on this list.`}
        exportPath={`/metrics/laggards/people.csv${base}`}
        exportFilename="copilot-unused-licences.csv"
      >
        <DataTable
          rows={report?.people ?? []}
          columns={peopleColumns}
          getRowKey={(r) => r.user_id}
          initialSort={{ key: "days_since_last", dir: "desc" }}
          filterable
          maxBodyHeight="max(240px, calc(100vh - 28rem))"
          emptyMessage={chartStatus === "loading" ? "Loading licence holders…" : chartStatus === "error" ? "Could not load licence holders." : hasData ? "Every licence holder used Copilot in this selection." : chartEmpty}
        />
      </TableCard>

      <TableCard
        title="Unused licences by department"
        info="How many of each department's licence holders used nothing. Ranked by that count rather than by adoption: ranked the other way, a two-person department with one unused licence sits above a 300-person one with ninety."
        subtitle="Most unused licences first. A department holding licences that used nothing is still a row — that is the row worth finding."
        exportPath={`/metrics/laggards/departments.csv${base}`}
        exportFilename="copilot-unused-licences-departments.csv"
      >
        <DataTable
          rows={report?.departments ?? []}
          columns={departmentColumns}
          getRowKey={(r) => r.department}
          initialSort={{ key: "unused", dir: "desc" }}
          filterable
          maxBodyHeight="max(240px, calc(100vh - 28rem))"
          emptyMessage={EMPTY}
        />
      </TableCard>

      <TableCard
        title="Unused licences by office"
        info="The same figures grouped by the office location on each person's directory record — where the person sits, not where they were when they used Copilot."
        subtitle="Most unused licences first. An office holding licences that used nothing is still a row."
        exportPath={`/metrics/laggards/offices.csv${base}`}
        exportFilename="copilot-unused-licences-offices.csv"
      >
        <DataTable
          rows={report?.offices ?? []}
          columns={officeColumns}
          getRowKey={(r) => r.office}
          initialSort={{ key: "unused", dir: "desc" }}
          filterable
          maxBodyHeight="max(240px, calc(100vh - 28rem))"
          emptyMessage={EMPTY}
        />
      </TableCard>
    </div>
  );
}
