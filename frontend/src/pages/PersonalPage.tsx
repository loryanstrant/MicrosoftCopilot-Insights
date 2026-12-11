// The signed-in person's own Copilot activity.
//
// Everything here comes from /metrics/me/*, which derives the person from the
// token. There is deliberately no person picker and no user id in any URL: if
// the page could name a user, anyone could read anyone else's tasks by editing
// the address bar.
//
// Phase 7c widened the coaching on this page to every Copilot app and
// deliberately left the rest of it alone. The brief score, the levers and the
// tips now cover anything this person typed into any Copilot app; the task
// list, the schedules, the credits and what Cowork did with their files stay
// Cowork, because a schedule, a credit and a Purview audit record only exist
// there. That split is why there are two timelines rather than one: *Your tasks
// over time* answers "how much did I hand over to Cowork", *Your prompts over
// time* answers "how well did I ask, anywhere", and a single line averaging the
// two would answer neither — so each card says in its own words which question
// it is answering.
//
// It also means somebody who has only ever used Copilot Chat has coaching here
// and no tasks at all, so the page shows whichever of the two it has rather
// than treating "no Cowork tasks" as "nothing to show".
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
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
import InfoTip from "../components/InfoTip";
import { Link } from "react-router-dom";
import { api } from "../api/client";
import { fetchMyFrustration, type FrustrationReport } from "../api/frustration";
import type {
  CoachingFeedbackRow,
  DailyPoint,
  FindingRow,
  LimbKind,
  PersonalAnalysis,
  PersonalComparison,
  PersonalCosts,
  PersonalSummary,
  ScheduleRow,
  TaskRow,
  ToolsReport,
} from "../api/types";
import { FindingCard } from "./WastagePage";
import { ScheduleDrawer, scheduleColumns } from "./SchedulesPage";
import { useAuth } from "../auth/AuthContext";
import ActivityTimeline from "../components/ActivityTimeline";
import ChartCard from "../components/ChartCard";
import ChartTooltip from "../components/ChartTooltip";
import ChartLegend from "../components/ChartLegend";
import CoachingSources from "../components/CoachingSources";
import DataTable from "../components/DataTable";
import FrustrationCoaching from "../components/FrustrationCoaching";
import KpiCard from "../components/KpiCard";
import PageHelp, { HelpItem } from "../components/PageHelp";
import PageSections, { type PageSection } from "../components/PageSections";
import RestrictedText from "../components/RestrictedText";
import SourceNote from "../components/SourceNote";
import TaskDrawer from "../components/TaskDrawer";
import { HowYouCompare, LeverComparisonChart, UseCaseBoards } from "../components/Comparison";
import { CHART_COLORS, seriesFill } from "../components/chartTheme";
import { frameworkVersions, LEVER_HINT, LEVER_LABEL, LeverBar, ROUTE, ScoreTag } from "../lib/analysis";
import {
  creditUnitWord,
  fmtCredits,
  fmtDate,
  fmtMoney,
  joinWords,
  num1,
  sharePct,
} from "../lib/format";
import {
  legacyTipsWithheld,
  mayShowNotes,
  reportableFindings,
  UNAVAILABLE,
  UNAVAILABLE_HINT,
  unavailableNote,
  unverifiedTipsWithheld,
  wroteFromResponse,
} from "../lib/promptsOnly";
import { taskColumns } from "../lib/taskColumns";

/**
 * How one of this person's figures sits against the organisation's.
 *
 * Shape plus words, never colour alone. Neither direction is "good" for these
 * measures — more follow-ups can mean better steering or a weaker brief — so
 * the hint states the comparison and leaves the judgement to the coaching.
 */
function versus(mine: number | null, org: number | null, unit = ""): string | undefined {
  if (mine == null || org == null) return undefined;
  const delta = mine - org;
  const avg = `the organisation's ${org.toFixed(1)}${unit}`;
  if (Math.abs(delta) < 0.1 * Math.max(1, Math.abs(org))) return `◐ In line with ${avg}`;
  return delta > 0 ? `● Above ${avg}` : `○ Below ${avg}`;
}

/**
 * The methodology on About, from a tip that explains a score.
 *
 * Required by ``docs/brief-quality.md`` (lines 129-130): somebody told they
 * scored 6 out of 10 is entitled to read how 6 was arrived at and whose
 * published guidance it rests on, without having to go looking. The anchor is
 * the one ``AboutPage`` declares and scrolls itself to, so the link lands on
 * the section and not the top of a long page.
 */
function MethodologyLink() {
  return (
    <Link to="/about#methodology" className="text-brand-600 hover:underline dark:text-brand-500">
      About → Methodology
    </Link>
  );
}

/** What Cowork does for this person, from the audit log. Bars as text widths
 *  rather than a chart: it reads as a sentence, and it stays legible narrow. */
function YourTools({ report, id }: { report: ToolsReport; id: string }) {
  const top = report.groups.slice(0, 8);
  const max = Math.max(1, ...top.map((g) => g.tasks));
  const models = report.models.filter((m) => m.key).map((m) => m.label);
  return (
    <section id={id} aria-labelledby={`${id}-title`} className="card scroll-mt-20 p-5">
      <h2 id={`${id}-title`} className="text-lg font-semibold text-slate-900 dark:text-slate-100">
        What Cowork does for you<InfoTip>The tools, files and approvals in your tasks, from the Purview audit log.</InfoTip>
      </h2>
      <p className="mb-4 mt-0.5 text-sm text-slate-500 dark:text-slate-400">
        Across {report.coverage.enriched.toLocaleString()} of your tasks
        {models.length > 0 && <> · run by {models.join(", ")}</>}
        {report.files_created > 0 && <> · {report.files_created.toLocaleString()} files created</>}
      </p>
      <ul className="space-y-2">
        {top.map((g) => (
          <li key={g.group} className="grid grid-cols-[11rem_1fr_3rem] items-center gap-3 text-sm">
            <span className="truncate text-slate-600 dark:text-slate-300">{g.group}</span>
            <span className="h-2 rounded-full bg-slate-100 dark:bg-slate-700">
              <span
                className="block h-2 rounded-full bg-brand-500"
                style={{ width: `${(100 * g.tasks) / max}%` }}
              />
            </span>
            <span className="text-right tabular-nums text-slate-500 dark:text-slate-400">
              {g.tasks}
            </span>
          </li>
        ))}
      </ul>
    </section>
  );
}

/** A page section's heading: large on Your coaching, small inside a drawer. */
function SectionHeading({
  id,
  title,
  info,
  subtitle,
  large,
}: {
  id?: string;
  title: string;
  /** Takes markup, not only text, so a tip that explains a score can link to
   *  the methodology behind it rather than only describe it. */
  info?: React.ReactNode;
  subtitle?: React.ReactNode;
  large: boolean;
}) {
  return (
    <div>
      {large ? (
        <h2 id={id ? `${id}-title` : undefined} className="text-lg font-semibold text-slate-900 dark:text-slate-100">
          {title}
          {info && <InfoTip label={`About ${title}`}>{info}</InfoTip>}
        </h2>
      ) : (
        <h3 className="text-sm font-semibold text-slate-700 dark:text-slate-200">
          {title}
          {info && <InfoTip label={`About ${title}`}>{info}</InfoTip>}
        </h3>
      )}
      {subtitle && (
        <p className={large ? "mt-0.5 text-sm text-slate-500 dark:text-slate-400" : "text-xs text-slate-400 dark:text-slate-500"}>
          {subtitle}
        </p>
      )}
    </div>
  );
}

/** "Was this tip useful?" under one tip.
 *
 *  Shape plus word, never colour alone: the chosen answer is ● and the other ○,
 *  so it reads the same to someone who cannot tell the two pills apart by
 *  colour. The answer can be changed, and says plainly what it is for — the
 *  product may not use coaching to measure anybody
 *  (``docs/implementation/07-privacy-and-data.md``), so the control that
 *  collects an opinion has to say so where the opinion is given. */
