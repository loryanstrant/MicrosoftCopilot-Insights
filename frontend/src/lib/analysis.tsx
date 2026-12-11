import { Fragment } from "react";
import type { Decision, Lever, MessageJudgement, PromptCategory, Route, Sentiment, Trend } from "../api/types";
import { joinWords } from "./format";

export const LEVERS: Lever[] = [
  "goal",
  "context",
  "sources",
  "expectation",
  "deliverable",
  "guardrails",
  "done_criteria",
];

export const LEVER_LABEL: Record<Lever, string> = {
  goal: "Goal",
  context: "Context",
  sources: "Sources",
  expectation: "Expectation",
  deliverable: "Deliverable",
  guardrails: "Guardrails",
  done_criteria: "Done criteria",
};

export const LEVER_HINT: Record<Lever, string> = {
  goal: "The outcome you want, clear and specific",
  context: "Why it matters, who it's for, relevant background",
  sources: "Where to look — mailboxes, sites, files, systems, date ranges",
  expectation: "The shape of the result — format, length, tone, detail",
  deliverable: "Where the result should end up — reply, file, email, Teams",
  guardrails: "What not to do — read-only, who may be contacted, what not to send",
  done_criteria: "How to know it's finished, and what to do if nothing is found",
};

// There was an OUTCOME vocabulary here — Completed, Partly done, Stuck on an
// approval, and so on. Every one of those words was a judgement of Cowork's
// final answer, which is not kept, so there is nothing left to label. Note that
// "Unclear" went with them on purpose: an unmeasurable outcome has to read as
// unavailable, and "Unclear" would have looked like a verdict somebody reached
// (`lib/promptsOnly.ts`).

export const TASK_TYPE_LABEL: Record<string, string> = {
  research: "Research",
  summarise: "Summarise",
  draft_communication: "Draft a message",
  create_document: "Create a document",
  create_presentation: "Create a presentation",
  create_spreadsheet: "Create a spreadsheet",
  analyse_data: "Analyse data",
  triage_inbox: "Triage the inbox",
  monitor_and_alert: "Monitor and alert",
  meeting_prep: "Meeting prep",
  plan_and_organise: "Plan and organise",
  question_answer: "Answer a question",
  set_up_automation: "Set up an automation",
  test_or_demo: "Test or demo",
  other: "Other",
};

export const FUNCTION_LABEL: Record<string, string> = {
  sales: "Sales",
  marketing: "Marketing",
  finance: "Finance",
  people_hr: "People & HR",
  legal: "Legal",
  operations: "Operations",
  it_technology: "IT & technology",
  customer_service: "Customer service",
  executive: "Executive",
  personal_productivity: "Personal productivity",
  other: "Other",
};

export const SOURCE_LABEL: Record<string, string> = {
  email: "Email",
  calendar: "Calendar",
  teams: "Teams",
  sharepoint_onedrive: "SharePoint & OneDrive",
  web: "The web",
  provided_files: "Files provided",
  line_of_business_system: "Business systems",
  people_directory: "People directory",
  chat_reply: "Chat reply",
  teams_message: "Teams message",
  file: "A file",
  tasks: "Tasks",
};

export function label(map: Record<string, string>, key: string | null | undefined): string {
  if (!key) return "—";
  return map[key] ?? key.replace(/_/g, " ");
}

/** Anything the API hands back that is labelled with a framework version: a
 *  whole-organisation report, or one person's coaching. */
export type FrameworkStamped = {
  framework_version: number | null;
  framework_versions: number[];
};

/** How to describe, in a sentence a reader will understand, which build of the
 *  brief-quality framework produced the scores in front of them.
 *
 *  Three pages used to answer this with a constant of their own — a literal `1`
 *  in the page source, with a fallback for when the API said nothing. That is
 *  the thing `AGENTS.md` forbids under *Measured, not invented*: the day
 *  version 2 ships, every one of those pages goes on printing "version 1" over
 *  figures the database says were scored under 2, and nobody finds out from the
 *  screen. The version is now measured in SQL off the rows being reported on
 *  (`api/metrics.py`), and this is the one place that turns it into words.
 *
 *  `null` back means say nothing about a version at all. That is not a failure
 *  to look it up: an empty report is a real state — a fresh installation, a
 *  filter that matches nobody, a person whose briefs have not been scored yet —
 *  and a version printed over no figures is a claim about scoring that never
 *  happened. Callers must drop the sentence rather than fill the gap with a
 *  number, which is what the old fallback did.
 *
 *  `mixed` is true when the rows in scope were scored under more than one
 *  version, which happens whenever a date range straddles a framework change.
 *  Scores are not comparable across versions (`docs/brief-quality.md`), so the
 *  averages above such a sentence mix two scales and the page has to say so
 *  instead of naming whichever version came last. */
