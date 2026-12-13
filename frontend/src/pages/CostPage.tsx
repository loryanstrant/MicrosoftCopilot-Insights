// What Cowork costs: Copilot Credits read from Microsoft's cost management API,
// and Copilot spend from Azure Cost Management. The two are never added: they
// are one consumption in two units.
//
// Microsoft bills credits per person per day, so the only credits figures here
// that are measurements are the organisation's funding and balance. Everything
// per task, per use case and per schedule is a day's credits shared equally
// between that person's tasks for the day, and says so.
//
// The old wording said a task was "matched by time" and otherwise "estimated
// from working time". Both of those read Copilot's replies to place a billing
// session against a task, and prompts-only retention keeps no reply, so neither
// phrase describes anything this product still does. Amounts recorded that way
// are kept as they stand and labelled historical; only the claim made about
// where they came from is corrected.
import { useState } from "react";
import InfoTip from "../components/InfoTip";
import {
  Bar,
  CartesianGrid,
  ComposedChart,
  Legend,
  Line,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import { useSpecialistReport } from "./useSpecialistReport";
import { ReportLink } from "../filters/ReportNavigation";
import type { CostReport, LimbKind } from "../api/types";
import ChartCard from "../components/ChartCard";
import ChartTooltip from "../components/ChartTooltip";
import ChartLegend from "../components/ChartLegend";
import DataTable, { type Column } from "../components/DataTable";
import FilterBar from "../components/FilterBar";
import KpiCard from "../components/KpiCard";
import RestrictedText from "../components/RestrictedText";
import SourceNote from "../components/SourceNote";
import { CHART_COLORS, seriesFill } from "../components/chartTheme";
import { ScheduleDrawer } from "./SchedulesPage";
import { metricsQuery, useFilters } from "../filters/FiltersContext";
import {
  creditUnitWord as unitWord,
  fmtCredits,
  fmtDate,
  fmtMonth,
  fmtMoney,
  fmtPrice,
  sharePct,
} from "../lib/format";
import { UNAVAILABLE, UNAVAILABLE_HINT, unavailableNote } from "../lib/promptsOnly";

type Person = CostReport["people_rows"][number];
type Dept = CostReport["departments"][number];
type UseCaseCost = CostReport["use_cases"][number];
type ScheduleCost = CostReport["schedules"][number];
type Group = CostReport["azure"]["groups"][number];

const num = (v: number | null | undefined) => <span className="tabular-nums">{fmtCredits(v)}</span>;

// Microsoft calls a credit "copilotCredit", which is an identifier and not a
// word anybody says, so a credit is called a credit on screen. Any other unit
// is printed exactly as Microsoft returned it: a figure in a unit we cannot
// name is not credits, and the collector marks that row partial for the same
// reason (docs/sources/copilot-credits.md → Rule 2).
// Which limit a person ran up against first. The figure on its own is
// unreadable without it: "400 left" is a different claim when it is the whole
// tenant's pool than when it is a cap on that one person (8c.4).
const BINDS_WORDS: Record<LimbKind, string> = {
  personal: "personal limit",
  policy: "policy limit",
  pool: "credit pool",
};

/** Microsoft's own watermark on a set of figures, in words.
 *
 *  Never our fetch time. The balance and the funding report refresh less often
 *  than the collector runs, so "read 2 minutes ago" would be true about the
 *  request and a lie about the figure. A report Microsoft did not stamp gets no
 *  date invented for it. */
function Watermark({ at }: { at: string | null }) {
  return (
    <p className="mt-3 text-xs text-slate-500 dark:text-slate-400">
      {at
        ? `Microsoft last updated these figures on ${fmtDate(at)}.`
        : "Microsoft has not stamped these figures with a date."}
    </p>
  );
}

function moneyColumn<T>(get: (r: T) => number | null, currency: string | null): Column<T> {
  return {
    key: "cost",
    header: "Est. cost",
    type: "number",
    align: "right",
    accessor: get,
    render: (r) => <span className="tabular-nums">{fmtMoney(get(r), currency)}</span>,
    filterable: false,
  };
}

export default function CostPage() {
  const filters = useFilters();
  const { data: r, status } = useSpecialistReport<CostReport>(
    `/metrics/costs${metricsQuery(filters)}`, "cost data",
  );
  const [schedule, setSchedule] = useState<string | null>(null);

  const price = r?.price;
  const cur = price?.currency ?? r?.azure.currency ?? null;
  const hasAzure = (r?.azure.daily.length ?? 0) > 0;

  const personCols: Column<Person>[] = [
    {
      key: "name",
      header: "Person",
      accessor: (x) => x.name,
      render: (x) => <ReportLink to="/conversations" patch={{ users: [x.user_id], apps: ["Cowork"] }}>{x.name}</ReportLink>,
    },
    { key: "department", header: "Department", accessor: (x) => x.department ?? "" },
    { key: "credits", header: "Credits", type: "number", align: "right", accessor: (x) => x.credits, render: (x) => num(x.credits), filterable: false },
    {
      // Always an estimate, and the header says so: Microsoft's tenant balance
      // is the only credits figure on this page presented as fact (8c.7).
      key: "left",
      header: "Credits left (est.)",
      type: "number",
      align: "right",
      accessor: (x) => x.remaining,
      render: (x) =>
        x.remaining == null ? (
          <span className="text-slate-400">—</span>
        ) : (
          <span className="whitespace-nowrap">
            <span className="tabular-nums">{fmtCredits(x.remaining)}</span>{" "}
            <span className="text-xs text-slate-500 dark:text-slate-400">
              {unitWord(x.remaining_unit)} · {x.binds ? BINDS_WORDS[x.binds] : "no limit set"}
              {/* Microsoft doesn't report an all-users policy's own
                  consumption, so that cap is worked back from the tenant
                  total — said out loud rather than passed off as measured
                  (8c.5). */}
              {x.remaining_inferred ? " (inferred)" : ""}
            </span>
          </span>
        ),
      filterable: false,
    },
    { key: "tasks", header: "Tasks", type: "number", align: "right", accessor: (x) => x.tasks, filterable: false },
    { key: "per", header: "Per task", type: "number", align: "right", accessor: (x) => x.credits_per_task, render: (x) => num(x.credits_per_task), filterable: false },
    {
      key: "sched",
      header: "On schedules",
      type: "number",
      align: "right",
      accessor: (x) => x.scheduled_pct,
      render: (x) => <span className="tabular-nums">{sharePct(x.scheduled_pct)}</span>,
      filterable: false,
    },
    moneyColumn<Person>((x) => x.cost, cur),
  ];
  const deptCols: Column<Dept>[] = [
    { key: "department", header: "Department", accessor: (x) => x.department },
    { key: "people", header: "People", type: "number", align: "right", accessor: (x) => x.people, filterable: false },
    { key: "credits", header: "Credits", type: "number", align: "right", accessor: (x) => x.credits, render: (x) => num(x.credits), filterable: false },
    { key: "pp", header: "Per person", type: "number", align: "right", accessor: (x) => x.credits_per_person, render: (x) => num(x.credits_per_person), filterable: false },
    moneyColumn<Dept>((x) => x.cost, cur),
  ];
  const useCols: Column<UseCaseCost>[] = [
    { key: "name", header: "Use case", fill: true, accessor: (x) => x.name, render: (x) => <span className="block truncate font-medium text-slate-800 dark:text-slate-100" title={x.name}>{x.name}</span> },
    { key: "people", header: "People", type: "number", align: "right", accessor: (x) => x.people, filterable: false },
    { key: "credits", header: "Credits", type: "number", align: "right", accessor: (x) => x.credits, render: (x) => num(x.credits), filterable: false },
    { key: "month", header: "A month", type: "number", align: "right", accessor: (x) => x.credits_per_month, render: (x) => num(x.credits_per_month), filterable: false },
    moneyColumn<UseCaseCost>((x) => x.cost, cur),
  ];
  const schedCols: Column<ScheduleCost>[] = [
    { key: "who", header: "Person", accessor: (x) => x.user_name, render: (x) => <span className="whitespace-nowrap font-medium">{x.user_name}</span> },
    {
      key: "brief",
      header: "Schedule",
      accessor: (x) => x.brief,
      render: (x) => {
        // Withheld from an organisation viewer without the prompt-reader
        // role, so a null here is by design rather than a schedule with no
        // brief (issue #19). The flag lives on the report envelope, not on
        // each cost schedule row.
        const hidden = r?.text_hidden && !x.brief;
        return (
          <span className="block max-w-[22rem] truncate" title={x.brief ?? undefined}>
            <span className="mr-2 text-xs text-slate-400">⏱ {x.cadence_label}</span>
            {hidden ? <RestrictedText variant="inline" /> : x.brief}
          </span>
        );
      },
    },
    { key: "runs", header: "Runs", type: "number", align: "right", accessor: (x) => x.runs, filterable: false },
    { key: "credits", header: "Credits", type: "number", align: "right", accessor: (x) => x.credits, render: (x) => num(x.credits), filterable: false },
    moneyColumn<ScheduleCost>((x) => x.cost, cur),
  ];
  const groupCols: Column<Group>[] = [
    { key: "rg", header: "Resource group", accessor: (x) => x.resource_group, render: (x) => <span className="font-mono text-xs">{x.resource_group}</span> },
    { key: "meter", header: "Meter category", accessor: (x) => x.meter_category },
    {
      key: "copilot",
      header: "Counts as Copilot",
      accessor: (x) => (x.copilot ? "Yes" : "No"),
      render: (x) => (x.copilot ? <span className="text-emerald-700 dark:text-emerald-400">● Yes</span> : <span className="text-slate-400">○ No</span>),
    },
    {
      key: "cost",
      header: "Cost",
      type: "number",
      align: "right",
      accessor: (x) => x.cost,
      render: (x) => <span className="tabular-nums">{fmtMoney(x.cost, r?.azure.currency ?? cur)}</span>,
      filterable: false,
    },
  ];
  const monthly = (r?.monthly ?? []).map((m) => ({ ...m, label: fmtMonth(m.month) }));

  // What the per-task credit figures stand on. Both kinds are estimates:
  // Microsoft bills credits per person per day and never per task, so no
  // per-task figure here is a measurement and none is described as one. The
  // current estimate is a person's credits for one day shared equally between
  // the tasks they started that day; an older figure was worked out under the
  // previous scheme, which shared a day out by how long Cowork worked on each
  // task — read from Copilot's replies, which are not kept — so it cannot be
  // worked out again and is shown as it was recorded, labelled historical
  // (8c.1, 8c.2).
  const basis = r?.credits_source.task_basis;
  const basisWords = (() => {
    if (!basis || (!basis.estimated_tasks && !basis.legacy_tasks)) return null;
    const estimated = basis.estimated_tasks.toLocaleString();
    const legacy = basis.legacy_tasks.toLocaleString();
    const unit = unitWord(basis.unit);
    if (!basis.legacy_tasks)
      return `All ${estimated} of these task figures are estimates: each person's credits for a day, shared equally between the tasks they started that day. None of them is a measurement of a single task.`;
    if (!basis.estimated_tasks)
      return `All ${legacy} of these task figures (${fmtCredits(basis.legacy_credits)} ${unit}) were worked out under the previous scheme and are shown exactly as they were recorded. That scheme shared a day out by how long Cowork worked on each task, which was read from Copilot's replies; those replies are no longer reported, so these figures are historical and cannot be worked out again.`;
    return `${estimated} task figures are estimates (${fmtCredits(basis.estimated_credits)} ${unit}): each person's credits for a day, shared equally between the tasks they started that day. ${legacy} are older figures (${fmtCredits(basis.legacy_credits)} ${unit}), kept as they were recorded under the previous scheme and shown as historical. Neither is a measurement of a single task.`;
  })();

  return (
    <div className="space-y-8">
      <div>
        <h1 className="text-2xl font-bold">Cost</h1>
        <p className="mt-1 max-w-3xl text-sm text-slate-500 dark:text-slate-400">
          Copilot Credits read from Microsoft, and Copilot spend from Azure. Microsoft
          reports credits per person per day; below that, each day is shared equally
          between that person&rsquo;s tasks for the day, so per-task, per-use-case and
          per-schedule figures are estimates.
        </p>
        {/* Above every credits figure on the page, not beside one of them: a
            reader has to meet the caveat before they meet the numbers. */}
        {r && (
          <SourceNote tone="preview" className="mt-3 max-w-3xl">
            {r.credits_source.note}
          </SourceNote>
        )}
      </div>

      <FilterBar appScope="cowork" />
      {status}

      {/* Nothing collected is not the same as nothing spent, so the page says
          which one it is. Credits are read from Microsoft now, so the way out
          of this state is a connection and a collection — never an upload. */}
      {r && !r.credits_source.collected && !hasAzure && !r.tasks && (
        <div className="card p-10 text-center">
          <h2 className="mb-2 text-lg font-semibold text-slate-800 dark:text-slate-100">No cost data yet</h2>
          <p className="mx-auto max-w-xl text-sm text-slate-500 dark:text-slate-400">
            Nothing has been collected from Microsoft&rsquo;s cost management API yet. Connect Microsoft
            Graph in <strong>Settings</strong> and run a collection. Azure subscriptions are still added
            in <strong>Settings → Azure cost and credits</strong>. An administrator can set these up; the
            Setup guide has the steps.
          </p>
        </div>
      )}

      {/* Credits collected from Microsoft, or Azure spend collected, opens
          this gate; each section below keeps its own guard too. */}
      {r && (r.credits_source.collected || hasAzure || r.tasks > 0) && (
        <>
          <div className="card space-y-1 p-4 text-sm">
            <p>Filters narrow Cowork task estimates. Azure spend, funding and balances cover the whole organisation on their own dates.</p>
            {!r.tasks && <p>No costed tasks in this selection. Missing estimates do not mean zero spend.</p>}
          </div>
          <div className="grid gap-5 sm:grid-cols-2 lg:grid-cols-4">
            <KpiCard
              label="Estimated credits" info="Credits attributed to costed Cowork tasks in this selection. Microsoft bills credits per person per day, not per task. Money uses the price per credit shown below."
              value={r.tasks ? fmtCredits(r.credits) : "—"}
              hint={r.tasks && r.cost != null ? `≈ ${fmtMoney(r.cost, cur)}${price?.source === "list" ? " at list price" : ""}` : undefined}
            />
            <KpiCard
              label="Credits per task" info="Credits divided by costed tasks. Every per-task figure is an estimate: a person's credits for a day, shared equally between the tasks they started that day. The line under this row says how many figures are current estimates and how many are older ones kept as recorded."
              value={fmtCredits(r.credits_per_task)}
              hint={r.tasks ? `Across ${r.tasks.toLocaleString()} costed tasks · ${fmtCredits(r.credits_per_person)} per person` : "No costed tasks"}
            />
            <KpiCard
              label="Spent on runs that found nothing"
              value={UNAVAILABLE}
              hint={UNAVAILABLE_HINT}
              info={unavailableNote("Credits spent on runs that found nothing")}
            />
            <KpiCard
              label="Copilot spend in Azure" info="Daily Copilot pay-as-you-go cost billed through Azure, from Azure Cost Management, for the subscriptions set in Settings."
              value={hasAzure ? fmtMoney(r.azure.copilot_total, r.azure.currency ?? cur) : "—"}
              hint={
                hasAzure
                  ? `${r.azure.currency ? `${r.azure.currency} · ` : ""}${fmtDate(r.azure.from)} – ${fmtDate(r.azure.to)}`
                  : r.azure.configured
                    ? "◐ Waiting for the first collection"
                    : "Not connected — see Settings"
              }
            />
          </div>

          {(basisWords || price) && (
            <div className="space-y-1 text-xs text-slate-500 dark:text-slate-400">
              {basisWords && <p>{basisWords}</p>}
              {price && (
                <p>
                  {price.source === "settings"
                    ? `Money at ${fmtPrice(price.price, cur)} a credit, from Settings.`
                    : price.source === "implied"
                      ? `Money at ${fmtPrice(price.price, cur)} a credit, implied by Copilot spend in Azure over pay-as-you-go credits (${price.months.map((m) => fmtMonth(m.month)).join(", ")}).`
                      : `Money at ${fmtPrice(price.price, cur)} a credit — Microsoft's pay-as-you-go list price. Set your own price and currency in Settings if your agreement differs.`}
                </p>
              )}
            </div>
          )}

          {/* Four rows, never one total, and never a subtraction between them:
              overage is money owed on top of what was prepaid, and use nobody
              was charged for must never come off a paid pool (8c.8). The
              balance sits in the same card because it answers the next
              question a reader has — and it is the one credits figure here
              that is a fact rather than an estimate. */}
          {r.credits_source.collected && (
            <div className="card space-y-6 p-6">
              <div>
                <h3 className="text-sm font-semibold text-slate-700 dark:text-slate-200">
                  How the reported month was funded
                  <InfoTip>
                    Microsoft&rsquo;s funding report for the month, kept as four separate figures. They are
                    never added together: overage is owed on top of what was prepaid, and use nobody was
                    charged for is never taken off a paid pool.
                  </InfoTip>
                </h3>
                <p className="text-xs text-slate-400 dark:text-slate-500">
                  {r.credits_source.month ? fmtMonth(r.credits_source.month) : "The latest month Microsoft has reported"} ·
                  four separate figures, never added up
                </p>
                <ul className="mt-4 space-y-2">
                  {r.credits_source.funding.map((f) => (
                    <li
                      key={f.funding_class}
                      className="flex flex-wrap items-start justify-between gap-3 rounded-lg border border-slate-200 p-3 dark:border-slate-700"
                    >
                      <div>
                        <div className="text-sm font-medium text-slate-800 dark:text-slate-100">{f.label}</div>
                        <div className="mt-0.5 text-xs text-slate-500 dark:text-slate-400">{f.detail}</div>
                        {f.partial && (
                          <div className="mt-1 text-xs text-amber-700 dark:text-amber-400">
                            ◐ Partial — {f.note ?? "Microsoft has not finished reporting this figure."}
                          </div>
                        )}
                      </div>
                      <div className="whitespace-nowrap text-right text-sm">
                        {f.credits == null ? (
                          // Not a nought. Microsoft did not report this class
                          // at all, and "0" would read as "nothing was funded
                          // this way", which is a different statement.
                          <span className="text-slate-500 dark:text-slate-400">— not reported</span>
                        ) : (
                          <span className="font-semibold tabular-nums text-slate-800 dark:text-slate-100">
                            {fmtCredits(f.credits)}{" "}
                            <span className="text-xs font-normal text-slate-500 dark:text-slate-400">
                              {unitWord(f.unit)}
                            </span>
                          </span>
                        )}
                      </div>
                    </li>
                  ))}
                </ul>
                <Watermark at={r.credits_source.funding_as_of} />
              </div>

              {r.credits_source.balance.length > 0 && (
                <div className="border-t border-slate-100 pt-5 dark:border-slate-700">
                  <h3 className="text-sm font-semibold text-slate-700 dark:text-slate-200">
                    Microsoft&rsquo;s credit balance
                    <InfoTip>
                      What Microsoft says was bought, used and left, per billing method. Microsoft reports the
                      figure left over itself — this product never works it out by subtraction.
                    </InfoTip>
                  </h3>
                  <p className="text-xs text-slate-400 dark:text-slate-500">
                    Microsoft&rsquo;s own figures — the only credits on this page that are not an estimate
                  </p>
                  <ul className="mt-4 space-y-2">
                    {r.credits_source.balance.map((b) => (
                      <li key={b.billing_method} className="rounded-lg border border-slate-200 p-3 dark:border-slate-700">
                        <div className="text-sm font-medium text-slate-800 dark:text-slate-100">{b.label}</div>
                        <div className="mt-1 flex flex-wrap gap-x-6 gap-y-1 text-xs text-slate-600 dark:text-slate-300">
                          <span>
                            Bought <span className="tabular-nums">{fmtCredits(b.purchased)}</span> {unitWord(b.unit)}
                          </span>
                          <span>
                            Used <span className="tabular-nums">{fmtCredits(b.consumed)}</span> {unitWord(b.unit)}
                          </span>
                          <span>
                            Left <span className="tabular-nums">{fmtCredits(b.remaining)}</span> {unitWord(b.unit)}
                          </span>
                        </div>
                        {b.partial && (
                          <div className="mt-1 text-xs text-amber-700 dark:text-amber-400">
                            ◐ Partial — {b.note ?? "Microsoft has not finished reporting this balance."}
                          </div>
                        )}
                      </li>
                    ))}
                  </ul>
                  <Watermark at={r.credits_source.balance_as_of} />
                </div>
              )}
            </div>
          )}

          {monthly.length > 0 && (
            <ChartCard title="By month" info="Bars: estimated credits for the selection per month. Line: Copilot spend billed through Azure." subtitle={[r.tasks > 0 && "Estimated credits for the selection", hasAzure && "Organisation-wide Azure spend"].filter(Boolean).join(" · ")}>
              <ResponsiveContainer width="100%" height={260}>
                <ComposedChart data={monthly} margin={{ left: 0, right: 8, top: 4 }}>
                  <CartesianGrid strokeDasharray="3 3" vertical={false} stroke="#e2e8f0" />
                  <XAxis dataKey="label" stroke="#94a3b8" fontSize={11} />
                  <YAxis yAxisId="credits" stroke="#94a3b8" fontSize={11} />
                  <YAxis yAxisId="money" orientation="right" stroke="#94a3b8" fontSize={11} />
                  <Tooltip content={<ChartTooltip lines={["azure_copilot"]} />} />
                  <Legend content={<ChartLegend items={[...(r.tasks ? [{name:"Credits",fill:seriesFill(0,hasAzure?2:1)}] : []),...(hasAzure?[{name:`Azure Copilot spend (${r.azure.currency ?? ""})`,fill:CHART_COLORS[7],line:true,dashed:true}]:[])]} />} />
                  {r.tasks > 0 && <Bar yAxisId="credits" dataKey="credits" name="Credits" fill={seriesFill(0, hasAzure ? 2 : 1)} radius={[4, 4, 0, 0]} />}
                  {hasAzure && (
                    <Line yAxisId="money" dataKey="azure_copilot" name={`Azure Copilot spend (${r.azure.currency ?? ""})`} stroke={CHART_COLORS[7]} style={{ filter: "drop-shadow(0 0 1px white)" }} strokeWidth={2} strokeDasharray="5 3" dot />
                  )}
                </ComposedChart>
              </ResponsiveContainer>
            </ChartCard>
          )}

          {r.people_rows.length > 0 && (
            <div className="card overflow-hidden">
              <div className="border-b border-slate-100 px-5 py-4 dark:border-slate-700">
                <h3 className="text-sm font-semibold text-slate-700 dark:text-slate-200">People<InfoTip>Estimated credits per person for the tasks in this selection, and the share spent on scheduled runs.</InfoTip></h3>
                <p className="text-xs text-slate-400 dark:text-slate-500">
                  Select a person for their Cowork conversations, including tasks without cost estimates.
                  &ldquo;On schedules&rdquo; is the share spent on scheduled runs.
                  &ldquo;Credits left&rdquo; is an estimate for the whole month rather than this selection, and names the
                  limit that runs out first: a personal limit, a spending policy, or the tenant&rsquo;s credit pool.
                </p>
              </div>
              <DataTable rows={r.people_rows} columns={personCols} getRowKey={(x) => x.user_id} initialSort={{ key: "credits", dir: "desc" }} />
            </div>
          )}

          {r.schedules.length > 0 && (
            <div className="card overflow-hidden">
              <div className="border-b border-slate-100 px-5 py-4 dark:border-slate-700">
                <h3 className="text-sm font-semibold text-slate-700 dark:text-slate-200">What schedules cost<InfoTip>The most expensive schedules by credits spent.</InfoTip></h3>
                <p className="text-xs text-slate-400 dark:text-slate-500">
                  The most expensive schedules, by credits spent. Select one for its runs.
                </p>
                <p className="mt-1 text-xs text-slate-400 dark:text-slate-500">
                  {unavailableNote("Credits spent on runs that found nothing")}
                </p>
              </div>
              <DataTable
                rows={r.schedules}
                columns={schedCols}
                getRowKey={(x) => x.schedule_id}
                initialSort={{ key: "credits", dir: "desc" }}
                rowClassName={() => "cursor-pointer hover:bg-slate-50 dark:hover:bg-slate-700/40"}
                onRowClick={(x) => setSchedule(x.schedule_id)}
              />
            </div>
          )}

          <div className="grid gap-6 2xl:grid-cols-2">
            {r.use_cases.length > 0 && (
              <div className="card overflow-hidden">
                <div className="border-b border-slate-100 px-5 py-4 dark:border-slate-700">
                  <h3 className="text-sm font-semibold text-slate-700 dark:text-slate-200">By use case<InfoTip>Estimated credits per use case.</InfoTip></h3>
                  <p className="text-xs text-slate-400 dark:text-slate-500">
                    {unavailableNote("Credits spent on runs that found nothing")}
                  </p>
                </div>
                <DataTable rows={r.use_cases} columns={useCols} getRowKey={(x) => x.use_case_id} initialSort={{ key: "credits", dir: "desc" }} />
              </div>
            )}
            {r.departments.length > 0 && (
              <div className="card overflow-hidden">
                <div className="border-b border-slate-100 px-5 py-4 dark:border-slate-700">
                  <h3 className="text-sm font-semibold text-slate-700 dark:text-slate-200">By department<InfoTip>Estimated credits per Entra department.</InfoTip></h3>
                </div>
                <DataTable rows={r.departments} columns={deptCols} getRowKey={(x) => x.department} initialSort={{ key: "credits", dir: "desc" }} />
              </div>
            )}
          </div>

          {hasAzure && (
            <div className="card overflow-hidden">
              <div className="border-b border-slate-100 px-5 py-4 dark:border-slate-700">
                <h3 className="text-sm font-semibold text-slate-700 dark:text-slate-200">Azure spend<InfoTip>Daily cost from Azure Cost Management, by resource group and meter category. Rows counted as Copilot are set in Settings.</InfoTip></h3>
                <p className="text-xs text-slate-400 dark:text-slate-500">
                  {fmtDate(r.azure.from)} – {fmtDate(r.azure.to)} · Copilot {fmtMoney(r.azure.copilot_total, r.azure.currency)} ·
                  other {fmtMoney(r.azure.other_total, r.azure.currency)}. What counts as Copilot is set in Settings.
                </p>
              </div>
              <DataTable rows={r.azure.groups} columns={groupCols} getRowKey={(x) => `${x.resource_group}|${x.meter_category}`} initialSort={{ key: "cost", dir: "desc" }} />
            </div>
          )}
        </>
      )}

      {schedule && <ScheduleDrawer scheduleId={schedule} onClose={() => setSchedule(null)} />}
    </div>
  );
}