function TipFeedback({
  answer,
  onAnswer,
  failed,
}: {
  answer: boolean | undefined;
  onAnswer: (useful: boolean) => void;
  failed: boolean;
}) {
  const pill = (useful: boolean, text: string) => {
    const chosen = answer === useful;
    return (
      <button
        type="button"
        aria-pressed={chosen}
        onClick={() => onAnswer(useful)}
        className={`rounded-full border px-2.5 py-0.5 text-xs font-semibold transition-colors ${
          chosen
            ? "border-brand-600 bg-brand-50 text-brand-700 dark:border-brand-500 dark:bg-brand-900/30 dark:text-brand-300"
            : "border-slate-300 text-slate-600 hover:bg-slate-50 dark:border-slate-600 dark:text-slate-300 dark:hover:bg-slate-700"
        }`}
      >
        <span aria-hidden>{chosen ? "● " : "○ "}</span>
        {text}
      </button>
    );
  };
  return (
    <div className="mt-2.5 flex flex-wrap items-center gap-2 border-t border-slate-100 pt-2.5 dark:border-slate-700">
      <span className="text-xs font-semibold text-slate-600 dark:text-slate-300">
        Was this tip useful?
      </span>
      {pill(true, "Yes")}
      {pill(false, "No")}
      <span className="text-xs text-slate-500 dark:text-slate-400">
        {failed
          ? "○ That didn't save. Try again."
          : answer === undefined
            ? "Used to check the coaching. Never used to measure anyone."
            : "Thanks — you can change this any time."}
      </span>
    </div>
  );
}

/** One tip per recent typed task, with a stronger way to brief it.
 *
 *  The feedback control appears only when a handler is passed, and only the
 *  person's own page passes one. That is deliberate structure rather than a
 *  flag: someone reading another person's coaching on the People coaching page
 *  cannot be shown a control they could never have an opinion in, and the
 *  server would refuse the write anyway. */
function CoachingTips({
  a,
  onOpenTask,
  feedback,
  onAnswer,
  failedId,
}: {
  a: PersonalAnalysis;
  onOpenTask: (id: string) => void;
  /** This person's own previous answers, by conversation. */
  feedback?: Record<string, boolean>;
  /** Set only on your own coaching. */
  onAnswer?: (conversationId: string, useful: boolean) => void;
  /** The one answer that failed to save, if any. */
  failedId?: string | null;
}) {
  const written = a.recent.filter((r) => r.coaching_tip || r.coaching_tip_withheld);
  // A tip is shown only on a row that proves the prompt was all the model had.
  // A row naming Copilot's answer may be describing or quoting it; a row that
  // records nothing proves nothing, and this build does not guess in the
  // direction of showing it (`lib/promptsOnly.ts`). The score beside each tip
  // is unaffected and so is every figure above: a score rates the brief the
  // person typed.
  const tips = written.filter((r) => mayShowNotes(r));
  // Counted apart, because the two reasons are two different sentences and
  // neither may be told in the other's words.
  const fromResponse = written.filter((r) => wroteFromResponse(r)).length;
  const unverified = written.length - tips.length - fromResponse;
  // Someone else's coaching, read through the organisation endpoint, has the
  // task titles withheld unless the reader holds the prompt reader role. A
  // person's own coaching comes from /metrics/me, which withholds nothing: the
  // flag is absent there, so nobody is ever locked out of their own words.
  const hidden = a.text_hidden ?? false;
  return (
    <>
      <ul className="space-y-3">
        {tips.slice(0, 5).map((r) => (
          <li key={r.conversation_id} className="rounded-lg border border-slate-200 p-3 dark:border-slate-700">
            <div className="flex flex-wrap items-baseline justify-between gap-x-4 gap-y-1">
              <button
                type="button"
                onClick={() => onOpenTask(r.conversation_id)}
                className="min-w-0 max-w-full truncate text-left text-sm font-medium text-slate-800 hover:text-brand-600 hover:underline dark:text-slate-100 dark:hover:text-brand-400"
                title={r.title ?? undefined}
              >
                {r.use_case ||
                  (hidden && !r.title ? (
                    <RestrictedText
                      variant="inline"
                      prompts={r.prompt_count}
                      words={r.word_count}
                    />
                  ) : (
                    r.title || "Task"
                  ))}
              </button>
              <span className="flex shrink-0 items-center gap-3 text-xs">
                <span className="text-slate-400">{fmtDate(r.started_at)}</span>
                <ScoreTag score={r.score} />
              </span>
            </div>
            <p className="mt-1.5 text-sm text-slate-600 dark:text-slate-300">{r.coaching_tip}</p>
            {r.better_prompt && (
              <details className="mt-1.5 text-sm">
                <summary className="cursor-pointer text-brand-600 dark:text-brand-400">A stronger way to brief it</summary>
                <div className="mt-2 whitespace-pre-wrap rounded-lg bg-slate-50 p-3 text-slate-700 dark:bg-slate-900/40 dark:text-slate-200">
                  {r.better_prompt}
                </div>
              </details>
            )}
            {onAnswer && (
              <TipFeedback
                answer={feedback?.[r.conversation_id]}
                onAnswer={(useful) => onAnswer(r.conversation_id, useful)}
                failed={failedId === r.conversation_id}
              />
            )}
          </li>
        ))}
      </ul>
      {/* Counted under the list rather than left as a shorter list. A reader
          who knows roughly how many briefs they typed is owed the reason some
          of their tips are missing — and owed the right reason, which is why
          these are two notes and not one with a vaguer sentence in it. */}
      {fromResponse > 0 && (
        <p className="mt-3 rounded-lg border border-dashed border-slate-300 p-3 text-xs text-slate-500 dark:border-slate-600 dark:text-slate-400">
          <span aria-hidden>◐ </span>
          {legacyTipsWithheld(fromResponse)}
        </p>
      )}
      {unverified > 0 && (
        <p className="mt-3 rounded-lg border border-dashed border-slate-300 p-3 text-xs text-slate-500 dark:border-slate-600 dark:text-slate-400">
          <span aria-hidden>◐ </span>
          {unverifiedTipsWithheld(unverified)}
        </p>
      )}
      {/* Said once under the list rather than left as a gap. Each tip used to
          carry how the task turned out beside its score, and a reader who has
          seen that tag is owed the reason it has gone — rather than being left
          to read its absence as "nothing went wrong". */}
      <p className="mt-3 text-xs text-slate-400 dark:text-slate-500">
        {unavailableNote("Task outcomes and response counts")}
      </p>
      <CoachingSources />
    </>
  );
}

/** This person's use cases, and whether others do the same work. */
function UseCaseList({ a, first }: { a: PersonalAnalysis; first?: string }) {
  return (
    <ul className="grid gap-2 md:grid-cols-2">
      {(a.shared_use_cases ?? []).slice(0, 8).map((u) => (
        <li key={u.use_case_id} className="rounded-lg border border-slate-200 p-3 text-sm dark:border-slate-700">
          <div className="flex items-baseline justify-between gap-3">
            <span className="font-medium text-slate-800 dark:text-slate-100">{u.name}</span>
            <span className="shrink-0 text-xs text-slate-400">
              {u.my_tasks ? `${u.my_tasks} typed` : ""}
              {u.my_tasks && u.my_runs ? " · " : ""}
              {u.my_runs ? `${u.my_runs} scheduled runs` : ""}
            </span>
          </div>
          <div className="mt-1 text-xs text-slate-500 dark:text-slate-400">
            {u.others > 0
              ? `◆ ${u.others} other ${u.others === 1 ? "person does" : "people do"} this too`
              : "○ Nobody else does this yet"}
          </div>
          {u.planned && u.headline && (
            <div className="mt-1 text-xs text-brand-700 dark:text-brand-300">
              {first ? "The organisation" : "Your organisation"} is looking at:{" "}
              {u.headline}
              {u.route ? ` (${ROUTE[u.route].label})` : ""}
            </div>
          )}
        </li>
      ))}
    </ul>
  );
}

/** How this person briefs Copilot: score, levers against the organisation and
 *  the one lever to work on.
 *
 *  Covers every Copilot app since phase 7c, which is why the heading says
 *  Copilot and not Cowork: a question somebody typed into Copilot Chat is a
 *  brief they wrote and can be coached on. Code — never the judge — fixes which
 *  levers a brief could have had, four for chat and seven for a Cowork task,
 *  and the score is spread over the ones that applied, which is the only reason
 *  the two sit on one axis (``docs/brief-quality.md``). That has to be said on
 *  screen rather than left in the docs: a reader who has been told there are
 *  seven levers and counts four bars will otherwise conclude the other three
 *  are broken, or that they were marked down for them.
 *
 *  On Your coaching (``id`` set) it is one section among several and the latest
 *  coaching and use cases have their own. On the People coaching page (``name``
 *  set) it carries all three, as one card. */