export function frameworkVersions(
  stamped: FrameworkStamped | null | undefined,
): { phrase: string; mixed: boolean; newest: number } | null {
  const newest = stamped?.framework_version ?? null;
  // Both fields have to agree before anything is said. They always do coming
  // from the API — the newest version is drawn from the same set the list is —
  // but this is also handed objects that are still loading, or that came from
  // an older build of the server that had neither field, and in both of those
  // the honest answer is silence rather than a half-built sentence.
  const versions = stamped?.framework_versions ?? [];
  if (newest == null || versions.length === 0) return null;
  const mixed = versions.length > 1;
  return {
    newest,
    mixed,
    // "version 1" or "versions 1 and 2", so the caller writes
    // "brief-quality framework {phrase}" once and reads correctly either way
    // rather than keeping two copies of the sentence.
    phrase: mixed
      ? `versions ${joinWords(versions.map((v) => v.toLocaleString()))}`
      : `version ${newest.toLocaleString()}`,
  };
}

/** Score bands, as a shape and a word as well as a colour. */
export function scoreBand(score: number | null | undefined): { mark: string; word: string; cls: string } {
  if (score == null) return { mark: "–", word: "Not scored", cls: "text-slate-400" };
  if (score >= 8) return { mark: "●", word: "Strong", cls: "text-emerald-700 dark:text-emerald-400" };
  if (score >= 6) return { mark: "◐", word: "Fair", cls: "text-amber-700 dark:text-amber-400" };
  return { mark: "○", word: "Needs work", cls: "text-red-700 dark:text-red-400" };
}

export function ScoreTag({ score, compact = false }: { score: number | null | undefined; compact?: boolean }) {
  const band = scoreBand(score);
  if (score == null) return <span className="text-slate-400">—</span>;
  return (
    <span className={`whitespace-nowrap font-medium ${band.cls}`} title={`${band.word} brief`}>
      <span aria-hidden>{band.mark} </span>
      {score}
      {!compact && <span className="font-normal text-slate-400">/10</span>}
      <span className="sr-only"> — {band.word}</span>
    </span>
  );
}

/** A lever rates 0–3, never 1–10: 0 needed but absent, 1 present but vague, 2
 *  adequate, 3 specific and actionable. `null` means the task didn't need it —
 *  shown as its own word, never as 0. Shape plus word, never colour alone. */
export const LEVER_MAX = 3;

/** Four ratings, four different shapes — `● ◐ ○ ▲` and a fifth for "didn't
 *  apply" — so the four never rely on their colour to be told apart. The run
 *  statuses already use this vocabulary (`● done, ◐ running, ▲ failed,
 *  ○ cancelled`), so `▲` is the alarming one here too: the brief needed this
 *  and had nothing.
 *
 *  The bands are ranges, not equality tests, because this is handed an average
 *  as often as a rating: one task's Goal is 0, 1, 2 or 3, but a page showing a
 *  person's or an organisation's levers hands over 2.1. Rounding to the nearest
 *  whole rating is exactly what the thresholds below do, and an equality test
 *  would have read every average as "Missing". */
export function leverBand(value: number | null): { mark: string; word: string; cls: string } {
  if (value == null) return { mark: "–", word: "Not applicable", cls: "text-slate-400" };
  if (value >= 2.5) return { mark: "●", word: "Specific", cls: "text-emerald-700 dark:text-emerald-400" };
  if (value >= 1.5) return { mark: "◐", word: "Adequate", cls: "text-emerald-700 dark:text-emerald-400" };
  if (value >= 0.5) return { mark: "○", word: "Vague", cls: "text-amber-700 dark:text-amber-400" };
  return { mark: "▲", word: "Missing", cls: "text-red-700 dark:text-red-400" };
}

/** One lever as a labelled bar, full at 3; "Not applicable" and no bar when the
 *  task didn't call for it. */
