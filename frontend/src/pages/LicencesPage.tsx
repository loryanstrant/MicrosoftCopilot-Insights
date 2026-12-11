import { useEffect, useState } from "react";
import {
  Area,
  CartesianGrid,
  ComposedChart,
  Legend,
  Line,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import { api } from "../api/client";
import type { LicenceReport } from "../api/types";
import ChartCard from "../components/ChartCard";
import ChartTooltip from "../components/ChartTooltip";
import ChartLegend from "../components/ChartLegend";
import { CHART_COLORS, seriesFill } from "../components/chartTheme";
import DataTable, { type Column } from "../components/DataTable";
import EmptyState from "../components/EmptyState";
import FilterBar from "../components/FilterBar";
import KpiCard from "../components/KpiCard";
import TableCard from "../components/TableCard";
import { filterDeps, metricsQuery, useFilters } from "../filters/FiltersContext";
import { fmtDate, sharePct } from "../lib/format";

type Subscription = LicenceReport["subscriptions"][number];

/** A signed figure read as a direction rather than worked out from a minus
 *  sign — "50 more seats" is the sentence, not "+50". */
function movement(change: number, noun: string): string {
  if (change === 0) return `No change in ${noun} across these dates.`;
  const n = Math.abs(change).toLocaleString();
  return change > 0
    ? `${n} more ${noun} than at the start of these dates.`
    : `${n} fewer ${noun} than at the start of these dates.`;
}

/** The same direction, short enough for a KPI hint whose label already names
 *  the thing being counted. */
function shortMovement(change: number): string {
  if (change === 0) return "No change across these dates";
  const n = Math.abs(change).toLocaleString();
  return `${n} ${change > 0 ? "more" : "fewer"} than at the start`;
}

/** Microsoft's capabilityStatus, as a shape. Anything we have not seen falls
 *  back to the hollow circle rather than disappearing. */
const STATUS_SHAPE: Record<string, string> = {
  Enabled: "●",
  Warning: "◐",
  Suspended: "○",
  LockedOut: "○",
  Deleted: "○",
};

const subscriptionColumns: Column<Subscription>[] = [
  {
    key: "name",
    header: "Subscription",
    fill: true,
    accessor: (r) => r.name,
    // A row collected before the subscription was recorded says so in the
    // cell, because the blank it would otherwise be reads as a product
    // Microsoft has not named rather than as a gap in our own history.
    render: (r) => (
      <span className={r.recorded ? "" : "text-slate-400 dark:text-slate-500"}>
        {r.recorded ? r.name : "○ Not recorded"}
      </span>
    ),
  },
  {
    key: "seats",
    header: "Seats",
    type: "number",
    align: "right",
    accessor: (r) => r.seats,
    filterable: false,
  },
  {
    key: "assigned",
    header: "Handed out",
    type: "number",
    align: "right",
    accessor: (r) => r.assigned,
    filterable: false,
  },
  {
    key: "unassigned",
    header: "Spare",
    type: "number",
    align: "right",
    accessor: (r) => r.unassigned,
    filterable: false,
  },
  {
    key: "assigned_pct",
    header: "Handed out %",
    type: "number",
    align: "right",
    accessor: (r) => r.assigned_pct ?? -1,
    render: (r) => sharePct(r.assigned_pct),
    filterable: false,
  },
  {
    key: "status",
    header: "Status",
    // "Not recorded" rather than a blank, so the filter dropdown offers the
    // same words the cell shows.
    accessor: (r) => r.status ?? "Not recorded",
    // Shape and word, never colour alone. The min width is load-bearing too:
    // without it the column sized itself to the header and squeezed the filter
    // dropdown down to an unreadable sliver.
    render: (r) => (
      <span className="block min-w-[7rem] whitespace-nowrap">
        <span aria-hidden>{STATUS_SHAPE[r.status ?? ""] ?? "○"} </span>
        {r.status || "Not recorded"}
      </span>
    ),
    filter: "select",
  },
];

export default function LicencesPage() {
  const filters = useFilters();
  const [report, setReport] = useState<LicenceReport | null>(null);
  const [loaded, setLoaded] = useState(false);

  const base = metricsQuery(filters);

  useEffect(() => {
    let active = true;
    (async () => {
      try {
        const r = await api<LicenceReport>(`/metrics/licences${base}`);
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
  }, [filterDeps(filters)]);

  const s = report?.summary;
  const history = report?.history ?? [];
  const hasData = history.length > 0;
  const hasHistoryAtAll = Boolean(s?.history_from);

  return (
    <div className="space-y-8">
      <div>
        <h1 className="text-2xl font-bold">Licences</h1>
        <p className="mt-1 text-sm text-slate-500 dark:text-slate-400">
          How many Copilot seats you pay for, how many are handed out, and how that has
          moved. Counted from your subscriptions, not from anybody&rsquo;s activity.
        </p>
      </div>

      <FilterBar />

      {/* Which of the shared slicers this page honoured. A filter bar that
          looks applied and silently is not is worse than no filter bar
          (`api/licences.py`). */}
      <div className="rounded-lg border border-slate-200 bg-slate-50 px-4 py-3 text-sm text-slate-600 dark:border-slate-700 dark:bg-slate-800/60 dark:text-slate-300">
        <span className="font-semibold">The dates apply here. The rest do not.</span>{" "}
        Microsoft reports seats for the whole tenant, so there is no way to show a
        department&rsquo;s or one person&rsquo;s share of them — choosing a person, a
        department, a manager, a country, a task type or an app changes nothing on this page.
        To see who is holding a licence, use <span className="font-medium">Tenant users</span>;
        to see who is holding one and not using it, use{" "}
        <span className="font-medium">Laggards</span>.
      </div>

      <EmptyState
        show={loaded && !hasHistoryAtAll}
        what="Copilot subscriptions"
      />

      {/* Nothing collected inside the chosen dates, on a tenant that does have
          a record. The figures are hidden rather than shown as zeroes: seats
          and handed-out would read 0 while licence holders — a snapshot, not a
          time series — would read its real figure, and the three together
          would not reconcile. */}
      {loaded && hasHistoryAtAll && !hasData && (
        <div className="rounded-lg border border-slate-200 bg-slate-50 px-4 py-3 text-sm text-slate-600 dark:border-slate-700 dark:bg-slate-800/60 dark:text-slate-300">
          <span aria-hidden>○</span>{" "}
          <span className="font-semibold">Nothing was collected in these dates.</span> The
          record runs from {fmtDate(s?.history_from)}
          {s?.history_to ? ` to ${fmtDate(s.history_to)}` : ""} — widen the dates to see it.
        </div>
      )}

      {hasData && (
      <div className="grid gap-5 sm:grid-cols-2 lg:grid-cols-4">
        <KpiCard
          label="Seats you pay for"
          info="Every seat on your Copilot subscriptions on the last day in the dates chosen, added up across all of them. This is the invoice figure, not a count of people."
          value={s?.seats.toLocaleString() ?? "—"}
          // The seat movement belongs on the seat count. It sat under Spare
          // until the first screenshot, where "60 more seats than at the start"
          // under a spare count of 109 read as a claim about spare seats.
          hint={
            s?.as_at
              ? `As at ${fmtDate(s.as_at)} · ${shortMovement(s.seats_change)}`
              : undefined
          }
        />
        <KpiCard
          label="Handed out"
          info="Seats assigned to somebody on that day. Microsoft calls these consumed units: a seat is consumed the moment it is assigned, whether or not the person has ever opened Copilot."
          value={s?.assigned.toLocaleString() ?? "—"}
          hint={s?.assigned_pct != null ? `${sharePct(s.assigned_pct)} of your seats` : undefined}
        />
        <KpiCard
          label="Spare"
          info="Seats you are paying for that are not assigned to anybody. These cost the same as the ones in use."
          value={s?.unassigned.toLocaleString() ?? "—"}
          // The share left over, taken off the handed-out share so the two
          // cards always add to 100% on screen.
          hint={
            s?.assigned_pct != null
              ? `${sharePct(100 - s.assigned_pct)} of your seats`
              : undefined
          }
        />
        <KpiCard
          label="Licence holders"
          info="People the directory says hold Copilot with it switched on. Deliberately shown next to 'Handed out' rather than instead of it: a seat assigned inside a bundle with Copilot switched off is on your invoice and is nobody's licence, so the two can differ. This one figure is always from the last collection, whatever dates you choose — the directory snapshot is rewritten each time and keeps no history — so it is only compared with the seats when the two are from the same day."
          value={s?.holders.toLocaleString() ?? "—"}
          // The gap is only printed when both figures are from the same day.
          // Narrowed to last quarter, this card still shows today's holders
          // while the seats beside it are last quarter's, and the difference
          // would read as a licensing mismatch when it is only the time
          // between them.
          hint={
            s && !s.holders_comparable
              ? s.holders_as_at
                ? `As at ${fmtDate(s.holders_as_at)}, not ${fmtDate(s.as_at)}`
                : undefined
              : s && s.holders_gap !== 0
                ? `${Math.abs(s.holders_gap).toLocaleString()} ${
                    s.holders_gap > 0 ? "more handed out than held" : "more held than handed out"
                  }`
                : s
                  ? "The same as the seats handed out"
                  : undefined
          }
        />
      </div>
      )}

      <ChartCard
        title="Seats over time"
        info="Seats paid for, with the handed-out figure filled underneath. Only days that were actually collected are drawn — a day collection did not run is left out rather than plotted as zero, because a zero would draw a cliff into the middle of a flat line."
        subtitle={
          s?.window_from && s.as_at
            ? `${fmtDate(s.window_from)} to ${fmtDate(s.as_at)}`
            : "Nothing collected in these dates"
        }
      >
        {!hasData ? (
          <p className="text-sm text-slate-500 dark:text-slate-400">
            {hasHistoryAtAll
              ? "Nothing was collected in the dates you chose."
              : "No subscription counts collected yet."}
          </p>
        ) : (
          // ComposedChart, not AreaChart: AreaChart only renders Area children,
          // so the seats line was silently dropped and the chart showed the
          // filled area alone — half the point of it.
          <ResponsiveContainer width="100%" height={320}>
            <ComposedChart data={history} margin={{ left: 8, right: 16, top: 4 }}>
              <CartesianGrid strokeDasharray="3 3" vertical={false} stroke="#e2e8f0" />
              <XAxis
                dataKey="date"
                stroke="#94a3b8"
                fontSize={11}
                tickFormatter={(v: string) => fmtDate(v)}
                minTickGap={28}
              />
              <YAxis allowDecimals={false} stroke="#94a3b8" fontSize={11} />
              <Tooltip
                content={<ChartTooltip lines={["seats"]} />}
                labelFormatter={(v) => fmtDate(String(v))}
              />
              <Legend content={<ChartLegend items={[{name:"Handed out",fill:seriesFill(1,2)},{name:"Seats you pay for",fill:CHART_COLORS[7],line:true,dashed:true}]} />} />
              {/* Handed out is the filled area and seats is the line above it,
                  so the gap between them — the seats nobody has — is the shape
                  a reader sees without having to tell two colours apart. */}
              <Area
                type="monotone"
                dataKey="assigned"
                name="Handed out"
                stroke={CHART_COLORS[1]}
                fill={seriesFill(1,2)}
                fillOpacity={1}
                strokeWidth={2}
                isAnimationActive={false}
              />
              <Line
                type="monotone"
                dataKey="seats"
                name="Seats you pay for"
                strokeDasharray="5 3"
                stroke={CHART_COLORS[7]}
                style={{ filter: "drop-shadow(0 0 1px white)" }}
                strokeWidth={2}
                dot={false}
                isAnimationActive={false}
              />
            </ComposedChart>
          </ResponsiveContainer>
        )}
      </ChartCard>

      {/* What the chart above does not show, said in words and shapes rather
          than left for somebody to infer from the line. */}
      {s && hasData && (
        <div className="space-y-1 text-sm text-slate-500 dark:text-slate-400">
          <p>
            <span aria-hidden>●</span> {s.days_recorded.toLocaleString()}{" "}
            {s.days_recorded === 1 ? "day was" : "days were"} collected in these dates.{" "}
            {movement(s.assigned_change, "seats handed out")}
          </p>
          {s.days_missing > 0 && (
            <p>
              <span aria-hidden>◐</span> {s.days_missing.toLocaleString()}{" "}
              {s.days_missing === 1 ? "day inside this span has" : "days inside this span have"}{" "}
              no reading at all, because collection did not run. The line is drawn straight
              across {s.days_missing === 1 ? "it" : "them"} — the figures either side are real,
              the join between them is not a measurement.
            </p>
          )}
          <p>
            <span aria-hidden>○</span> The record starts on{" "}
            {fmtDate(s.history_from)}
            {s.history_to ? ` and ends on ${fmtDate(s.history_to)}` : ""}. Microsoft does not
            keep seat counts you can go back and fetch, so there is no way to show anything
            before the first collection ran, and no backfill can reach further back.
          </p>
          {(s.suspended > 0 || s.warning > 0 || s.locked_out > 0) && (
            <p>
              <span aria-hidden>◐</span> On the last day collected,{" "}
              {[
                s.warning > 0 ? `${s.warning.toLocaleString()} in warning` : null,
                s.suspended > 0 ? `${s.suspended.toLocaleString()} suspended` : null,
                s.locked_out > 0 ? `${s.locked_out.toLocaleString()} locked out` : null,
              ]
                .filter(Boolean)
                .join(", ")}
              . Those seats are past or passing the end of a subscription term — worth a word
              with whoever renews it.
            </p>
          )}
        </div>
      )}

      <TableCard
        title="Each subscription"
        info="Every Copilot-granting subscription recorded on the last day in the dates chosen, biggest first. Copilot ships inside more than one subscription, so a day is several rows here and the figures above are their total."
        subtitle={
          s?.as_at
            ? `As at ${fmtDate(s.as_at)}. ${
                s.subscriptions === 1
                  ? "One subscription grants Copilot."
                  : `${s.subscriptions.toLocaleString()} subscriptions grant Copilot.`
              } Spare seats sit in whichever one is listed, so this is the row to read before buying more.`
            : "Nothing collected in these dates."
        }
        exportPath={`/metrics/licences/subscriptions.csv${base}`}
        exportFilename="copilot-subscriptions.csv"
      >
        <DataTable
          rows={report?.subscriptions ?? []}
          columns={subscriptionColumns}
          getRowKey={(r) => r.sku_id ?? r.name}
          initialSort={{ key: "seats", dir: "desc" }}
          filterable
          maxBodyHeight="max(240px, calc(100vh - 28rem))"
          emptyMessage="No subscriptions recorded on that day."
        />
      </TableCard>

      <TableCard
        title="Day by day"
        info="One row per day that was collected, already summed across that day's subscriptions. The export is the same rows."
        subtitle="Newest first. A day missing from this table was never collected."
        exportPath={`/metrics/licences/history.csv${base}`}
        exportFilename="copilot-licences.csv"
      >
        <DataTable
          rows={history}
          columns={[
            {
              key: "date",
              header: "Date",
              type: "date",
              fill: true,
              accessor: (r) => r.date,
              render: (r) => (
                <span className="whitespace-nowrap">{fmtDate(r.date)}</span>
              ),
              filterable: false,
            },
            {
              key: "seats",
              header: "Seats",
              type: "number",
              align: "right",
              accessor: (r) => r.seats,
              filterable: false,
            },
            {
              key: "assigned",
              header: "Handed out",
              type: "number",
              align: "right",
              accessor: (r) => r.assigned,
              filterable: false,
            },
            {
              key: "unassigned",
              header: "Spare",
              type: "number",
              align: "right",
              accessor: (r) => r.unassigned,
              filterable: false,
            },
            {
              key: "assigned_pct",
              header: "Handed out %",
              type: "number",
              align: "right",
              accessor: (r) => r.assigned_pct ?? -1,
              render: (r) => sharePct(r.assigned_pct),
              filterable: false,
            },
            {
              key: "subscriptions",
              header: "Subscriptions",
              type: "number",
              align: "right",
              accessor: (r) => r.subscriptions,
              filterable: false,
            },
          ]}
          getRowKey={(r) => r.date}
          initialSort={{ key: "date", dir: "desc" }}
          maxBodyHeight="max(240px, calc(100vh - 28rem))"
          emptyMessage="Nothing collected in these dates."
        />
      </TableCard>
    </div>
  );
}