export function YourCoaching({
  a,
  onOpenTask,
  name,
  comparison,
  id,
}: {
  a: PersonalAnalysis;
  onOpenTask: (id: string) => void;
  /** You vs your team vs your organisation; without it the levers show the org marker only. */
  comparison?: PersonalComparison | null;
  /** Set when someone else is looking at this person's coaching. */
  name?: string;
  /** Section anchor on Your coaching; the tips and use cases are then separate sections. */
  id?: string;
}) {
  const first = name?.split(' ')[0];
  const onPage = !!id;
  if (a.scored === 0) {
    // Three different reasons there is no coaching, and they are not
    // interchangeable. "Not yet" resolves on the next run; "no typed brief"
    // resolves when they type one; a brief held back for its language resolves
    // only when the Brief score framework is checked in that language, so
    // saying "appears once you've typed a brief" to someone who has typed
    // several would be both false and a dead end. The held-back one is tested
    // first because it is the one the other two would get wrong.
    const held = a.not_validated > 0;
    const one = a.not_validated === 1;
    const named = joinWords(a.not_validated_languages ?? []);
    return (
      <section id={id} className="card scroll-mt-20 p-5">
        {onPage && <SectionHeading id={id} title="How you brief Copilot" large />}
        <div className={`rounded-xl border border-dashed border-slate-300 p-5 text-sm text-slate-500 dark:border-slate-600 dark:text-slate-400 ${onPage ? "mt-4" : ""}`}>
          <span aria-hidden>{held ? "◐ " : "○ "}</span>
          {held
            ? `${first ? `${first} has` : "You've"} typed ${a.not_validated.toLocaleString()} ${one ? "brief" : "briefs"}, but ${one ? "it has" : "they have"} no Brief score: the scoring has only been checked in English${
                named ? `, and ${one ? "it was" : "they were"} written in ${named}` : ""
              }. A later run won't score ${one ? "it" : "them"} either. ${one ? "It is" : "They are"} still counted everywhere else.`
            : a.pending > 0
              ? `${first ? `${first}'s` : "Your"} briefs haven't been analysed yet. Coaching appears here after the next collection.`
              : `Coaching appears here once ${first ? `${first} has` : "you've"} typed a prompt into Copilot — scheduled Cowork runs aren't scored, because Cowork wrote those briefs.`}
        </div>
      </section>
    );
  }
  const tips = a.recent.filter((r) => r.coaching_tip || r.coaching_tip_withheld);
  // Measured off the rows that scored *this* person's briefs, never stated here:
  // the endpoint reports the version its own figures came from (``api/metrics.py``
  // → ``personal_analysis``). This was a constant in this file with the data as a
  // preference over it, which had the fallback winning on exactly the installation
  // where it was wrong — one that had moved on a version. Null now means nothing
  // of theirs has been scored, and the sentence is dropped rather than filled in.
  const framework = frameworkVersions(a);
  return (
    <section id={id} aria-labelledby={id ? `${id}-title` : undefined} className="card scroll-mt-20 space-y-6 p-5">
      <SectionHeading
        id={id}
        large={onPage}
        title={first ? `How ${first} briefs Copilot` : "How you brief Copilot"}
        info={
          onPage ? (
            <>
              Azure OpenAI rates each prompt you type, lever by lever, out of 3 each. Your score out
              of 10 is worked out in code from the levers that prompt could have had, with the goal
              counting double, so nothing counts against you that you were never asked for.
              Scheduled Cowork runs aren&rsquo;t scored: Cowork wrote those briefs, not you. How the
              score is calculated, and the published guidance behind it, are on <MethodologyLink />.
            </>
          ) : undefined
        }
        subtitle={
          <>
            From {a.scored} brief{a.scored === 1 ? "" : "s"} {first ? `${first} typed` : "you typed"} in any Copilot app — a
            prompt typed into chat is judged on four levers, work handed to Cowork on seven, and each
            score is spread over the levers that applied.{" "}
            {comparison
              ? `Each lever is shown beside ${first ? "their" : "your"} team and the organisation.`
              : "The line on each bar is the organisation\u2019s average."}
          </>
        }
      />
      <div className="grid gap-6 lg:grid-cols-[16rem_1fr]">
        <div className="space-y-4">
          <div>
            <div className="text-xs font-medium uppercase tracking-wide text-slate-400">
              {first ? "Brief score" : "Your brief score"}
              <InfoTip label="About the brief score">
                The average of every prompt {first ? "they have" : "you have"} typed that was scored,
                out of 10. It is worked out in code, not by the model: each lever is rated 0 to 3 and
                the score is spread over the levers that prompt could have had, with the goal
                counting double. How that is calculated, and the published guidance behind it, are
                on <MethodologyLink />.
              </InfoTip>
            </div>
            <div className="mt-1 text-3xl font-bold text-slate-900 dark:text-slate-100">
              {a.average_score != null ? num1(a.average_score) : "—"}
              <span className="text-base font-normal text-slate-400">/10</span>
            </div>
            <div className="text-sm text-slate-500 dark:text-slate-400">
              {versus(a.average_score, comparison ? (comparison.organisation?.average_score ?? null) : a.org_average_score)}
            </div>
            {/* Stated once, under the score, rather than repeated on every figure
                — so when the rows in it were scored under more than one version
                this is also the only place that can say so, and it leads with the
                shape and the word "Mixed" instead of naming the latest version
                over an average that spans both scales. */}
            <p className="mt-1.5 text-xs text-slate-400 dark:text-slate-500">
              {framework?.mixed && <span aria-hidden>◐ </span>}
              {framework == null
                ? "Compare only scores calculated with the same brief framework version."
                : framework.mixed
                  ? `Mixed: scored on brief framework ${framework.phrase}, so these figures average more than one scale. Scores from different versions are not directly comparable.`
                  : `Scored on brief framework ${framework.phrase}. Compare these figures only with scores calculated with the same version.`}
            </p>
          </div>
          <p className="text-xs text-slate-400 dark:text-slate-500">
            Existing Brief scores are kept. Written advice is shown only when Copilot answers
            were excluded; earlier briefs are not automatically reassessed.
          </p>
          <div>
            {/* The label stays where it was, with the words "Not available" in
                place of the share and no comparison line under it. Whether a
                task finished with a result was read from Cowork's answer, which
                is no longer reported, so there is no figure of this person's and
                none of the organisation's to set beside it — and a 0%, or their
                own share against a blank, would each be a measurement somebody
                would act on. */}
            <div className="text-xs font-medium uppercase tracking-wide text-slate-400">
              Cowork tasks completed
              <InfoTip label="About Cowork tasks completed">
                {unavailableNote("Task outcomes and completion rates")}
              </InfoTip>
            </div>
            <div className="mt-1 text-xl font-semibold text-slate-900 dark:text-slate-100">{UNAVAILABLE}</div>
            <div className="text-sm text-slate-500 dark:text-slate-400">{UNAVAILABLE_HINT}</div>
          </div>
          {a.focus_lever && (
            <div className="rounded-lg bg-brand-50 p-3 text-sm dark:bg-brand-900/20">
              <div className="font-semibold text-brand-700 dark:text-brand-300">Work on: {LEVER_LABEL[a.focus_lever]}</div>
              <div className="text-slate-600 dark:text-slate-300">{LEVER_HINT[a.focus_lever]}.</div>
            </div>
          )}
        </div>
        {/* The levers get a heading of their own now that the four/seven split
            is live. The criterion asks for a tip on *The seven levers* that
            links to the methodology, and until now the chart sat under the
            section heading with nothing of its own to hang one on. */}
        <div className="min-w-0 space-y-2">
          <h3 className="text-sm font-semibold text-slate-700 dark:text-slate-200">
            The seven levers
            <InfoTip label="About the seven levers">
              Each prompt is rated on these levers, 0 to 3 each. Code decides which of them a prompt
              could have had: all seven for work handed over to Cowork, and the first four — goal,
              context, sources and expectations — for a prompt typed into chat, because nothing is
              being handed over, so there is no file to produce, no boundary to set and no finish
              line to describe. The score is then spread over the levers that applied. The full
              method is on <MethodologyLink />.
            </InfoTip>
          </h3>
          {comparison ? (
            <LeverComparisonChart c={comparison} focus={a.focus_lever} self={!name} />
          ) : (
            <div className="space-y-2">
              {a.levers.map((lv) => (
                <LeverBar key={lv.lever} lever={lv.lever} value={lv.average} compare={lv.org_average} weakest={lv.lever === a.focus_lever} />
              ))}
              <p className="pt-1 text-xs text-slate-400 dark:text-slate-500">
                Averages cover only the briefs that needed each lever — a quick question needs no guardrails, so it isn&rsquo;t marked
                down for having none.
              </p>
            </div>
          )}
          <p className="text-xs text-slate-400 dark:text-slate-500">
            A prompt typed into chat is judged on the first four levers only. The last three belong
            to work handed over to Cowork, so a chat prompt has no rating on them and is never
            marked down for it.
          </p>
        </div>
      </div>
      {!onPage && tips.length > 0 && (
        <div className="space-y-3 border-t border-slate-100 pt-5 dark:border-slate-700">
          <SectionHeading
            large={false}
            title={first ? "Latest coaching" : "Your latest coaching"}
            info="One tip for each recent prompt they typed, from Azure OpenAI, with a stronger way to word it next time."
          />
          <CoachingTips a={a} onOpenTask={onOpenTask} />
        </div>
      )}
      {!onPage && a.shared_use_cases && a.shared_use_cases.length > 0 && (
        <div className="space-y-3 border-t border-slate-100 pt-5 dark:border-slate-700">
          <SectionHeading
            large={false}
            title={first ? `What ${first} uses Copilot for` : "What you use Copilot for"}
            info="Their use cases, and how many other people do the same kind of work."
          />
          <UseCaseList a={a} first={first} />
        </div>
      )}
    </section>
  );
}

/** Your latest coaching, as its own section on Your coaching.
 *
 *  The one place that passes an answer handler down, because it is the one
 *  place showing the signed-in person their own coaching. */
function LatestCoaching({
  a,
  onOpenTask,
  id,
  feedback,
  onAnswer,
  failedId,
}: {
  a: PersonalAnalysis;
  onOpenTask: (id: string) => void;
  id: string;
  feedback: Record<string, boolean>;
  onAnswer: (conversationId: string, useful: boolean) => void;
  failedId: string | null;
}) {
  return (
    <section id={id} aria-labelledby={`${id}-title`} className="card scroll-mt-20 space-y-4 p-5">
      <SectionHeading
        id={id}
        large
        title="Your latest coaching"
        info="One tip for each of the prompts you typed most recently, in any Copilot app, from Azure OpenAI — with a stronger way to word it next time."
        subtitle="A tip for each of your recent briefs. Open “A stronger way to brief it” for a rewritten version to reuse."
      />
      <CoachingTips
        a={a}
        onOpenTask={onOpenTask}
        feedback={feedback}
        onAnswer={onAnswer}
        failedId={failedId}
      />
    </section>
  );
}

/** Which limit would stop this person spending more credits first, in words —
 *  "you have 400 left" means something different depending on whose cap that
 *  is (docs/specs/phase-8-cost-and-value.md, 8c.4). */
const BINDS_LABEL: Record<LimbKind, string> = {
  personal: "personal limit",
  policy: "policy limit",
  pool: "credit pool",
};

/** This person's estimated credits, beside the organisation's per person, and
 *  what they have left this month. Hidden until a credits export covers their
 *  tasks. */
function YourCredits({ c, id }: { c: PersonalCosts; id: string }) {
  if (!c.tasks) return null;
  const price = c.price;
  const remaining = c.remaining;
  // The binding limb carries `inferred` when its cap came from an all-users
  // policy rather than this person's own group — Microsoft doesn't report
  // that figure directly, so it has to be flagged rather than stated as fact
  // (8c.5).
  const bindingLimb = remaining.limbs.find((l) => l.kind === remaining.binds);
  const bindsText = remaining.binds
    ? `${BINDS_LABEL[remaining.binds]}${bindingLimb?.inferred ? " (inferred)" : ""}`
    : "no limit set";
  return (
    <section id={id} aria-labelledby={`${id}-title`} className="card scroll-mt-20 space-y-4 p-5">
      <SectionHeading
        id={id}
        large
        title="What your Cowork use costs"
        info="Your Copilot Credits are read from Microsoft's own billing. Microsoft bills them per person per day, so a per-task figure is an estimate: your credits for a day, shared equally between the tasks you started that day. What you have left is an estimate too."
        subtitle="Read from Microsoft's own billing — your credits for a day, shared equally between that day's tasks."
      />
      <div className="grid gap-4 sm:grid-cols-4">
        <div>
          <div className="text-xs font-medium uppercase tracking-wide text-slate-400">Credits</div>
          <div className="mt-1 text-2xl font-bold text-slate-900 dark:text-slate-100">{fmtCredits(c.credits)}</div>
          <div className="text-sm text-slate-500 dark:text-slate-400">
            {c.cost != null ? `≈ ${fmtMoney(c.cost, price.currency)} · ` : ""}
            {versus(c.credits, c.org_credits_per_person) ?? ""}
          </div>
        </div>
        <div>
          <div className="text-xs font-medium uppercase tracking-wide text-slate-400">Per task</div>
          <div className="mt-1 text-2xl font-bold text-slate-900 dark:text-slate-100">{fmtCredits(c.credits_per_task)}</div>
          <div className="text-sm text-slate-500 dark:text-slate-400">{versus(c.credits_per_task, c.org_credits_per_task)}</div>
        </div>
        {/* The tile keeps its place in the row of four, with the words in place
            of the figure. Whether a run found anything was read from Cowork's
            answer, so there is no longer any way to tell credits spent on runs
            that found nothing from credits spent on runs that found plenty —
            and "● None wasted" would be the one reading of that nobody is
            entitled to. */}
        <div>
          <div className="text-xs font-medium uppercase tracking-wide text-slate-400">
            On runs that found nothing
            <InfoTip label="About credits on runs that found nothing">
              {unavailableNote("Credits spent on runs that found nothing, and empty-run counts")}
            </InfoTip>
          </div>
          <div className="mt-1 text-2xl font-bold text-slate-900 dark:text-slate-100">{UNAVAILABLE}</div>
          <div className="text-sm text-slate-500 dark:text-slate-400">{UNAVAILABLE_HINT}</div>
        </div>
        <div>
          <div className="text-xs font-medium uppercase tracking-wide text-slate-400">Credits left (estimate)</div>
          <div className="mt-1 text-2xl font-bold text-slate-900 dark:text-slate-100">
            {remaining.credits != null
              ? `${fmtCredits(remaining.credits)} ${creditUnitWord(remaining.unit)}`
              : "—"}
          </div>
          <div className="text-sm text-slate-500 dark:text-slate-400">{bindsText}</div>
        </div>
      </div>
      {c.use_cases.length > 0 && (
        <div className="text-sm text-slate-600 dark:text-slate-300">
          <span className="font-medium">Where they went: </span>
          {c.use_cases.slice(0, 5).map((u) => `${u.name} ${fmtCredits(u.credits)}`).join(" · ")}
        </div>
      )}
      {/* Real caveats — Microsoft hasn't finished reporting today, two
          policies both apply, limits in different units — and never dropped. */}
      {(remaining.detail || remaining.notes.length > 0) && (
        <div className="space-y-2">
          {remaining.detail && <SourceNote tone="estimate">{remaining.detail}</SourceNote>}
          {remaining.notes.map((note, i) => (
            <SourceNote key={i} tone="estimate">
              {note}
            </SourceNote>
          ))}
        </div>
      )}
      {/* The preview-API warning belongs on every screen that shows a credits
          figure, this section included. */}
      <SourceNote tone="preview">{c.credits_source.note}</SourceNote>
    </section>
  );
}

/** How many of your prompts were scored each week, and how well they read.
 *
 *  Deliberately a second card beside *Your tasks over time* rather than another
 *  series on that one. They count different things over different scopes — that
 *  card is Cowork tasks per day, this one is scored prompts per week across
 *  every Copilot app — and a reader who met them on one axis would fairly read
 *  the gap between the two lines as prompts that had gone missing, when it is
 *  really chat on one and Cowork on the other. So each card says in its own
 *  subtitle which question it answers.
 *
 *  Weekly rather than daily because the score is the point here: one person's
 *  daily average swings on a single prompt, and a line that lurches between 3
 *  and 9 overnight reads as a broken measure rather than as a small sample.
 *  Counts and score share one chart because the count is what makes the score
 *  worth trusting — a 9 over two prompts is not the same claim as a 9 over
 *  thirty, and separating them hides that. */
function PromptsOverTime({ a, id }: { a: PersonalAnalysis; id: string }) {
  const weekly = (a.weekly ?? []).map((w) => ({ ...w, label: fmtDate(w.week) }));
  // This card renders for somebody with nothing scored at all — the chart falls
  // back to its own "nothing scored yet" line — so the footnote below has to
  // read correctly with no version to name.
  const framework = frameworkVersions(a);
  return (
    <ChartCard
      id={id}
      size="section"
      title="Your prompts over time"
      info={
        <>
          Every prompt you typed into any Copilot app — a question in chat as much as a task you
          handed to Cowork — counted by the week it was sent, with the average brief score for that
          week on the line. This is about how you ask;{" "}
          <span className="font-medium">Your tasks over time</span> beside it is about how much you
          hand over to Cowork.
        </>
      }
      subtitle="Prompts you typed into any Copilot app, by week, with the average brief score for each week"
    >
      {weekly.length === 0 ? (
        <p className="text-sm text-slate-500 dark:text-slate-400">
          No prompts of yours have been scored yet. This fills in once the prompts you have typed
          have been analysed, usually after the next collection.
        </p>
      ) : (
        <ResponsiveContainer width="100%" height={240}>
          <ComposedChart data={weekly} margin={{ left: -16, right: 8, top: 4 }}>
            <CartesianGrid strokeDasharray="3 3" vertical={false} stroke="#e2e8f0" />
            <XAxis dataKey="label" stroke="#94a3b8" fontSize={11} />
            <YAxis yAxisId="prompts" allowDecimals={false} stroke="#94a3b8" fontSize={11} />
            <YAxis
              yAxisId="score"
              orientation="right"
              domain={[0, 10]}
              ticks={[0, 2, 4, 6, 8, 10]}
              stroke="#94a3b8"
              fontSize={11}
            />
            <Tooltip content={<ChartTooltip lines={["average_score"]} />} />
            <Legend content={<ChartLegend items={[{name:"Prompts scored",fill:seriesFill(0,2)},{name:"Average brief score",fill:CHART_COLORS[7],line:true,dashed:true}]} />} />
            <Bar yAxisId="prompts" dataKey="tasks" name="Prompts scored" fill={seriesFill(0,2)} radius={[4, 4, 0, 0]} />
            <Line yAxisId="score" dataKey="average_score" name="Average brief score" stroke={CHART_COLORS[7]} style={{ filter: "drop-shadow(0 0 1px white)" }} strokeWidth={2} strokeDasharray="5 3" dot />
          </ComposedChart>
        </ResponsiveContainer>
      )}
      <p className="mt-2 text-xs text-slate-400 dark:text-slate-500">
        {/* The shape travels with the word it marks, never on its own: put it at
            the head of the paragraph and it reads as "◐ Weeks start on Monday",
            which flags the date convention rather than the mixed scale. */}
        Weeks start on Monday.{" "}
        {framework == null ? (
          "Scores from different brief framework versions are not directly comparable."
        ) : framework.mixed ? (
          <>
            <span aria-hidden>◐ </span>
            {`Mixed: the weeks here were scored on brief framework ${framework.phrase}, so the line crosses a change of scale and breaks where the version changed.`}
          </>
        ) : (
          `Scored on brief framework ${framework.phrase}. Compare these weeks only with weeks scored on the same version.`
        )}{" "}
        Only prompts that were scored are counted, so a week whose prompts were all held back —
        scoring has only been checked in English — shows nothing here.
      </p>
    </ChartCard>
  );
}

/** Rows of "Your tasks" shown before "Show all". */
const TASKS_COLLAPSED = 8;

export default function PersonalPage() {
  const { eventTime: { fmtDateTime, fmtDayTime } } = useAuth();
  const [summary, setSummary] = useState<PersonalSummary | null>(null);
  const [analysis, setAnalysis] = useState<PersonalAnalysis | null>(null);
  const [frustration, setFrustration] = useState<FrustrationReport | null>(null);
  // Still asking / answered / failed, as one value rather than two booleans.
  // The page's own "nothing to show" message has to be able to tell "we are
  // still asking" apart from "we asked and there is nothing", and a pair of
  // flags reads the same in both cases — which is how a person with findings
  // and no Cowork tasks came to be told we could not find any of their prompts
  // for the moment this request was in flight.
  const [frustrationState, setFrustrationState] = useState<"loading" | "ready" | "failed">(
    "loading",
  );
  const [frustrationTry, setFrustrationTry] = useState(0);
  const [comparison, setComparison] = useState<PersonalComparison | null>(null);
  const [costs, setCosts] = useState<PersonalCosts | null>(null);
  const [tasks, setTasks] = useState<TaskRow[]>([]);
  const [daily, setDaily] = useState<DailyPoint[]>([]);
  const [tools, setTools] = useState<ToolsReport | null>(null);
  const [schedules, setSchedules] = useState<ScheduleRow[]>([]);
  const [findings, setFindings] = useState<FindingRow[]>([]);
  const [schedule, setSchedule] = useState<string | null>(null);
  const scheduleCols = useMemo(() => scheduleColumns(false), []);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [selected, setSelected] = useState<string | null>(null);
  const [help, setHelp] = useState(false);
  // Your own "was this tip useful?" answers, by task, and the one that failed
  // to save if the last attempt didn't reach the server.
  const [feedback, setFeedback] = useState<Record<string, boolean>>({});
  const [feedbackFailed, setFeedbackFailed] = useState<string | null>(null);
  const goTo = useCallback((id: string) => {
    setHelp(false);
    requestAnimationFrame(() => document.getElementById(id)?.scrollIntoView({ behavior: "smooth", block: "start" }));
  }, []);
  // One queue per tip, so a quick Yes-then-No sends the second answer only
  // after the first has landed. Two requests in flight at once can arrive in
  // either order, and the screen would then disagree with what was stored.
  const saving = useRef<Record<string, Promise<unknown>>>({});

  // Shown straight away and reverted if the save fails: answering a tip is a
  // small opinion, and waiting for a round trip to acknowledge it makes the
  // control feel broken on a slow connection.
  const answerTip = useCallback(async (conversationId: string, useful: boolean) => {
    const before = feedback[conversationId];
    setFeedback((f) => ({ ...f, [conversationId]: useful }));
    // Only this tip's own warning is cleared: answering a second tip must not
    // wipe the "that didn't save" line off a first one that really didn't.
    setFeedbackFailed((id) => (id === conversationId ? null : id));
    const queued = (saving.current[conversationId] ?? Promise.resolve()).then(() =>
      api(`/metrics/me/tasks/${encodeURIComponent(conversationId)}/coaching-feedback`, {
        method: "PUT",
        body: JSON.stringify({ useful }),
      }),
    );
    saving.current[conversationId] = queued.catch(() => undefined);
    try {
      await queued;
    } catch {
      setFeedback((f) => {
        const next = { ...f };
        if (before === undefined) delete next[conversationId];
        else next[conversationId] = before;
        return next;
      });
      setFeedbackFailed(conversationId);
    }
  }, [feedback]);

  // The page is long, so the task list opens on the latest few.
  const [allTasks, setAllTasks] = useState(false);
  const taskCredits = useMemo(
    () => tasks.reduce((sum, t) => sum + (t.credits ?? 0), 0),
    [tasks],
  );
  const hasCredits = tasks.some((t) => t.credits != null);
  const columns = useMemo(
    () => taskColumns({ fmtDateTime, showPerson: false, showApp: true, showCredits: hasCredits, price: costs?.price ?? null }),
    [fmtDateTime, hasCredits, costs?.price],
  );
  const shownTasks = useMemo(
    () =>
      allTasks
        ? tasks
        : [...tasks]
            .sort((a, b) => (b.started_at ?? "").localeCompare(a.started_at ?? ""))
            .slice(0, TASKS_COLLAPSED),
    [tasks, allTasks],
  );

  useEffect(() => {
    let cancelled = false;
    (async () => {
      try {
        const [s, t, d, tl, sc, fd] = await Promise.all([
          api<PersonalSummary>("/metrics/me/summary"),
          api<TaskRow[]>("/metrics/me/tasks?limit=1000"),
          api<DailyPoint[]>("/metrics/me/daily"),
          api<ToolsReport>("/metrics/me/tools"),
          api<ScheduleRow[]>("/metrics/me/schedules"),
          api<FindingRow[]>("/metrics/me/findings"),
        ]);
        if (!cancelled) {
          setSummary(s);
          setTasks(t);
          setDaily(d);
          setTools(tl);
          setSchedules(sc);
          // Filtered on arrival, not at the point of drawing: the approved
          // database cleanup has not run, so an installation can still hand
          // back a stored "runs that found nothing" finding — and `findings`
          // is also what decides whether the section and its "On this page"
          // entry exist at all. One gate, so a retired row can neither be
          // drawn nor counted towards anything.
          setFindings(reportableFindings(fd));
        }
        // Coaching is extra: if it can't load, the rest of the page still should.
        try {
          const an = await api<PersonalAnalysis>("/metrics/me/analysis");
          if (!cancelled) setAnalysis(an);
        } catch {
          /* leave the section out */
        }
        try {
          const co = await api<PersonalCosts>("/metrics/me/costs");
          if (!cancelled) setCosts(co);
        } catch {
          /* leave the section out */
        }
        try {
          const cmp = await api<PersonalComparison>("/metrics/me/comparison");
          if (!cancelled) setComparison(cmp);
        } catch {
          /* leave the section out */
        }
        try {
          const fb = await api<{ feedback: CoachingFeedbackRow[] }>("/metrics/me/coaching-feedback");
          if (!cancelled) {
            setFeedback(Object.fromEntries(fb.feedback.map((r) => [r.conversation_id, r.useful])));
          }
        } catch {
          // The tips still work unanswered; nothing is lost by starting blank.
        }
      } catch {
        if (!cancelled) {
          setError(
            "We couldn't load your Copilot activity. Sign in with your work account to see your own prompts and tasks.",
          );
        }
      } finally {
        if (!cancelled) setLoading(false);
      }
    })();
    return () => {
      cancelled = true;
    };
  }, []);

  // Your own frustrated prompts, asked for in a request of their own rather
  // than in the chain above.
  //
  // It is deliberately not part of that sequence: this section is extra, and
  // everything above waits its turn, so a slow answer here would have held back
  // activity and coaching that had already arrived. Its own failure shows in its
  // own section rather than as a silent gap, and the counter is what the "Try
  // again" button moves — the state goes back to loading here rather than in the
  // button, so a retry is one change of state and the section stays on screen
  // through it instead of disappearing while the second attempt runs.
  useEffect(() => {
    let cancelled = false;
    setFrustrationState("loading");
    (async () => {
      try {
        const fr = await fetchMyFrustration();
        if (!cancelled) {
          setFrustration(fr);
          setFrustrationState("ready");
        }
      } catch {
        if (!cancelled) {
          setFrustration(null);
          setFrustrationState("failed");
        }
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [frustrationTry]);

  // Cowork tasks, which is what everything but the coaching on this page is
  // made of: the task list, the schedules, the credits and the audit-log tools.
  const hasData = (summary?.tasks ?? 0) > 0;
  // Anything to coach on, from any Copilot app. Kept apart from `hasData`
  // because phase 7c widened the coaching and nothing else: somebody who uses
  // Copilot Chat every day and has never opened Cowork has coaching here and no
  // tasks at all, and telling them "nothing to show yet" while holding a brief
  // score for them is the exact gap this phase exists to close. Pending and
  // held-back briefs count, because the coaching section has something true to
  // say about both and saying it is the whole point.
  const hasCoaching =
    !!analysis &&
    (analysis.analysed > 0 || analysis.scored > 0 || analysis.pending > 0 || analysis.not_validated > 0);
  const hasTips = (analysis?.recent ?? []).some((r) => r.coaching_tip || r.coaching_tip_withheld);
  // Shown once there is something of theirs the section can describe, which
  // includes prompts still waiting and prompts nothing could be judged on:
  // hiding it until something had been assessed meant somebody whose prompts
  // were all waiting saw no section and no explanation for its absence.
  const hasFrustration = (frustration?.summary.eligible ?? 0) > 0;
  const frustrationLoading = frustrationState === "loading";
  const frustrationFailed = frustrationState === "failed";
  // Whether the frustration section is on the page at all, in any of its three
  // states. One name, used by the gate below, by "On this page" and by the
  // section itself, so the three can never disagree about whether it is there.
  const showFrustration = hasFrustration || frustrationFailed || frustrationLoading;
  // The configured minimum group size, so the help text and the withheld
  // notices on the comparison agree with each other and with the setting. An
  // administrator who moves the floor to 8 must not be left with help text
  // still promising five.
  const minPeers = comparison?.min_team_peers ?? 5;
  const hasUseCases =
    (analysis?.shared_use_cases?.length ?? 0) > 0 ||
    (comparison?.team_use_cases.length ?? 0) > 0 ||
    (comparison?.org_use_cases.length ?? 0) > 0;
  const hasCosts = (costs?.tasks ?? 0) > 0;
  const hasTools = (tools?.coverage.enriched ?? 0) > 0;
  // Whether the page has anything at all to show. The frustration findings
  // count towards it, and so do their failure notice and their own loading
  // line: somebody with no Cowork tasks whose coaching did not load would
  // otherwise be told we cannot find any of their prompts while their
  // frustration findings sat ready to render, a section that failed on its own
  // would be hidden by the same gate, and a request still in flight would show
  // them "nothing to show yet" about prompts nobody had finished counting.
  const hasAnything = hasData || hasCoaching || showFrustration;

  // The sections actually on the page, in order, for "On this page".
  const sections = useMemo<PageSection[]>(
    () =>
      [
        { id: "glance", label: "At a glance", show: hasData },
        { id: "compare", label: "Compare", show: !!comparison },
        { id: "briefing", label: "Briefing", show: !!analysis },
        { id: "coaching", label: "Coaching", show: hasTips },
        { id: "frustration", label: "Frustration", show: showFrustration },
        { id: "use-cases", label: "Use cases", show: hasUseCases },
        { id: "costs", label: "Costs", show: hasCosts },
        { id: "look-at", label: "To look at", show: findings.length > 0 },
        { id: "schedules", label: "Schedules", show: schedules.length > 0 },
        // One entry for the two cards in that row. It points at whichever of
        // them is on the page: a chat-only person has no Cowork daily chart to
        // scroll to, and a link to an anchor that is not rendered goes nowhere.
        { id: hasData ? "activity" : "prompts", label: "Over time", show: hasData || !!analysis },
        { id: "tools", label: "Tools", show: hasTools },
        { id: "tasks", label: "Conversations", show: tasks.length > 0 },
      ]
        .filter((x) => x.show)
        .map(({ id, label }) => ({ id, label })),
    [hasData, hasCoaching, comparison, analysis, hasTips, showFrustration, hasUseCases, hasCosts, findings.length, schedules.length, hasTools, tasks.length],
  );

  return (
    <div className="space-y-8">
      <div className="flex flex-wrap items-start justify-between gap-4">
        <div>
          <h1 className="text-2xl font-bold">Your coaching</h1>
          <p className="mt-1 text-sm text-slate-500 dark:text-slate-400">
            How you brief Copilot, in every app you use it in, and every task you&rsquo;ve given Cowork.
          </p>
        </div>
        <button type="button" onClick={() => setHelp(true)} className="btn-secondary whitespace-nowrap">
          <span aria-hidden className="mr-1.5">?</span>How to read this page
        </button>
      </div>

      {error && (
        <div className="rounded-lg bg-amber-50 px-4 py-3 text-sm text-amber-800 dark:bg-amber-900/20 dark:text-amber-400">
          {error}
        </div>
      )}

      {loading && <div className="muted text-sm">Loading your activity…</div>}

      {!loading && !error && !hasAnything && (
        <div className="card p-10 text-center">
          <h2 className="mb-2 text-lg font-semibold text-slate-800 dark:text-slate-100">
            Nothing to show yet
          </h2>
          <p className="mx-auto max-w-md text-sm text-slate-500 dark:text-slate-400">
            We can&rsquo;t find any Copilot prompts or Cowork tasks for your account. That
            usually means you haven&rsquo;t used Copilot since reporting started, or the
            latest collection hasn&rsquo;t run yet.
          </p>
        </div>
      )}

      {!loading && !error && hasAnything && (
        <>
          <PageSections sections={sections} />

          {hasData && summary && (
          <section id="glance" aria-labelledby="glance-title" className="scroll-mt-20 space-y-3">
            <h2 id="glance-title" className="text-lg font-semibold text-slate-900 dark:text-slate-100">
              At a glance
              <InfoTip>Your Cowork use at a glance, with the organisation&rsquo;s figure alongside where there is one.</InfoTip>
            </h2>
          <div className="grid gap-5 sm:grid-cols-2 lg:grid-cols-4">
            <KpiCard
              label="Your Cowork tasks" info="Cowork conversations you started, including scheduled runs, in the selected period. Test activity matched in Settings is left out."
              value={summary.tasks.toLocaleString()}
              hint={`Since ${fmtDate(summary.first_task_at)}`}
            />
            <KpiCard
              label="Prompts per task" info="Messages you sent per task, on average. One means you briefed Cowork once and left it to it; more means you came back to steer."
              value={num1(summary.prompts_per_task)}
              hint={versus(summary.prompts_per_task, summary.org_prompts_per_task)}
            />
            <KpiCard
              label="Tasks with a follow-up" info="Share of your tasks where you sent a second message to the same task, to steer or correct it."
              value={sharePct(summary.follow_up_pct)}
              hint={versus(summary.follow_up_pct, summary.org_follow_up_pct, "%")}
            />
            {/* The tile stays in the row of four with the words in place of the
                figure: working time was measured from Cowork's answer, so there
                is no median to show and no "0 min" that would be true. */}
            <KpiCard
              label="Median working time"
              info={unavailableNote("Working time, waiting time and elapsed time")}
              value={UNAVAILABLE}
              hint={UNAVAILABLE_HINT}
            />
          </div>
          </section>
          )}

          {comparison && <HowYouCompare c={comparison} id="compare" size="section" />}

          {analysis && <YourCoaching a={analysis} onOpenTask={setSelected} comparison={comparison} id="briefing" />}

          {analysis && hasTips && (
            <LatestCoaching
              a={analysis}
              onOpenTask={setSelected}
              id="coaching"
              feedback={feedback}
              onAnswer={answerTip}
              failedId={feedbackFailed}
            />
          )}

          {/* Said rather than left blank: this section is asked for on its own,
              so the rest of the page can be finished while it is still coming.
              A reader watching the page settle is told it is on its way, rather
              than being left to decide whether it found nothing. */}
          {frustrationLoading && (
            <section
              id="frustration"
              aria-labelledby="frustration-title"
              className="card scroll-mt-20 space-y-3 p-5"
              role="status"
            >
              <h2
                id="frustration-title"
                className="text-lg font-semibold text-slate-900 dark:text-slate-100"
              >
                Frustration and corrections in your prompts
              </h2>
              <p className="muted text-sm">
                <span aria-hidden>◐ </span>
                Looking for frustration and corrections in your prompts…
              </p>
            </section>
          )}

          {frustration && hasFrustration && (
            <FrustrationCoaching
              report={frustration}
              onOpenTask={setSelected}
              id="frustration"
              fmtDayTime={fmtDayTime}
            />
          )}

          {/* Said rather than left blank: a reader who has seen this section
              before would otherwise be left to guess whether it vanished or
              found nothing. */}
          {frustrationFailed && (
            <section
              id="frustration"
              aria-labelledby="frustration-title"
              className="card scroll-mt-20 space-y-3 p-5"
              role="alert"
            >
              <h2
                id="frustration-title"
                className="text-lg font-semibold text-slate-900 dark:text-slate-100"
              >
                Frustration and corrections in your prompts
              </h2>
              <p className="text-sm text-slate-600 dark:text-slate-300">
                <span aria-hidden>○ </span>
                This section didn&rsquo;t load. Nothing else on this page is affected, and no
                figure here is missing from the rest of it.
              </p>
              <button
                type="button"
                className="btn-secondary px-3 py-1 text-xs"
                onClick={() => setFrustrationTry((n) => n + 1)}
              >
                Try again
              </button>
            </section>
          )}

          {hasUseCases &&
            (comparison ? (
              <UseCaseBoards
                c={comparison}
                id="use-cases"
                size="section"
                title="What you and others use Copilot for"
                lead={
                  (analysis?.shared_use_cases?.length ?? 0) > 0 && (
                    <div className="mb-6 space-y-3 border-b border-slate-100 pb-6 dark:border-slate-700">
                      <h3 className="text-sm font-semibold text-slate-700 dark:text-slate-200">What you use Copilot for</h3>
                      <UseCaseList a={analysis!} />
                    </div>
                  )
                }
              />
            ) : (
              <section id="use-cases" aria-labelledby="use-cases-title" className="card scroll-mt-20 space-y-4 p-5">
                <SectionHeading id="use-cases" large title="What you use Copilot for" />
                <UseCaseList a={analysis!} />
              </section>
            ))}

          {costs && <YourCredits c={costs} id="costs" />}

          {findings.length > 0 && (
            <section id="look-at" aria-labelledby="look-at-title" className="scroll-mt-20 space-y-3">
              <SectionHeading
                id="look-at"
                large
                title="Things to look at"
                info="Patterns in your tasks that may waste Cowork effort or credits: schedules that run overnight or more often than they need to, approvals clicked one at a time, tasks left waiting, schedules that never ran."
              />
              <p className="text-xs text-slate-400 dark:text-slate-500">
                {unavailableNote("Schedules whose runs found nothing")}
              </p>
              <ul className="space-y-3">
                {findings.map((f) => (
                  <FindingCard
                    key={f.finding_id}
                    f={f}
                    showPerson={false}
                    onOpenSchedule={setSchedule}
                    onOpenTask={setSelected}
                  />
                ))}
              </ul>
            </section>
          )}

          {schedules.length > 0 && (
            <section id="schedules" aria-labelledby="schedules-title" className="card scroll-mt-20 overflow-hidden">
              <div className="border-b border-slate-100 px-5 py-4 dark:border-slate-700">
                <h2 id="schedules-title" className="text-lg font-semibold text-slate-900 dark:text-slate-100">Your schedules<InfoTip>Recurring tasks recognised from your runs: same opening brief at a regular time.</InfoTip></h2>
                <p className="mt-0.5 text-sm text-slate-500 dark:text-slate-400">
                  Recognised from your tasks: the same brief at a regular time. Select one to
                  see every run.
                </p>
              </div>
              <DataTable
                rows={schedules}
                columns={scheduleCols}
                getRowKey={(r) => r.schedule_id}
                initialSort={{ key: "runs", dir: "desc" }}
                rowClassName={() => "cursor-pointer hover:bg-slate-50 dark:hover:bg-slate-700/40"}
                onRowClick={(r) => setSchedule(r.schedule_id)}
              />
            </section>
          )}

          {/* Side by side at 1440 because the pair is the comparison: how much
              you hand over to Cowork, beside how well you ask Copilot for
              anything. Each card names its own question in its subtitle, so
              nobody has to infer the difference from the two titles. */}
          <div className="grid gap-6 lg:grid-cols-2">
            {hasData && (
              <ChartCard id="activity" size="section" title="Your tasks over time" info="How many Cowork tasks you started each day — work you handed over to Cowork, scheduled runs included. Only Cowork: prompts you typed into the other Copilot apps are in Your prompts over time beside it. The line smooths the daily count over the previous seven days." subtitle="Work you handed over to Cowork, per day, with a seven-day trailing average">
                <ActivityTimeline
                  points={daily}
                  series={[{ key: "tasks", label: "Tasks", color: CHART_COLORS[0] }]}
                  height={240}
                />
              </ChartCard>
            )}
            {analysis && <PromptsOverTime a={analysis} id="prompts" />}
          </div>

          {tools && hasTools && <YourTools report={tools} id="tools" />}

          {tasks.length > 0 && (
          <section id="tasks" aria-labelledby="tasks-title" className="card scroll-mt-20 overflow-hidden">
            <div className="flex flex-wrap items-start justify-between gap-3 border-b border-slate-100 px-5 py-4 dark:border-slate-700">
              <div>
                <h2 id="tasks-title" className="text-lg font-semibold text-slate-900 dark:text-slate-100">
                  Your conversations<InfoTip>Every Copilot conversation you started, across every app. Select one for the prompts you typed and their analysis. Credits come from Microsoft's own billing, which bills per person per day, so a figure against one conversation is an estimate: that day's credits shared equally between that day's tasks.</InfoTip>
                </h2>
                <p className="mt-0.5 text-sm text-slate-500 dark:text-slate-400">
                  {tasks.length.toLocaleString()} {tasks.length === 1 ? "conversation" : "conversations"}
                  {hasCredits &&
                    ` · ${fmtCredits(taskCredits)} credits estimated${
                      costs?.price?.price ? ` (≈ ${fmtMoney(taskCredits * costs.price.price, costs.price.currency)})` : ""
                    }`}
                  {!allTasks && tasks.length > TASKS_COLLAPSED && ` · showing the latest ${TASKS_COLLAPSED}`}
                </p>
              </div>
              {tasks.length > TASKS_COLLAPSED && (
                <button
                  type="button"
                  onClick={() => setAllTasks((v) => !v)}
                  aria-expanded={allTasks}
                  className="btn-secondary whitespace-nowrap text-xs"
                >
                  {allTasks ? "Show the latest only" : `Show all ${tasks.length.toLocaleString()}`}
                </button>
              )}
            </div>
            <DataTable
              rows={shownTasks}
              columns={columns}
              getRowKey={(r) => r.conversation_id}
              initialSort={{ key: "started", dir: "desc" }}
              emptyMessage="No tasks yet."
              maxBodyHeight={allTasks ? "max(240px, calc(100vh - 24rem))" : undefined}
              rowClassName={(r) =>
                `cursor-pointer transition-colors hover:bg-slate-50 dark:hover:bg-slate-700/40 ${
                  r.conversation_id === selected ? "bg-brand-50 dark:bg-brand-900/20" : ""
                }`
              }
              onRowClick={(r) => setSelected(r.conversation_id)}
            />
          </section>
          )}

          {selected && (
            <TaskDrawer taskId={selected} personal onClose={() => setSelected(null)} />
          )}
          {schedule && (
            <ScheduleDrawer scheduleId={schedule} personal onClose={() => setSchedule(null)} />
          )}
        </>
      )}

      <PageHelp title="How to read Your coaching" open={help} onClose={() => setHelp(false)}>
        <p>
          This page is about you alone: the prompts you typed into any Copilot app, the coaching on how you
          brief Copilot, and every task you&rsquo;ve given Cowork. Nobody else sees it as you do. Comparisons
          with your team and organisation are averages of at least {minPeers} other{" "}
          {minPeers === 1 ? "person" : "people"}, never anyone&rsquo;s own figures.
        </p>
        <HelpItem title="At a glance" href="#glance" onGo={() => goTo("glance")}>
          How many tasks you&rsquo;ve given Cowork, how many prompts each one took, and how often you come back to
          steer one. {unavailableNote("Working time, waiting time and elapsed time")}
        </HelpItem>
        <HelpItem title="How you compare" href="#compare" onGo={() => goTo("compare")}>
          Your brief score, tasks per person and credits per task, beside your team&rsquo;s and the
          organisation&rsquo;s averages. A group&rsquo;s average is withheld until at least {minPeers} other{" "}
          {minPeers === 1 ? "person uses" : "people use"} Copilot, and the page says in words which group was
          withheld and why: below that, the average and your own figure together would give an
          individual&rsquo;s number away. {unavailableNote("Task outcomes and completion rates")}
        </HelpItem>
        <HelpItem title="How you brief Copilot" href="#briefing" onGo={() => goTo("briefing")}>
          Azure OpenAI reads each prompt you type and rates it lever by lever, out of 3 each: goal, context,
          sources, expectations, and for work you hand over to Cowork, deliverable, guardrails and done
          criteria as well. A prompt typed into chat is judged on the first four only — nothing is being
          handed over, so there is no file to produce, no boundary to set and no finish line to describe.
          Your brief score out of 10 is worked out in code from the levers that applied, with the goal
          counting double, so nothing counts against you that you were never asked for.{" "}
          <strong>Work on</strong> names the one lever that would help most. Scores are labelled with the
          brief framework version that produced them. Compare only scores calculated with the same version.
        </HelpItem>
        <HelpItem title="Your latest coaching" href="#coaching" onGo={() => goTo("coaching")}>
          A tip for each of your recent briefs. Open <strong>A stronger way to brief it</strong> for a rewritten version
          you can reuse next time. Select a task&rsquo;s name to read the prompts you typed in it.{" "}
          <strong>Was this tip useful?</strong> tells us whether the coaching is worth keeping — it is never used to
          measure anyone, and you can change your answer. <strong>Where this advice comes from</strong> lists the
          published guidance the tips follow.
        </HelpItem>
        <HelpItem title="Frustration and corrections in your prompts" href="#frustration" onGo={() => goTo("frustration")}>
          Two findings, recorded one prompt at a time: clear frustration aimed at Copilot, and an
          repeated or corrective request expressed in the user prompts. A prompt can carry both, so the
          two counts overlap and should not be added together. The percentage counts only the
          prompts whose frustration could be judged — prompts still waiting, and prompts where
          there was not enough to go on, are left out rather than counted as nothing found. Each
          finding is judged on its own, so a prompt judged on frustration still counts in the
          percentage even if the correction could not be judged. These are
          model assessments of the exchange, never a measure of how you work, and only you see
          this section.
        </HelpItem>
        <HelpItem title="What you and others use Copilot for" href="#use-cases" onGo={() => goTo("use-cases")}>
          Your own use cases and whether others do the same work, then the most common use cases in your team and the
          organisation: ● you do it too, ○ you don&rsquo;t yet. Select one for a suggested prompt to try.
        </HelpItem>
        <HelpItem title="What your Cowork use costs" href="#costs" onGo={() => goTo("costs")}>
          Your Copilot Credits, read from Microsoft's own billing sessions, and what you have left this month — an
          estimate, naming which limit runs out first.
        </HelpItem>
        <HelpItem title="Things to look at and Your schedules" href="#schedules" onGo={() => goTo(findings.length ? "look-at" : "schedules")}>
          Recurring tasks recognised from your runs, and anything worth a second look, such as a schedule that runs
          overnight or more often than it needs to, approvals clicked one at a time, or a schedule that never ran.{" "}
          {unavailableNote("Schedules whose runs found nothing")}
        </HelpItem>
        <HelpItem title="Over time" href="#activity" onGo={() => goTo(hasData ? "activity" : "prompts")}>
          Two charts, answering two different questions. <strong>Your tasks over time</strong> is work you
          handed over to Cowork, per day. <strong>Your prompts over time</strong> is every prompt you typed
          into any Copilot app, by week, with the average brief score for each week — so you can see whether
          your briefs are getting better.
        </HelpItem>
        <HelpItem title="What Cowork does for you" href="#tools" onGo={() => goTo("tools")}>
          The tools, files and approvals Cowork used for you, from the Purview audit log. Cowork only: there
          is no audit record behind a chat prompt to read one from.
        </HelpItem>
        <HelpItem title="Your conversations" href="#tasks" onGo={() => goTo("tasks")}>
          Every Copilot conversation, latest first. Select one to read your prompt, follow-up prompts and the coaching. <strong>Show all</strong> lists the collected conversations.
        </HelpItem>
        <p className="rounded-lg bg-slate-50 p-3 text-xs text-slate-500 dark:bg-slate-900/40 dark:text-slate-400">
          Figures update after each collection, usually daily. Scores and use cases are Azure OpenAI&rsquo;s judgement:
          treat them as coaching, not measurement. Every &ldquo;i&rdquo; on the page explains that box in more detail.
        </p>
      </PageHelp>
    </div>
  );
}