export function LeverBar({
  lever,
  value,
  compare,
  compareLabel = "Organisation",
  weakest = false,
}: {
  lever: Lever;
  value: number | null;
  compare?: number | null;
  compareLabel?: string;
  weakest?: boolean;
}) {
  const band = leverBand(value);
  // The word is what the row shows; the number is still worth having, because
  // these rows carry an average as often as one task's rating and "2.6 out of 3"
  // is how two Adequate levers are told apart.
  const exact = value == null ? "not applicable" : `${Math.round(value * 10) / 10} out of ${LEVER_MAX}`;
  return (
    <div className="grid grid-cols-[8.5rem_1fr_6.5rem] items-center gap-3 text-sm" title={`${LEVER_HINT[lever]} — ${exact}`}>
      <span className={`truncate ${weakest ? "font-semibold text-slate-900 dark:text-slate-100" : "text-slate-600 dark:text-slate-300"}`}>
        {LEVER_LABEL[lever]}
        {weakest && <span className="sr-only"> (most worth improving)</span>}
      </span>
      <span className="relative h-2.5 rounded-full bg-slate-100 dark:bg-slate-700">
        {value != null && (
          <span
            className="absolute inset-y-0 left-0 rounded-full bg-brand-500"
            style={{ width: `${(value / LEVER_MAX) * 100}%` }}
          />
        )}
        {value != null && compare != null && (
          <span
            className="absolute -inset-y-1 w-0.5 bg-slate-500 dark:bg-slate-300"
            style={{ left: `calc(${(compare / LEVER_MAX) * 100}% - 1px)` }}
            title={`${compareLabel}: ${compare}`}
          />
        )}
      </span>
      <span className={`text-right tabular-nums ${band.cls}`}>
        <span aria-hidden>{band.mark} </span>
        {band.word}
        <span className="sr-only"> — {exact}</span>
      </span>
    </div>
  );
}

// --- routes, trends and decisions (use cases and opportunities) ----------
export const ROUTE: Record<Route, { label: string; short: string; hint: string }> = {
  cowork_skill: {
    label: "Shared Cowork skill",
    short: "Cowork skill",
    hint: "One well-written brief or skill everyone runs with their own access",
  },
  copilot_studio_agent: {
    label: "Copilot Studio agent",
    short: "Copilot Studio",
    hint: "Built once on shared sources, published to Teams, shared by the group",
  },
  foundry_agent: {
    label: "Azure AI Foundry agent",
    short: "Foundry",
    hint: "Custom code, bespoke data or several systems integrated",
  },
  power_automate: {
    label: "Power Automate flow",
    short: "Power Automate",
    hint: "Deterministic work with no judgement — cheaper than a model on a timer",
  },
  existing_feature: {
    label: "Use an existing feature",
    short: "Existing feature",
    hint: "Something Microsoft 365 already does",
  },
  leave_as_is: {
    label: "Leave as it is",
    short: "Leave as is",
    hint: "The variation is the value, or there's too little to centralise",
  },
};

export function RouteTag({ route }: { route: Route | null | undefined }) {
  if (!route) return <span className="text-slate-400">—</span>;
  return (
    <span
      className="inline-flex items-center whitespace-nowrap rounded-full bg-brand-50 px-2.5 py-0.5 text-xs font-medium text-brand-700 dark:bg-brand-900/30 dark:text-brand-300"
      title={ROUTE[route].hint}
    >
      {ROUTE[route].short}
    </span>
  );
}

/** Shape plus word, never colour alone. */
export const TREND: Record<Trend, { mark: string; word: string; cls: string }> = {
  new: { mark: "✦", word: "New", cls: "text-brand-700 dark:text-brand-300" },
  growing: { mark: "▲", word: "Growing", cls: "text-emerald-700 dark:text-emerald-400" },
  steady: { mark: "●", word: "Steady", cls: "text-slate-600 dark:text-slate-300" },
  declining: { mark: "▼", word: "Declining", cls: "text-amber-700 dark:text-amber-400" },
  quiet: { mark: "○", word: "Quiet", cls: "text-slate-400" },
};

export function TrendTag({ trend }: { trend: Trend }) {
  const t = TREND[trend];
  return (
    <span className={`whitespace-nowrap ${t.cls}`} title="People using it in the last four weeks against the four before">
      <span aria-hidden>{t.mark} </span>
      {t.word}
    </span>
  );
}

export const DECISION: Record<Decision, { mark: string; word: string }> = {
  open: { mark: "○", word: "Not decided" },
  considering: { mark: "◐", word: "Considering" },
  planned: { mark: "●", word: "Planned" },
  dismissed: { mark: "–", word: "Dismissed" },
};

