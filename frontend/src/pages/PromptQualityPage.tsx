// How clearly people across the organisation ask Copilot for things, and what
// kinds of work they hand over — from the Azure OpenAI analysis.
//
// This was the Delegation page until phase 7c. It kept the Cowork word while it
// only ever had Cowork tasks in it; scoring widened to every Copilot app in 7a
// and the report behind this page widened with it, so the page is now about
// prompt quality wherever the prompt was typed.
//
// How a task turned out, and the share of tasks that completed, used to sit
// beside the scores. Both were read off Cowork's own answer, which this build
// does not collect (``lib/promptsOnly.ts``), so they are reported as unavailable
// in the places they used to occupy — never as a zero, and never quietly
// dropped.
//
// The person drawer this page used to carry is now the People coaching page,
// because that is what the approved navigation has under Quality
// (``docs/consolidation.md`` → Navigation). A reader who wants one person's
// coaching follows their name there rather than opening a panel over the table
// they were reading.
import { useEffect, useMemo, useState } from "react";
import InfoTip from "../components/InfoTip";
import { Link } from "react-router-dom";
import {
  Bar,
  BarChart,
  CartesianGrid,
  Line,
  LineChart,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import { api } from "../api/client";
import type { AnalysisReport, AnalysisTally } from "../api/types";
import ChartCard from "../components/ChartCard";
import ChartTooltip from "../components/ChartTooltip";
import DataTable, { type Column } from "../components/DataTable";
import FilterBar from "../components/FilterBar";
import KpiCard from "../components/KpiCard";
import { CHART_COLORS } from "../components/chartTheme";
import { filterDeps, metricsQuery, useFilters } from "../filters/FiltersContext";
import {
  frameworkVersions,
  FUNCTION_LABEL,
  LEVER_LABEL,
  LeverBar,
  ScoreTag,
  TASK_TYPE_LABEL,
  label,
} from "../lib/analysis";
import { UNAVAILABLE, UNAVAILABLE_HINT, unavailableNote } from "../lib/promptsOnly";
import { fmtDate, joinWords, num1, sharePct } from "../lib/format";
import { coveragePercent, lastRunBacklog } from "../lib/analysisCoverage";

type PersonRow = AnalysisReport["people"][number];
type DeptRow = AnalysisReport["departments"][number];

// The framework version is labelled on this page at all because the scores are
// not comparable with the old Prompt Analyser or Cowork Insights numbers, nor
// across versions of this framework (``docs/brief-quality.md`` lines 56-57): a
// trend starts again when the version changes and a reader cannot see that in a
// figure out of 10. It used to be a constant here — a literal 1 — which would
// have gone on claiming version 1 the day version 2 shipped. It now comes from
// the report, measured off the rows the report covers, and
// ``frameworkVersions`` in ``lib/analysis`` turns it into the words below.

const scoreCell = (v: number | null) => <ScoreTag score={v == null ? null : Math.round(v * 10) / 10} compact />;

function tallyColumns(header: string, labels: Record<string, string>): Column<AnalysisTally>[] {
  return [
    { key: "key", header, accessor: (r) => label(labels, r.key) },
    // "Conversations", not "Tasks": since 7c these tallies count a prompt typed
    // into any Copilot app, and only some of those were handed to Cowork.
    { key: "tasks", header: "Conversations", type: "number", align: "right", accessor: (r) => r.tasks, filterable: false },
    { key: "people", header: "People", type: "number", align: "right", accessor: (r) => r.people, filterable: false },
    {
      key: "score",
      header: "Brief",
      type: "number",
      align: "right",
      accessor: (r) => r.average_score,
      render: (r) => scoreCell(r.average_score),
      filterable: false,
    },
  ];
}

/** The note under every table that used to carry a Completed column. */
const COMPLETION_NOTE = unavailableNote("Completion rates");

const PEOPLE_COLUMNS: Column<PersonRow>[] = [
  {
    key: "name",
    header: "Person",
    accessor: (r) => r.name,
    // A link rather than a row that happens to be clickable: it is the one
    // thing on this table a reader wants to follow, it reaches it with the
    // keyboard, and the browser shows where it goes before they commit to
    // leaving the page they are reading.
    render: (r) => (
      <Link
        to={`/people-coaching?person=${encodeURIComponent(r.user_id)}`}
        className="whitespace-nowrap font-medium text-brand-600 hover:underline dark:text-brand-400"
      >
        {r.name}
      </Link>
    ),
  },
  { key: "department", header: "Department", accessor: (r) => r.department ?? "" },
  { key: "scored", header: "Briefs scored", type: "number", align: "right", accessor: (r) => r.scored, filterable: false },
  {
    key: "score",
    header: "Average brief",
    type: "number",
    align: "right",
    accessor: (r) => r.average_score,
    render: (r) => scoreCell(r.average_score),
    filterable: false,
  },
  {
    key: "weakest",
    header: "Most often weakest",
    accessor: (r) => (r.weakest_lever ? LEVER_LABEL[r.weakest_lever] : ""),
    render: (r) => (r.weakest_lever ? LEVER_LABEL[r.weakest_lever] : <span className="text-slate-400">—</span>),
  },
];

const DEPT_COLUMNS: Column<DeptRow>[] = [
  { key: "department", header: "Department", accessor: (r) => r.department },
  { key: "people", header: "People", type: "number", align: "right", accessor: (r) => r.people, filterable: false },
  { key: "scored", header: "Briefs scored", type: "number", align: "right", accessor: (r) => r.scored, filterable: false },
  {
    key: "score",
    header: "Average brief",
    type: "number",
    align: "right",
    accessor: (r) => r.average_score,
    render: (r) => scoreCell(r.average_score),
    filterable: false,
  },
];

/** What the scores on this page rest on, when it isn't everything.
 *
 * Returns the sentences to show, or an empty list when the figures cover all
 * the collected work. Four things narrow coverage and they stack, so each gets
 * its own sentence rather than being squashed into one: a sample scope, a
 * backfill told to analyse fewer days than it collected, a run that stopped
 * because the Azure OpenAI deployment is out of quota, and briefs that were not
 * written in English. An average over a sample read as an average over the
 * organisation is the whole reason this exists.
 *
 * The language one goes last and says a later run will not pick those up,
 * because the other three all mean "not yet" and that one does not. */
function coverageSentences(c: AnalysisReport["coverage"]): string[] {
  const out: string[] = [];
  if (c.scope === "sample" && c.sample_per_week) {
    out.push(
      `Only some conversations are scored: the newest ${c.sample_per_week} from each person each week. Everything else is still collected and counted.`,
    );
  }
  if (c.analysis_backfill_days != null) {
    out.push(
      `Only the most recent ${c.analysis_backfill_days} ${c.analysis_backfill_days === 1 ? "day" : "days"} of collected history is scored. Older history is counted but not scored.`,
    );
  }
  if (c.awaiting > 0) {
    out.push(
      `In this selection, ${c.awaiting.toLocaleString()} ${c.awaiting === 1 ? "conversation awaits" : "conversations await"} analysis.`,
    );
  }
  const snapshot = lastRunBacklog(c.backlog, c.waiting_for_quota);
  if (snapshot) out.push(snapshot);
  if (c.not_validated > 0) {
    const one = c.not_validated === 1;
    const named = c.not_validated_languages.length > 0;
    out.push(
      `${c.not_validated.toLocaleString()} ${one ? "brief was" : "briefs were"} not given a Brief score because the scoring has only been checked in English` +
        (named
          ? ` — ${one ? "it was" : "they were"} written in ${joinWords(c.not_validated_languages)}.`
          : ` and ${one ? "it wasn't" : "they weren't"} written in it.`) +
        ` A later run won't score ${one ? "it" : "them"} either. ${one ? "It is" : "They are"} still counted everywhere else in the report.`,
    );
  }
  return out;
}

export default function PromptQualityPage() {
  const filters = useFilters();
  const [report, setReport] = useState<AnalysisReport | null>(null);
  const [loaded, setLoaded] = useState(false);
  const typeCols = useMemo(() => tallyColumns("Type of task", TASK_TYPE_LABEL), []);
  const fnCols = useMemo(() => tallyColumns("Business function", FUNCTION_LABEL), []);

  useEffect(() => {
    let active = true;
    (async () => {
      try {
        const r = await api<AnalysisReport>(`/metrics/analysis${metricsQuery(filters)}`);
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

  const hasData = (report?.analysed ?? 0) > 0;
  const weekly = (report?.weekly ?? []).map((w) => ({ ...w, label: fmtDate(w.week) }));
  // Null until the report arrives, and null afterwards if nothing in scope has
  // been scored — a fresh installation, or a filter that matches nobody. Every
  // sentence below that would have named a version drops it in that case rather
  // than inventing one.
  const framework = frameworkVersions(report);

  return (
    <div className="space-y-8">
      <div>
        <h1 className="text-2xl font-bold">Prompt quality</h1>
        <p className="mt-1 text-sm text-slate-500 dark:text-slate-400">
          How clearly people ask Copilot for things, and what kinds of work they ask for.
        </p>
      </div>

      {/* Mixed, not every-app: the brief scores, the levers and the
          classifications count a prompt from any Copilot app and narrow when
          the reader picks one, while the last three levers are only ever asked
          of a brief handed to Cowork, so part of this page is a Cowork figure
          whatever is picked. The bar says so in its own words rather than
          leaving the reader to notice. */}
      <FilterBar appScope="mixed" />

      {loaded && !hasData && (
        <div className="card p-10 text-center">
          <h2 className="mb-2 text-lg font-semibold text-slate-800 dark:text-slate-100">Nothing analysed yet</h2>
          <p className="mx-auto max-w-lg text-sm text-slate-500 dark:text-slate-400">
            Add your Azure OpenAI details in Settings. Each collection then sends new and changed
            conversations for a brief score and a classification — or use{" "}
            <strong>Run analysis</strong> in Settings to start now.
          </p>
        </div>
      )}

      {/* Always on, not only when something is missing. The figures below are
          an average over two kinds of prompt judged on different numbers of
          levers, and they carry a version that earlier numbers for the same
          thing do not share — neither fact is visible in a score out of 10, and
          a reader who assumes otherwise draws a trend across a break in the
          scale (``docs/specs/phase-7-every-app.md`` → Prompt quality). The
          amber card underneath is a different claim: this one says what the
          score means, that one says how much of the work has one yet. */}
      <div className="card p-5">
        <h2 className="text-sm font-semibold text-slate-700 dark:text-slate-200">
          What the Brief score means
        </h2>
        <p className="mt-1.5 text-sm text-slate-600 dark:text-slate-300">
          A prompt somebody typed into a chat app is judged on four things: the goal, the context,
          the sources to use and what a good answer looks like. A task handed to Cowork is judged on
          those four and three more — what to produce, what to stay away from, and how to know it is
          finished — because something is being handed over. Both come out of 10: the score is worked
          out from the levers that could apply, so a short question is never marked down for the
          three it was never asked for.
        </p>
        {/* Three sentences, because the report can honestly say three different
            things and only one of them is "version N". With rows scored under
            more than one version the averages above mix two scales, which is
            worse than a version a reader has to look up — so that case leads
            with the shape and the words "Mixed versions" rather than naming
            whichever version came last. With nothing scored at all there is no
            version to name: this card renders before the report arrives and on
            a fresh installation, which is exactly where the old constant used to
            print "version 1" over no figures whatsoever. */}
        <p className="mt-2 text-sm text-slate-600 dark:text-slate-300">
          {framework?.mixed && <span aria-hidden>◐ </span>}
          {framework == null
            ? "Each score is labelled with the version of the brief-quality framework that produced it. Nothing here has been scored yet, so there is no version to show."
            : framework.mixed
              ? `Mixed versions: the scores here come from brief-quality framework ${framework.phrase}. Scores from different versions are not comparable, so the averages below mix more than one scale and a trend breaks where the version changed.`
              : `Every score here comes from brief-quality framework ${framework.phrase}. Compare only scores calculated with this version. Read the trend as starting again when the version changes.`}{" "}
          <Link to="/about#methodology" className="text-brand-600 hover:underline dark:text-brand-400">
            How the score is worked out →
          </Link>
        </p>
      </div>

      {report && hasData && report.coverage && !report.coverage.complete && (
        <div className="card border-l-4 border-l-amber-500 p-5">
          <h2 className="text-sm font-semibold text-slate-700 dark:text-slate-200">
            ◐ What these scores cover
          </h2>
          {/* This selection's analysed-or-awaiting population, not the last
              run's organisation-wide backlog. Raw counts prevent tiny non-zero
              coverage being lost in the API's already-rounded percentage. */}
          {report.coverage.pct != null && report.coverage.awaiting > 0 && (
            <p className="mt-1 text-sm text-slate-600 dark:text-slate-300">
              {coveragePercent(report.coverage.analysed, report.coverage.awaiting)} of the conversations eligible for analysis in this selection have
              been analysed — {report.coverage.analysed.toLocaleString()} of{" "}
              {(report.coverage.analysed + report.coverage.awaiting).toLocaleString()}.
            </p>
          )}
          <ul className="mt-2 space-y-1 text-sm text-slate-500 dark:text-slate-400">
            {coverageSentences(report.coverage).map((s) => (
              <li key={s}>{s}</li>
            ))}
          </ul>
          <p className="mt-2 text-xs text-slate-400 dark:text-slate-500">
            Adoption figures elsewhere in the report are unaffected — collection
            counts every conversation either way. What gets scored is set under{" "}
            <Link to="/settings" className="underline">
              Settings → What gets analysed
            </Link>
            .
          </p>
        </div>
      )}

      {report && hasData && (
        <>
          <div className="grid gap-5 sm:grid-cols-2 lg:grid-cols-4">
            <KpiCard
              label="Average brief"
              info={
                <>
                  Average brief score out of 10 for the prompts people typed
                  {framework && `, from framework ${framework.phrase}`}
                  {framework?.mixed && " — scores from different versions are not comparable, so this average mixes more than one scale"}
                  . Azure OpenAI answers three yes/no checks about each lever and is
                  never asked for a number; each lever is rated 0 to 3 from those answers, and the score out of
                  10 is worked out from the levers that could apply — four for a chat prompt, seven for a Cowork
                  task — with the goal counting double.{" "}
                  <Link to="/about#methodology" className="text-brand-600 hover:underline dark:text-brand-400">
                    How the score is worked out →
                  </Link>
                </>
              }
              value={report.average_score != null ? `${num1(report.average_score)}/10` : "—"}
              // The version is dropped from the hint rather than replaced with a
              // dash when nothing has been scored: "framework version —" reads
              // as a fault, and with nothing scored the count beside it is zero,
              // which already says why.
              hint={`Across ${report.scored.toLocaleString()} typed brief${
                report.scored === 1 ? "" : "s"
              }${framework ? ` · ${framework.mixed ? "◐ Mixed — " : ""}framework ${framework.phrase}` : ""}`}
            />
            <KpiCard
              label="Strong briefs" info="Share of scored briefs that scored 8 or more, whichever Copilot app they were typed into. The hint shows the share that scored 5 or less."
              value={sharePct(report.strong_pct)}
              hint={`● Scored 8 or more · ○ ${sharePct(report.weak_pct)} scored 5 or less`}
            />
            <KpiCard
              label="Tasks completed"
              value={UNAVAILABLE}
              hint={UNAVAILABLE_HINT}
              info={unavailableNote("Task outcomes and completion rates")}
            />
            <KpiCard
              label="Conversations analysed" info="Conversations Azure OpenAI has scored or classified, from every Copilot app. Only one run per schedule is sent, and test activity is left out. Up to 300 are analysed per run."
              value={report.analysed.toLocaleString()}
              hint={
                report.pending
                  ? `◐ ${report.pending.toLocaleString()} waiting for the next run`
                  : "One run per schedule; test activity left out"
              }
            />
          </div>

          <div className="grid gap-6 lg:grid-cols-2">
            <ChartCard
              title="The seven levers"
              info={
                <>
                  Average score for each part of a good brief, across the briefs that could have had it. A quick
                  question needs no guardrails, so it isn&rsquo;t marked down for leaving them out, and the last
                  three are only ever asked of a task handed to Cowork. The lowest lever is where coaching helps
                  most.{framework && ` Framework ${framework.phrase}${framework.mixed ? ", so these averages mix more than one scale" : ""}.`}{" "}
                  <Link to="/about#methodology" className="text-brand-600 hover:underline dark:text-brand-400">
                    Where the seven levers come from →
                  </Link>
                </>
              }
              subtitle="Average across the briefs each one could apply to — the lowest is where coaching pays off most"
            >
              <div className="space-y-2.5">
                {report.levers.map((lv) => (
                  <div key={lv.lever}>
                    <LeverBar lever={lv.lever} value={lv.average} />
                    <div className="pl-[9.25rem] text-[11px] text-slate-400 dark:text-slate-500">
                      Needed in {sharePct(lv.needed_pct)} of briefs · weakest in {lv.weakest}
                    </div>
                  </div>
                ))}
              </div>
            </ChartCard>
            <ChartCard title="How Cowork tasks turned out" subtitle={UNAVAILABLE}>
              <p className="text-sm text-slate-500 dark:text-slate-400">
                {unavailableNote("Task outcomes and completion rates")}
              </p>
            </ChartCard>
          </div>

          <div className="grid gap-6 lg:grid-cols-2">
            <ChartCard title="Brief scores" info="How many briefs got each score from 1 to 10." subtitle="How many briefs scored each mark">
              <ResponsiveContainer width="100%" height={220}>
                <BarChart data={report.score_distribution} margin={{ left: -16, right: 8, top: 4 }}>
                  <CartesianGrid strokeDasharray="3 3" vertical={false} stroke="#e2e8f0" />
                  <XAxis dataKey="score" stroke="#94a3b8" fontSize={11} />
                  <YAxis allowDecimals={false} stroke="#94a3b8" fontSize={11} />
                  <Tooltip content={<ChartTooltip />} cursor={{ fill: "rgba(148,163,184,0.12)" }} />
                  <Bar dataKey="tasks" name="Briefs" fill={CHART_COLORS[0]} radius={[4, 4, 0, 0]} />
                </BarChart>
              </ResponsiveContainer>
            </ChartCard>
            <ChartCard title="Average brief by week" info="The average brief score each week, to show whether briefs are getting better." subtitle="Are briefs getting better?">
              {weekly.length < 2 ? (
                <p className="text-sm text-slate-500 dark:text-slate-400">
                  A trend appears once there are scored briefs in more than one week.
                </p>
              ) : (
                <ResponsiveContainer width="100%" height={220}>
                  <LineChart data={weekly} margin={{ left: -16, right: 8, top: 4 }}>
                    <CartesianGrid strokeDasharray="3 3" vertical={false} stroke="#e2e8f0" />
                    <XAxis dataKey="label" stroke="#94a3b8" fontSize={11} />
                    <YAxis domain={[0, 10]} stroke="#94a3b8" fontSize={11} />
                    <Tooltip content={<ChartTooltip />} />
                    <Line dataKey="average_score" name="Average brief" stroke={CHART_COLORS[0]} strokeWidth={2} dot />
                  </LineChart>
                </ResponsiveContainer>
              )}
            </ChartCard>
          </div>

          <div className="card overflow-hidden">
            <div className="border-b border-slate-100 px-5 py-4 dark:border-slate-700">
              <h3 className="text-sm font-semibold text-slate-700 dark:text-slate-200">People<InfoTip>Each person&rsquo;s average brief score across every Copilot app, how many of their briefs have been scored, and the lever they most need to work on.</InfoTip></h3>
              <p className="text-xs text-slate-400 dark:text-slate-500">
                Select a name for that person&rsquo;s coaching, or open{" "}
                <Link to="/people-coaching" className="underline">
                  People coaching
                </Link>{" "}
                to look anyone up.
              </p>
              <p className="mt-1 text-xs text-slate-400 dark:text-slate-500">{COMPLETION_NOTE}</p>
            </div>
            <DataTable
              rows={report.people}
              columns={PEOPLE_COLUMNS}
              getRowKey={(r) => r.user_id}
              initialSort={{ key: "scored", dir: "desc" }}
              rowClassName={() => "hover:bg-slate-50 dark:hover:bg-slate-700/40"}
            />
          </div>

          <div className="card flex flex-wrap items-center justify-between gap-4 p-5">
            <div>
              <h3 className="text-sm font-semibold text-slate-700 dark:text-slate-200">What people use Copilot for<InfoTip>Use cases by number of conversations, from Azure OpenAI's labels.</InfoTip></h3>
              <p className="text-xs text-slate-400 dark:text-slate-500">
                Use cases are grouped into one catalogue across people, with opportunities to deliver
                common work once.
              </p>
            </div>
            <div className="flex gap-2">
              <Link to="/use-cases" className="btn-secondary whitespace-nowrap">
                Use cases →
              </Link>
              <Link to="/opportunities" className="btn-primary whitespace-nowrap">
                Opportunities →
              </Link>
            </div>
          </div>

          <div className="grid gap-6 xl:grid-cols-2">
            <div className="card overflow-hidden">
              <div className="border-b border-slate-100 px-5 py-4 dark:border-slate-700">
                <h3 className="text-sm font-semibold text-slate-700 dark:text-slate-200">Types of task<InfoTip>Kinds of work, such as research, drafting or monitoring, as classified by Azure OpenAI.</InfoTip></h3>
                <p className="mt-1 text-xs text-slate-400 dark:text-slate-500">{COMPLETION_NOTE}</p>
              </div>
              <DataTable rows={report.task_types} columns={typeCols} getRowKey={(r) => r.key} initialSort={{ key: "tasks", dir: "desc" }} />
            </div>
            <div className="card overflow-hidden">
              <div className="border-b border-slate-100 px-5 py-4 dark:border-slate-700">
                <h3 className="text-sm font-semibold text-slate-700 dark:text-slate-200">Business functions<InfoTip>Which part of the business each conversation served, as classified by Azure OpenAI.</InfoTip></h3>
                <p className="mt-1 text-xs text-slate-400 dark:text-slate-500">{COMPLETION_NOTE}</p>
              </div>
              <DataTable rows={report.business_functions} columns={fnCols} getRowKey={(r) => r.key} initialSort={{ key: "tasks", dir: "desc" }} />
            </div>
          </div>

          <div className="card overflow-hidden">
            <div className="border-b border-slate-100 px-5 py-4 dark:border-slate-700">
              <h3 className="text-sm font-semibold text-slate-700 dark:text-slate-200">By department<InfoTip>Average brief score per Entra department, and how many people and briefs it is worked out from.</InfoTip></h3>
              <p className="mt-1 text-xs text-slate-400 dark:text-slate-500">{COMPLETION_NOTE}</p>
            </div>
            <DataTable rows={report.departments} columns={DEPT_COLUMNS} getRowKey={(r) => r.department} initialSort={{ key: "scored", dir: "desc" }} />
          </div>
        </>
      )}
    </div>
  );
}