export const LEVEL_LABEL: Record<string, string> = { low: "Low", medium: "Medium", high: "High" };

// --- sentiment and prompt governance (shared/governance.py) --------------
/** How the person sounded. Shape plus word, never colour alone. */
export const SENTIMENT: Record<Sentiment, { mark: string; word: string; cls: string }> = {
  positive: { mark: "●", word: "Positive", cls: "text-emerald-700 dark:text-emerald-400" },
  neutral: { mark: "◐", word: "Neutral", cls: "text-slate-500 dark:text-slate-400" },
  negative: { mark: "○", word: "Negative", cls: "text-red-700 dark:text-red-400" },
};

export function SentimentTag({ sentiment }: { sentiment: Sentiment | null | undefined }) {
  if (!sentiment) return <span className="text-slate-400">—</span>;
  const s = SENTIMENT[sentiment];
  return (
    <span className={`whitespace-nowrap ${s.cls}`} title={s.word}>
      <span aria-hidden>{s.mark} </span>
      {s.word}
    </span>
  );
}

/** What a prompt asked for, in plain English. */
export const PROMPT_CATEGORY_LABEL: Record<PromptCategory, string> = {
  summarise: "Summarise",
  create: "Create",
  draft: "Draft",
  review: "Review",
  analyse: "Analyse",
  ask: "Ask a question",
  transcribe: "Transcribe",
};

/** One badge per flag a prompt's governance judgement raised, each titled
 *  with how sure the model was. `title` is the model's own confidence,
 *  reported — not reworded as certainty. Renders nothing when there is no
 *  judgement or nothing was flagged, so a clean or unjudged prompt stays
 *  quiet rather than claiming a tick it never earned. */
const PROMPT_FLAGS: {
  key: "contains_name" | "contains_sensitive_info" | "contains_profanity";
  word: string;
  confidenceKey: "name" | "sensitive_info" | "profanity";
  describe: string;
}[] = [
  { key: "contains_name", word: "Name", confidenceKey: "name", describe: "names a person" },
  { key: "contains_sensitive_info", word: "Sensitive info", confidenceKey: "sensitive_info", describe: "contains sensitive information" },
  { key: "contains_profanity", word: "Profanity", confidenceKey: "profanity", describe: "contains profanity" },
];

/** What one prompt asked for and how the person sounded in it, as one line.
 *  The category is dropped rather than guessed at when the model gave nothing
 *  usable for it, so the line reads "◐ Neutral" instead of a blank where a
 *  word should be. Shared by the conversation timeline and the locked panel,
 *  so the two can't drift apart. */
export function PromptCaption({ judgement }: { judgement: MessageJudgement | null | undefined }) {
  if (!judgement) return null;
  const parts = [
    judgement.category ? PROMPT_CATEGORY_LABEL[judgement.category] : null,
    judgement.sentiment ? (
      <>
        <span aria-hidden>{SENTIMENT[judgement.sentiment].mark} </span>
        {SENTIMENT[judgement.sentiment].word}
      </>
    ) : null,
  ].filter((p) => p !== null);
  if (parts.length === 0) return null;
  return (
    <div className="text-xs text-slate-400 dark:text-slate-500">
      {parts.map((part, i) => (
        <Fragment key={i}>
          {i > 0 && " · "}
          {part}
        </Fragment>
      ))}
    </div>
  );
}

export function PromptFlags({ judgement }: { judgement: MessageJudgement | null | undefined }) {
  if (!judgement) return null;
  const raised = PROMPT_FLAGS.filter((f) => judgement[f.key]);
  if (raised.length === 0) return null;
  return (
    <div className="flex flex-wrap gap-1.5">
      {raised.map((f) => {
        const conf = judgement.confidence[f.confidenceKey];
        const sure = conf != null ? `${conf} out of 10` : "fairly";
        return (
          <span
            key={f.key}
            className="inline-flex items-center gap-1 whitespace-nowrap rounded-full bg-amber-50 px-2 py-0.5 text-xs font-medium text-amber-700 dark:bg-amber-900/20 dark:text-amber-400"
            title={`The model was ${sure} sure this prompt ${f.describe}.`}
          >
            <span aria-hidden>▲</span>
            {f.word}
          </span>
        );
      })}
    </div>
  );
}
