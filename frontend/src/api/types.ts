// --- admin / config -----------------------------------------------------
export interface AppConfig {
  tenant_id: string | null;
  client_id: string | null;
  has_client_secret: boolean;
  copilot_sku_ids: string[];
  report_access_group_id: string | null;
  org_view_group_id: string | null;
  exec_view_group_id: string | null;
  prompt_reader_group_id: string | null;
  /** Members get admin on Entra sign-in. Null = nobody does (fails closed). */
  admin_group_id: string | null;
  schedule_interval_hours: number;
  configured: boolean;
  // Azure OpenAI (analysis engine)
  aoai_endpoint: string | null;
  aoai_deployment: string | null;
  has_aoai_key: boolean;
  aoai_configured: boolean;
  /** "merged" (default) = one call per task, governance checks included.
   *  "split" = a second, governance-only call, so it can use a different
   *  model — about twice the cost of "merged". */
  analysis_mode: "merged" | "split";
  /** What gets analysed. "everything" (default) sends every collected Cowork
   *  task; "sample" sends at most `analysis_sample_per_week` per person per
   *  week, newest first. Collection counts everything either way. */
  analysis_scope: "everything" | "sample";
  /** Sample mode only: conversations per person per week. Default 10. */
  analysis_sample_per_week: number;
  /** How many of a backfill's collected days to analyse. Null = all of them.
   *  Older collected history is counted but not scored. */
  analysis_backfill_days: number | null;
  /** How many days a backfill collects by default. */
  backfill_days: number;
  // How the organisation works (schedule and wastage analysis)
  time_zone: string;
  // Hours past midnight in half-hour steps: 8.5 is 08:30, and an end of 24 is
  // midnight at the end of the day. Format them with lib/workingHours.fmtHour,
  // which is the only thing that renders 8.5 as a time rather than a decimal.
  work_start_hour: number;
  work_end_hour: number;
  /** Monday = 0. */
  work_days: number[];
  waiting_threshold_minutes: number;
  exclusion_phrases: string[];
  /** A use case done separately by at least this many people is suggested for centralising. */
  opportunity_min_people: number;
  /** The executive pages name a use case only when at least this many people do it. */
  exec_use_case_min_people: number;
  /** The smallest group we report on: departments under it are folded, and team
   *  and organisation figures are withheld. Whole numbers 3–50, default 5
   *  (docs/specs/access-model.md). */
  min_group_size: number;
  azure_subscription_ids: string[];
  cost_resource_groups: string[];
  cost_meter_keywords: string[];
  cost_window_days: number;
  credit_price: number | null;
  cost_currency: string | null;
  updated_at?: string | null;
  updated_by?: string | null;
}

/** A tenant subscription, and whether it grants Copilot. */
export interface CopilotSku {
  sku_id: string;
  name: string;
  grants_copilot: boolean;
  seats: number;
  assigned: number;
}

export interface TestConnectionResult {
  ok: boolean;
  token_acquired: boolean;
  subscribed_skus: boolean;
  copilot_skus?: CopilotSku[];
  directory_read: boolean;
  /** AuditLogsQuery.Read.All works — needed for tools, models, files and approvals. */
  audit_read?: boolean;
  audit_detail?: string | null;
  copilot_licensed_users: number | null;
  detail: string | null;
}

export interface TestAoaiResult {
  ok: boolean;
  detail: string | null;
}

/** Which row of the "Who can see what" card a group test result belongs to. */
export type GroupTestRole =
  | "report_access"
  | "exec_view"
  | "org_view"
  | "prompt_reader"
  | "admin";

/** `blank` is a true statement about access, not a failure: a blank group
 *  admits nobody, except report access, where it admits anyone who can sign
 *  in (docs/specs/access-model.md). */
export type GroupTestState = "found" | "blank" | "not_found" | "no_permission" | "error";

/** One group checked against the directory (POST /admin/test-groups). */
export interface GroupTestRow {
  role: GroupTestRole;
  group_id: string | null;
  state: GroupTestState;
  member_count: number | null;
  /** Plain English, set only for the problem states. */
  detail: string | null;
}

/** POST /admin/test-groups — it tests the saved configuration, and reads only. */
export interface TestGroupsOut {
  rows: GroupTestRow[];
}

/** `granted` means Microsoft answered the read — an empty answer counts, and so
 *  does "no data for that month". `missing` is a refusal. `unknown` is this
 *  check failing, or having nothing in the tenant to check against, and its
 *  `detail` says which (worker/permissions.py). */
export type PermissionState = "granted" | "missing" | "unknown";

/** One Graph permission, checked by using it. `name` is Microsoft's own
 *  spelling and is printed as-is. */
export interface PermissionRow {
  name: string;
  purpose: string;
  state: PermissionState;
  detail: string | null;
}

/** POST /admin/test-permissions. `ok` is true only when all five are granted;
 *  `detail` explains a check that couldn't run at all. */
export interface PermissionCheckOut {
  ok: boolean;
  detail: string | null;
  permissions: PermissionRow[];
}

export interface JobRun {
  id: number;
  job_name: string;
  status: string;
  started_at: string | null;
  finished_at: string | null;
  stats: Record<string, unknown> | null;
}

export interface StatusResult {
  configured: boolean;
  last_run: JobRun | null;
  conversations: number;
  prompts: number;
  messages: number;
  conversations_enriched: number;
  audit_records: number;
  tasks_analysed: number;
  licensed_users: number;
  entra_users: number;
}

export interface IngestRunResult {
  status: string;
  detail: string;
}

export interface AnalysisProgress {
  /** "throttled" = it stopped because the Azure OpenAI deployment is rate
   *  limited or out of quota, and the rest is owed, not lost. */
  status: "idle" | "running" | "completed" | "failed" | "throttled";
  total: number;
  done: number;
  failed: number;
  skipped: number;
  started_at: string | null;
  updated_at: string | null;
  detail: string | null;
}

// --- backfill (kept for BackfillPage) -----------------------------------
export interface BackfillRunStats extends Record<string, unknown> {
  lookback_days?: number;
  requested_from?: string | null;
  requested_until?: string | null;
  user_windows_queried?: number;
  user_windows_skipped?: number;
  user_windows_empty?: number;
  prompts?: number;
}

export interface BackfillProgress extends BackfillRunStats {
  status: string; // idle | running | completed | partial | cancelled | failed
  users_total: number;
  users_done: number;
  prompts: number;
  messages: number;
  lookback_days: number;
  started_at: string | null;
  updated_at: string | null;
  detail: string | null;
}

export interface BackfillRun {
  id: number;
  status: string;
  started_at: string | null;
  finished_at: string | null;
  stats: BackfillRunStats | null;
}

export interface BackfillCoverage {
  earliest_covered: string | null;
  earliest_prompt: string | null;
  earliest_conversation: string | null;
  /** The calendar day ``lookback_days`` counts back to — always the same
   *  source as the figure, which the two fields above are not. */
  history_from: string | null;
  lookback_days: number | null;
  total_conversations: number;
  has_run: boolean;
  last_run_at: string | null;
}

// --- filters ------------------------------------------------------------
export interface UserOption {
  id: string;
  name: string;
  department: string | null;
  tasks: number;
}

export interface ManagerOption {
  id: string;
  name: string;
}

export interface FilterOptions {
  users: UserOption[];
  departments: string[];
  countries: string[];
  managers: ManagerOption[];
  /** Every Copilot app with activity — Cowork is one of them. The app slicer
   *  takes its choices from here rather than from a page's own payload, so the
   *  shared bar offers the same list wherever it is drawn. */
  apps: string[];
}

// --- metrics ------------------------------------------------------------
/** One run of a collection job (GET /admin/run-history). */
export interface RunRecord {
  id: number;
  /** Readable label, or the raw job_name when the kind is unrecognised. */
  kind: string;
  raw_kind: string;
  /** "throttled" is not a failure: the run worked and left a backlog because
   *  the analysis deployment is rate limited or out of quota. */
  state: "succeeded" | "running" | "throttled" | "failed" | "cancelled" | string;
  raw_status: string;
  started_at: string | null;
  finished_at: string | null;
  duration_seconds: number | null;
  error: string | null;
  stats: Record<string, unknown>;
}

/** Headline figures for a selection (GET /metrics/summary). */
export interface CoworkSummary {
  tasks: number;
  prompts: number;
  people: number;
  active_days: number;
  licensed_users: number;
  /** Share of licensed people with at least one task in range, 0..100. */
  adoption_pct: number | null;
  tasks_per_person: number | null;
  prompts_per_task: number | null;
  /** Share of tasks the person came back to with a second prompt, 0..100. */
  follow_up_pct: number | null;
  scheduled_tasks: number;
  typed_tasks: number;
  scheduled_pct: number | null;
}

/** One day of activity (GET /metrics/daily). */
export interface DailyPoint {
  date: string;
  tasks: number;
  prompts: number;
  people: number;
}

export interface PersonRow {
  user_id: string;
  name: string;
  department: string | null;
  tasks: number;
  prompts: number;
  active_days: number;
  last_task_at: string | null;
}

export interface TaskRow {
  content_available_prompts?: number;
  content_status?: string;
  conversation_id: string;
  user_id: string;
  user_name: string | null;
  department: string | null;
  /** Which Copilot app this conversation happened in — "Copilot Chat",
   *  "Cowork", "Word" and so on. Null on a row collected before the app was
   *  recorded. */
  app_name?: string | null;
  /** Whether it was handed over to Cowork. False for a question somebody typed
   *  into Copilot Chat, and the parts of a row only a handed-over task can
   *  answer — its credits and its schedule — are null when it is. */
  is_cowork?: boolean;
  /** Where the person was when they asked — "Copilot Chat at work", "Inside an
   *  Office app", "Cowork". The app says which Copilot answered; this says from
   *  where, and the two do not line up one-to-one. "Not recorded" when Graph
   *  did not stamp it. */
  surface?: string | null;
  /** The first prompt, trimmed — the task's title until analysis names it. */
  title: string | null;
  started_at: string | null;
  last_activity_at: string | null;
  prompt_count: number;
  /** Words across the prompts people typed — the size of what a viewer without
   *  the prompt-reader role is not being shown. Returned whether or not the
   *  wording is (docs/specs/access-model.md). */
  word_count?: number | null;
  /** True when this response withheld the wording, so `title` and the message
   *  text are null by design rather than missing. Present on every
   *  organisation-gated response — on each row where the response is a list —
   *  but optional here so the personal endpoints, which never redact, share
   *  the type. */
  text_hidden?: boolean;
  /** Distinct tools used; null until the audit log is matched to the task. */
  tools: number | null;
  model: string | null;
  enriched: boolean;
  kind: TaskKind | null;
  schedule_id: string | null;
  /** Brief score 1–10 for briefs the person typed; null otherwise or until analysed.
   *  The seven levers behind it each rate 0–3, or null when that lever didn't apply. */
  score: number | null;
  /** Generic label for the kind of work; scheduled runs borrow their schedule's. */
  use_case: string | null;
  /** An estimate of what this task cost in Copilot Credits. Microsoft bills
   *  credits per person per day, never per task, so there is no measured
   *  per-task figure to show. Null means the day's billing has not been
   *  collected — unknown, never nought. */
  credits: number | null;
  /**
   * How that figure was arrived at. Today's basis and the two historical ones
   * are never shown as the same thing
   * (`docs/specs/phase-8-cost-and-value.md` -> 8c.1).
   *
   * `apportioned_equally` is the only basis worked out from now on: that
   * person's billed credits for that day, shared equally between the Cowork
   * tasks they started that day. It is an estimate and must never be presented
   * as a measurement of this task.
   *
   * `matched_by_time` and `apportioned_by_working_time` are the two values
   * still stored from before prompts-only retention. Both shared a day out
   * using the timing of Copilot's replies, so neither can be worked out again.
   * They arrive under their own names — the API does not fold them into one
   * label — and both are shown the same way: the stored amount, labelled as
   * historical, never as a measurement and never as today's equal share.
   *
   * Read as a closed set on purpose. A value this build does not know is
   * treated as no basis at all: the amount still shows, with no claim about
   * where it came from.
   */
  credits_basis?: "apportioned_equally" | "matched_by_time" | "apportioned_by_working_time" | null;
  credits_note?: string | null;
}

export type Lever = "goal" | "context" | "sources" | "expectation" | "deliverable" | "guardrails" | "done_criteria";

/** How the person sounded. Carried over from the Prompt Analyser's own list
 *  (`shared/governance.py`). */
export type Sentiment = "positive" | "neutral" | "negative";

/** What a prompt asked for, as the Prompt Analyser classified it — coarser
 *  than `task_type` on purpose (`shared/governance.py`). */
export type PromptCategory = "summarise" | "create" | "draft" | "review" | "analyse" | "ask" | "transcribe";

/** Azure OpenAI's judgement of one task (in GET /metrics/tasks/{id}). */
export type TaskAnalysisDetail =
  | { status: "failed"; error: string | null; analysed_at: string | null; from_schedule: boolean }
  /** Held back, not broken: the Brief score has only been checked in English, so
   *  a brief written in something else is left unscored and says so. No later
   *  run will score it, and nothing is owed on it. `language_name` is null when
   *  the writing system is one several languages share — the characters prove it
   *  is not English without naming what it is. */
  | {
      status: "language_not_validated";
      language: string | null;
      language_name: string | null;
      /** "script" = measured from the characters. "locale" = the Copilot
       *  client's display setting, which is a setting and not the wording. */
      language_basis: "script" | "locale" | "nothing" | null;
      analysed_at: string | null;
      from_schedule: boolean;
    }
  | {
      status: "ok";
      /** Borrowed from another run of the same schedule. */
      from_schedule: boolean;
      analysed_at: string | null;
      model: string | null;
      scored: boolean;
      /** Which build of the brief-quality framework produced this row; scores
       *  aren't comparable across versions. Null on rows from before it existed. */
      framework_version?: number | null;
      score: number | null;
      /**
       * What this analysis was judged from. A string rather than a flag: it
       * names the basis instead of asserting that a reply still exists
       * anywhere, and a basis added later needs no second key.
       *
       * `"response_visible"` was recorded while Copilot's answer was still
       * being kept, so the model could read it. An explicit null is the API
       * stating that the prompt was all the model had.
       *
       * The API is expected to send this key on EVERY row of this shape,
       * null included. That is what makes an explicit null meaningful: the
       * difference between "the prompt alone" and "nobody recorded it" is the
       * whole permission to show the prose below.
       *
       * The Brief score is not affected and is still shown: it rates what the
       * person typed, which is exactly what this build keeps. The model's
       * WRITTEN notes are another matter — `summary`, `insight`,
       * `coaching_tip` and `better_prompt` may each describe or quote the
       * answer if one was in front of the model. They are shown only on an
       * explicit null; `"response_visible"`, a missing key, and a basis this
       * build has never heard of all hold them back, each with its own
       * explanation (`lib/promptsOnly.ts` -> `notesProvenance`).
       *
       * Optional in the type even so, because a legacy payload that omits it
       * must still parse — it then reads as not proven, which is the safe
       * direction. Showing a note that may quote an answer the product no
       * longer keeps would break the retention boundary itself; missing
       * coaching does not.
       */
      legacy_basis?: string | null;
      /** Unsafe prose was removed by the API, without sending its wording. */
      notes_withheld?: boolean;
      /** How many of the seven levers applied to this task. */
      levers_applied?: number | null;
      /** null = this task didn't need the lever. */
      levers: Record<Lever, number | null>;
      /** Per-lever reasoning behind the ratings above — applies, rating, reason,
       *  quote, the three checks and a tip — keyed by lever. Null until analysed.
       *  `quote` is the person's own words, so it is null for an organisation
       *  viewer without the prompt-reader role (`api/redact.py`). */
      lever_detail?: Record<string, unknown> | null;
      weakest_lever: Lever | null;
      task_type: string;
      business_function: string;
      use_case: string | null;
      data_sources: string[];
      destinations: string[];
      complexity: string;
      summary: string | null;
      /** How the person sounded across the task, or null when not judged. */
      sentiment: Sentiment | null;
      /** What this task says about the Copilot rollout — for whoever is
       *  responsible for adoption, never for the person who gave the task
       *  (that is `coaching_tip`). Null when not judged. */
      insight: string | null;
      coaching_tip: string | null;
      better_prompt: string | null;
      sensitive_info: boolean;
    };

export interface AnalysisTally {
  key: string;
  tasks: number;
  people: number;
  average_score: number | null;
}

export interface LeverSummary {
  lever: Lever;
  average: number | null;
  /** Share of scored briefs whose task needed this lever. */
  needed_pct: number | null;
  /** Briefs where this was the lever most worth improving. */
  weakest: number;
}

export interface UseCaseRow {
  use_case: string;
  tasks: number;
  people: number;
  departments: string[];
  task_type: string | null;
  business_function: string | null;
  average_score: number | null;
  scheduled: boolean;
}

/** What the scores on a report rest on: all of the work, or part of it.
 *
 *  Four things narrow it and they stack — the scope is a sample from each
 *  person, a backfill was told to analyse fewer days than it collected, the
 *  last analysis run ended owing a backlog because the Azure OpenAI deployment
 *  is rate limited or out of quota, or some briefs were not written in English.
 *  The last one is different in kind: nothing is owed on those tasks and no
 *  later run will score them. `complete` is the only field a page has to read:
 *  false means say so on screen. */
export interface AnalysisCoverage {
  analysed: number;
  awaiting: number;
  /** Share of eligible tasks that have been analysed, 0..100. */
  pct: number | null;
  scope: "everything" | "sample";
  /** Null unless the scope is a sample. */
  sample_per_week: number | null;
  analysis_backfill_days: number | null;
  /** Tasks the last run left owed. */
  backlog: number;
  /** Of those, how many were held back by rate limiting or quota. */
  waiting_for_quota: number;
  /** Briefs left unscored because the Brief score has only been checked in
   *  English. Not a backlog: no later run will score them as things stand. */
  not_validated: number;
  /** What those were written in, where we could name it. Shorter than
   *  `not_validated` when a writing system several languages share proved a
   *  brief was not English without naming its language. */
  not_validated_languages: string[];
  complete: boolean;
}

/** GET /metrics/analysis */
export interface AnalysisReport {
  analysed: number;
  scored: number;
  /** Typed briefs not analysed yet. */
  pending: number;
  coverage: AnalysisCoverage;
  /** Which build of the brief-quality framework scored the newest analysis in
   *  scope. Null when nothing in scope has been scored — a fresh installation,
   *  or a filter that matches nobody — and a page must then say nothing about a
   *  version rather than name one. Read it through `frameworkVersions` in
   *  `lib/analysis.tsx` so the mixed case below is never dropped by accident. */
  framework_version: number | null;
  /** Every distinct version among the scored analyses in scope, lowest first.
   *  Longer than one entry when the date range straddles a framework change,
   *  which is the case `framework_version` alone cannot describe honestly:
   *  scores aren't comparable across versions, so an average over two of them
   *  has to say so. Empty when nothing in scope has been scored. */
  framework_versions: number[];
  average_score: number | null;
  median_score: number | null;
  strong_pct: number | null;
  weak_pct: number | null;
  score_distribution: { score: number; tasks: number }[];
  levers: LeverSummary[];
  task_types: AnalysisTally[];
  business_functions: AnalysisTally[];
  use_cases: UseCaseRow[];
  people: {
    user_id: string;
    name: string;
    department: string | null;
    analysed: number;
    scored: number;
    average_score: number | null;
    weakest_lever: Lever | null;
  }[];
  departments: {
    department: string;
    people: number;
    analysed: number;
    scored: number;
    average_score: number | null;
  }[];
  weekly: { week: string; tasks: number; average_score: number | null }[];
  /** Whether wording was withheld — see `TaskRow.text_hidden`. */
  text_hidden?: boolean;
}

/** GET /metrics/me/analysis */
export interface PersonalAnalysis {
  user_id: string;
  analysed: number;
  scored: number;
  pending: number;
  /** Briefs held back because the Brief score hasn't been checked in their language. */
  not_validated: number;
  /** The languages those briefs were written in, where we could name them. */
  not_validated_languages: string[];
  average_score: number | null;
  org_average_score: number | null;
  /** Which build of the brief-quality framework scored this person's newest
   *  analysed brief. Scores aren't comparable across versions, and aren't
   *  comparable with the old Prompt Analyser or Cowork Insights numbers at all,
   *  so the page labels the figures with it. Null when none of their briefs has
   *  been scored, and the page then names no version at all — it used to fall
   *  back to a constant, which went on claiming version 1 whatever the rows
   *  said. */
  framework_version: number | null;
  /** Every distinct version among this person's scored briefs, lowest first.
   *  More than one when they were coached across a framework change, which is
   *  worth saying: their trend line then spans two scales. Empty when none of
   *  their briefs has been scored. */
  framework_versions: number[];
  /** The needed lever with the lowest average, when it's below 8. */
  focus_lever: Lever | null;
  levers: (LeverSummary & { org_average: number | null })[];
  use_cases: UseCaseRow[];
  /** This person's catalogue use cases and how many others do the same (counts only). */
  shared_use_cases: {
    use_case_id: string;
    name: string;
    my_tasks: number;
    my_runs: number;
    others: number;
    planned: boolean;
    route: Route | null;
    headline: string | null;
  }[];
  weekly: { week: string; tasks: number; average_score: number | null }[];
  recent: {
    conversation_id: string;
    started_at: string | null;
    title: string | null;
    /** Beside a title that may be withheld, the size of what is. */
    prompt_count: number;
    word_count?: number | null;
    score: number | null;
    weakest_lever: Lever | null;
    use_case: string | null;
    coaching_tip: string | null;
    better_prompt: string | null;
    /** See `TaskAnalysisDetail.legacy_basis`. The tip and the rewritten brief
     *  are shown only on an explicit null, which is the API stating the prompt
     *  was all the model had. `"response_visible"` and an unrecorded basis
     *  both hold them back; the score stays either way. */
    legacy_basis?: string | null;
    coaching_tip_withheld?: boolean;
  }[];
  /** Whether wording was withheld — see `TaskRow.text_hidden`. Null on
   *  `better_prompt` is not this: the rewritten brief is owner-only, so an
   *  organisation page never gets it, prompt reader or not. */
  text_hidden?: boolean;
}

export type TaskKind = "typed" | "scheduled" | "repeated" | "schedule_setup" | "likely_scheduled";

/** A recurring task, recognised from its runs (GET /metrics/schedules). */
export interface ScheduleRow {
  schedule_id: string;
  user_id: string;
  user_name: string;
  department: string | null;
  kind: "scheduled" | "repeated";
  brief: string;
  /** How much was written across this schedule's runs, for a viewer who may
   *  not read the brief. Totals, always present; words — see `TaskRow`. */
  prompt_count: number;
  word_count?: number | null;
  /** Whether the brief was withheld — see `TaskRow.text_hidden`. */
  text_hidden?: boolean;
  cadence: string;
  cadence_label: string;
  interval_hours: number | null;
  runs: number;
  first_run: string | null;
  last_run: string | null;
  active: boolean;
  has_setup: boolean;
  setup_conversation_id: string | null;
  versions: number;
  off_hours_runs: number;
  stalled_runs: number;
  tool_calls: number;
  suggestion: string | null;
  /** Estimated credits across its runs. */
  credits: number | null;
}

export interface ScheduleRun {
  conversation_id: string;
  started_at: string | null;
  local_started_at: string | null;
  off_hours: boolean;
  stalled: boolean;
  tool_calls: number | null;
  credits: number | null;
}

export interface ScheduleDetail extends ScheduleRow {
  runs_list: ScheduleRun[];
}

/** Wastage or friction the analysis found (GET /metrics/findings). */
export interface FindingRow {
  finding_id: string;
  /** The first six are stored, derived from Cowork schedules and runs.
   *  `unused_licences` is the one all-app finding on Wastage: it comes from
   *  `/metrics/findings/licences`, is counted from the licence list rather
   *  than stored, and carries no person.
   *
   *  There was a seventh, `empty_runs` — a schedule whose runs found nothing.
   *  Finding one meant reading Cowork's answer, so prompts-only retention
   *  takes it away. Rows stored before the correction stay in the database
   *  until the separately approved cleanup, and are dropped on arrival by
   *  `reportableFindings` (`lib/promptsOnly.ts`) rather than drawn or counted. */
  kind:
    | "off_hours"
    | "over_frequent"
    | "approval_fatigue"
    | "stalled"
    | "duplicate"
    | "never_ran"
    | "unused_licences";
  severity: "high" | "medium" | "low";
  user_id: string | null;
  user_name: string | null;
  department: string | null;
  schedule_id: string | null;
  conversation_id: string | null;
  headline: string | null;
  detail: string;
  suggestion: string;
  weight: number;
  evidence: Record<string, unknown> | null;
  /** Estimated credits this finding cost, where there's a figure for it. */
  credits: number | null;
  /** Present on every organisation response, whether or not anything was
   *  withheld — see `TaskRow.text_hidden`. A finding carries no wording of
   *  its own: `headline` is one of the seven hard-coded labels and `detail`
   *  is system-written, so this flag never hides either field here. */
  text_hidden?: boolean;
}

/** The governance model's judgement of one prompt — only ever on a message a
 *  person typed, and null until that prompt has been judged (null is "not
 *  judged", never "clean"). The three `contains_*` flags are the confidences
 *  below crossing the house threshold; `confidence` is sent alongside so the
 *  page can say how sure the model was (`api/metrics.py::_prompt_judgement`). */
export interface MessageJudgement {
  sentiment: Sentiment | null;
  /** Null when the model answered with something outside the seven words. */
  category: PromptCategory | null;
  contains_name: boolean;
  contains_sensitive_info: boolean;
  contains_profanity: boolean;
  /** Each 1-10, or null when the model gave nothing usable. */
  confidence: {
    name: number | null;
    sensitive_info: number | null;
    profanity: number | null;
  };
}

export interface TaskMessage {
  content_available?: boolean;
  content_status?: string;
  app_name?: string;
  app_status?: string;
  source_status?: "Both sources" | "History only" | "Audit only";
  time_basis?: string;
  message_id: string;
  kind: "prompt" | "response";
  created_at: string | null;
  text: string | null;
  text_length: number | null;
  attachment_count: number;
  /** Only set for a prompt the person typed; null when not judged. */
  judgement: MessageJudgement | null;
  friction?: {
    frustration: "present" | "absent" | "not_assessable";
    correction: "present" | "absent" | "not_assessable";
    evidence: Record<string, unknown> | null;
    classifier_version: string;
  } | null;
}

export interface TaskToolUse {
  key: string;
  group: string;
  label: string;
  raw_name: string;
  plugin_id: string | null;
  uses: number;
}

export interface TaskApprovalUse {
  action: string;
  label: string;
  requested: number;
  granted_once: number;
  granted_always: number;
  reused_grant: number;
  preempted: number;
  denied: number;
}

/** What the audit log says a task used. Null until Purview has caught up. */
export interface TaskAuditDetail {
  records: number;
  models: { key: string; label: string }[];
  tool_calls: number;
  used_skills: boolean;
  used_subagents: boolean;
  set_up_schedule: boolean;
  tools: TaskToolUse[];
  files: { name: string; direction: "created" | "provided" | "read"; file_type: string }[];
  approvals: TaskApprovalUse[];
}

export interface TaskDetail {
  task: TaskRow & {
    off_hours: boolean;
    excluded: boolean;
    local_started_at: string | null;
    schedule_label: string | null;
  };
  audit: TaskAuditDetail | null;
  analysis: TaskAnalysisDetail | null;
  messages: TaskMessage[];
  /** Whether the wording was withheld — see `TaskRow.text_hidden`. On the
   *  detail it sits here, at the top of the response, not on `task`. */
  text_hidden?: boolean;
}

/** Tools, models, approvals and files across a selection (GET /metrics/tools). */
export interface ToolsReport {
  coverage: { tasks: number; enriched: number; pct: number | null };
  tool_calls: number;
  files_created: number;
  approvals_requested: number;
  approvals_reused: number;
  tasks_with_skills: number;
  tasks_with_subagents: number;
  groups: { group: string; tasks: number; people: number; uses: number }[];
  tools: {
    key: string;
    group: string;
    label: string;
    plugin_id: string | null;
    tasks: number;
    people: number;
    uses: number;
  }[];
  models: { key: string | null; label: string; tasks: number; people: number }[];
  approvals: (TaskApprovalUse & { tasks: number })[];
  files: { file_type: string; created: number; read: number }[];
}

/** The signed-in person's own activity (GET /metrics/me/summary). */
export interface PersonalSummary {
  user_id: string;
  name: string;
  tasks: number;
  prompts: number;
  active_days: number;
  prompts_per_task: number | null;
  follow_up_pct: number | null;
  scheduled_tasks: number;
  typed_tasks: number;
  first_task_at: string | null;
  last_task_at: string | null;
  org_tasks_per_person: number | null;
  org_prompts_per_task: number | null;
  org_follow_up_pct: number | null;
  /** Whether wording was withheld — see `TaskRow.text_hidden`. Set on
   *  /metrics/personal/{id}, which is organisation-gated; the signed-in
   *  person's own /metrics/me/summary is never redacted. */
  text_hidden?: boolean;
}

/** One row of the tenant users listing (GET /metrics/users). */
export interface DirectoryUser {
  content_available_prompts?: number;
  activity_recorded?: boolean;
  activity_status?: string;
  user_id: string;
  user_principal_name: string | null;
  display_name: string | null;
  job_title: string | null;
  department: string | null;
  company_name: string | null;
  office_location: string | null;
  country: string | null;
  manager_name: string | null;
  user_type: string | null;
  has_copilot_license: boolean;
  /** Every Copilot app, not Cowork alone. */
  conversations: number;
  prompts: number;
  /** How many different Copilot apps this person has been seen using. */
  apps_used: number;
  last_used_at: string | null;
  /** The Cowork subset of `conversations`, kept so this page and the task
   *  pages can be read against each other rather than appearing to disagree. */
  tasks: number;
  last_task_at: string | null;
}

export interface Freshness {
  tasks: number;
  messages: number;
  prompts: number;
  users: number;
  earliest: string | null;
  latest: string | null;
  last_run_at: string | null;
  last_run_status: string | null;
}

/** Customer branding (docs/specs/customer-branding.md).
 *
 *  Ramps are keyed by stop number AS A STRING. JSON object keys are strings;
 *  `Record<number, string>` type-checks here and then indexes wrong at runtime. */
export interface Branding {
  org_display_name: string | null;
  brand_primary_hex: string | null;
  ramp_light: Record<string, string>;
  ramp_dark: Record<string, string>;
  /** True when we brightened the dark accent to reach 4.5:1. Told to the admin. */
  dark_accent_lifted: boolean;
  dark_accent_contrast: number | null;
  /** White text on the sign-in gradient would fail AA, so use deeper stops. */
  gradient_needs_deepening: boolean;
  has_logo_light: boolean;
  has_logo_dark: boolean;
  logo_light_url: string | null;
  logo_dark_url: string | null;
  /** Render the light logo on a white panel when it sits on a dark surface. */
  logo_light_needs_plate: boolean;
}

export interface BrandingAdmin extends Branding {
  logo_light_bytes: number | null;
  logo_dark_bytes: number | null;
  updated_at: string | null;
  updated_by: string | null;
}

export interface RampPreview {
  ramp_light: Record<string, string>;
  ramp_dark: Record<string, string>;
  light_accent_contrast: number;
  dark_accent_contrast: number;
  dark_accent_lifted: boolean;
  gradient_needs_deepening: boolean;
}

// --- use cases, opportunities and patterns (phase 5) ---------------------
export type Route =
  | "cowork_skill"
  | "copilot_studio_agent"
  | "foundry_agent"
  | "power_automate"
  | "existing_feature"
  | "leave_as_is";

export type Trend = "new" | "growing" | "steady" | "declining" | "quiet";
export type Decision = "open" | "considering" | "planned" | "dismissed";

/** One catalogue entry's usage in a selection. */
export interface CatalogueRow {
  use_case_id: string;
  name: string;
  description: string | null;
  task_type: string | null;
  business_function: string | null;
  people: number;
  departments: string[];
  /** Which Copilot apps this use case happens in, commonest first. */
  apps: string[];
  /** How many of its conversations were handed over to Cowork. Nought means
   *  nobody delegates this work — people are typing a question and reading the
   *  answer — so the Cowork routes are not honest answers for it. */
  cowork_tasks: number;
  tasks: number;
  typed: number;
  scheduled_runs: number;
  schedules: number;
  average_score: number | null;
  sources: string[];
  destinations: string[];
  trend: Trend;
  first_seen: string | null;
  last_seen: string | null;
  credits: number | null;
  credits_per_month: number | null;
}

/** GET /metrics/use-cases */
export interface CatalogueReport {
  min_people: number;
  /** model | fallback (one entry per label) | mixed | empty */
  catalogue: string;
  unplaced_labels: number;
  use_cases: (CatalogueRow & { candidate: boolean; route: Route | null; decision: Decision | null })[];
  /** Whether wording was withheld — see `TaskRow.text_hidden`. */
  text_hidden?: boolean;
}

export interface OpportunityDetail {
  /** ok | failed | pending (a decision recorded before the first assessment) */
  status: string;
  error: string | null;
  analysed_at: string | null;
  model: string | null;
  route: Route | null;
  route_reason: string | null;
  alternative_route: Route | null;
  alternative_reason: string | null;
  headline: string | null;
  proposal: string | null;
  shared_part: string | null;
  personal_part: string | null;
  existing_feature: string | null;
  benefit: string | null;
  effort: "low" | "medium" | "high" | null;
  confidence: "low" | "medium" | "high" | null;
  evidence: Record<string, unknown> | null;
  decision: Decision;
  decision_note: string | null;
  decided_by: string | null;
  decided_at: string | null;
}

/** GET /metrics/use-cases/{id} */
export interface UseCaseDetail extends CatalogueRow {
  labels: string[];
  people_list: {
    user_id: string;
    name: string;
    department: string | null;
    typed: number;
    scheduled_runs: number;
    last_task_at: string | null;
  }[];
  weekly: { week: string; tasks: number; people: number }[];
  recent_tasks: TaskRow[];
  opportunity: OpportunityDetail | null;
  /** Whether wording was withheld — see `TaskRow.text_hidden`. The recent
   *  tasks carry their own counts, so the page can say how much it is not
   *  showing. */
  text_hidden?: boolean;
}

/** GET /metrics/opportunities */
export interface OpportunitiesReport {
  min_people: number;
  routes: Partial<Record<Route, number>>;
  dismissed: number;
  items: (CatalogueRow & { below_threshold: boolean; opportunity: OpportunityDetail | null })[];
  /** Whether wording was withheld — see `TaskRow.text_hidden`. An
   *  opportunity's evidence holds people's verbatim opening prompts. */
  text_hidden?: boolean;
}

/** GET /metrics/patterns */
export interface PatternsReport {
  heatmap: { day: number; day_label: string; hour: number; typed: number; scheduled: number }[];
  departments: {
    department: string;
    licensed: number;
    active: number;
    adoption_pct: number | null;
    tasks: number;
    average_score: number | null;
  }[];
  trends: Record<"new" | "growing" | "declining", {
    use_case_id: string;
    name: string;
    people: number;
    tasks: number;
    first_seen: string | null;
    last_seen: string | null;
  }[]>;
}

// --- cost and credits (phase 6) -----------------------------------------
export interface CreditPrice {
  price: number | null;
  currency: string | null;
  /** settings | implied (Azure spend ÷ pay-as-you-go credits) | list (Microsoft's US$0.01) */
  source: "settings" | "implied" | "list" | null;
}

/** Which of the three limits runs out first for one person. */
export type LimbKind = "personal" | "policy" | "pool";

/**
 * Where the credit figures came from and how current Microsoft says they are.
 *
 * `collected: false` means nothing has been read from Microsoft yet — never
 * that nothing was spent.
 */
export interface CreditsSource {
  collected: boolean;
  /** The preview-API warning, shown on every screen carrying a credits figure. */
  note: string;
  month: string | null;
  /** The four measured funding classes, in order, shown as rows and never summed. */
  funding: {
    funding_class: string;
    label: string;
    detail: string;
    credits: number | null;
    unit: string | null;
    /** False when Microsoft did not report this class at all. */
    reported: boolean;
    partial: boolean;
    note: string | null;
  }[];
  /** Microsoft's own watermark on the funding figures, not when we fetched them. */
  funding_as_of: string | null;
  balance: {
    billing_method: string;
    label: string;
    purchased: number | null;
    consumed: number | null;
    remaining: number | null;
    unit: string | null;
    /** Microsoft's watermark on this balance. */
    as_of: string | null;
    partial: boolean;
    note: string | null;
  }[];
  balance_as_of: string | null;
  /** The last day Microsoft has finished reporting per-person use for. */
  through: string | null;
  failed_reads: number;
  /** How the per-task figures were arrived at. Both buckets are estimates:
   *  Microsoft bills credits per person per day, so no per-task figure is ever
   *  a measurement. `estimated_*` are today's equal day shares; `legacy_*` are
   *  amounts stored under the old scheme, which read the timing of Copilot's
   *  replies and cannot be worked out again, kept exactly as recorded and
   *  labelled historical. */
  task_basis: {
    estimated_tasks: number;
    estimated_credits: number;
    legacy_tasks: number;
    legacy_credits: number;
    /** True when the legacy bucket holds estimates rather than anything that
     *  was ever measured — which it always is, and is sent so no reader has to
     *  take that on trust. */
    legacy_estimate: boolean;
    unit: string | null;
  };
}

/** What one person has left this month. Always an estimate, and says so. */
export interface RemainingCredits {
  credits: number | null;
  unit: string | null;
  /** Which limit binds: personal, policy, pool, or none of them. */
  binds: LimbKind | null;
  estimate: boolean;
  detail: string | null;
  period_start: string | null;
  through: string | null;
  notes: string[];
  policy: { basis: "selected_groups" | "all_users" | "none"; ambiguous: boolean; detail: string | null };
  limbs: {
    kind: LimbKind;
    label: string;
    limit: number | null;
    used: number | null;
    headroom: number | null;
    unit: string | null;
    as_of: string | null;
    /** True when the cap came from an all-users policy rather than this person's group. */
    inferred: boolean;
    /** True when there is no such limit — absent, never infinite. */
    absent: boolean;
    unreadable: boolean;
    detail: string | null;
  }[];
}

export interface CostReport {
  price: CreditPrice & { months: { month: string; spend: number; paygo_credits: number; price: number }[] };
  credits: number;
  cost: number | null;
  tasks: number;
  people: number;
  /** Whether wording was withheld — see `TaskRow.text_hidden`. */
  text_hidden?: boolean;
  credits_per_task: number | null;
  credits_per_person: number | null;
  off_hours_credits: number;
  by_kind: Partial<Record<TaskKind, number>>;
  people_rows: {
    user_id: string;
    name: string;
    department: string | null;
    credits: number;
    tasks: number;
    credits_per_task: number | null;
    scheduled_pct: number | null;
    cost: number | null;
    /** An estimate of what this person has left this month. */
    remaining: number | null;
    remaining_unit: string | null;
    binds: LimbKind | null;
    /** True when the binding cap was inferred from an all-users policy. */
    remaining_inferred: boolean;
  }[];
  departments: {
    department: string;
    credits: number;
    tasks: number;
    people: number;
    credits_per_person: number | null;
    cost: number | null;
  }[];
  use_cases: {
    use_case_id: string;
    name: string;
    people: number;
    tasks: number;
    credits: number;
    credits_per_month: number | null;
    cost: number | null;
  }[];
  schedules: {
    schedule_id: string;
    user_name: string;
    cadence_label: string;
    brief: string | null;
    runs: number;
    credits: number | null;
    cost: number | null;
  }[];
  monthly: { month: string; credits: number; azure_copilot: number | null; azure_other: number | null }[];
  azure: {
    currency: string | null;
    from: string | null;
    to: string | null;
    copilot_total: number;
    other_total: number;
    daily: { date: string; copilot: number; other: number }[];
    groups: { resource_group: string; meter_category: string; cost: number; copilot: boolean }[];
    configured: boolean;
  };
  credits_source: CreditsSource;
}

export interface PersonalCosts {
  credits: number;
  cost: number | null;
  tasks: number;
  credits_per_task: number | null;
  org_credits_per_person: number | null;
  org_credits_per_task: number | null;
  schedules: CostReport["schedules"];
  use_cases: CostReport["use_cases"];
  price: CostReport["price"];
  remaining: RemainingCredits;
  credits_source: CreditsSource;
}

export interface CostStatus {
  azure_rows: number;
  azure_from: string | null;
  azure_to: string | null;
  price: CostReport["price"];
}

export interface AzureCostTest {
  ok: boolean;
  detail: string | null;
  subscriptions: {
    subscription_id: string;
    ok: boolean;
    rows?: number;
    copilot_rows?: number;
    meter_categories?: string[];
    detail?: string;
  }[];
}

/** GET /metrics/me/comparison — you, your team and your organisation. */
export interface GroupFigures {
  average_score: number | null;
  levers: Record<Lever, number | null>;
  tasks_per_person: number | null;
  credits_per_task: number | null;
}

export interface UseCaseBoardRow {
  use_case_id: string;
  name: string;
  people: number;
  tasks: number;
  /** The viewer does this too. */
  you: boolean;
}

export interface PersonalComparison {
  mine: GroupFigures;
  team: GroupFigures | null;
  team_label: string | null;
  team_state: "shown" | "too_small" | "unknown";
  team_peers: number;
  organisation: GroupFigures | null;
  organisation_state: "shown" | "too_small";
  org_peers: number;
  min_team_peers: number;
  team_use_cases: UseCaseBoardRow[];
  org_use_cases: UseCaseBoardRow[];
}

/** GET /metrics/me/use-cases/{id}/suggested-prompt */
export interface SuggestedPrompt {
  use_case_id: string;
  name: string;
  prompt: string;
  tips: string[];
  people: number;
  based_on: number;
}

// --- executive pages: totals and trends, nobody named ------------------
export interface ExecDepartment {
  department: string;
  /** Present on the folded "Smaller departments" row: how many were folded. */
  departments?: number;
}

export interface ExecAdoption {
  licensed_users: number;
  weekly: { week: string; people: number; typed: number; scheduled: number; adoption_pct: number | null }[];
  departments: (ExecDepartment & {
    licensed: number;
    active: number;
    tasks: number;
    adoption_pct: number | null;
    average_score: number | null;
  })[];
  trends: Record<"new" | "growing" | "declining", { name: string; people: number; tasks: number }[]>;
  min_group: number;
  /** A use case is named only when at least this many people do it. */
  use_case_min_people: number;
}

export interface ExecCosts {
  price: CostReport["price"];
  credits: number;
  cost: number | null;
  tasks: number;
  people: number;
  credits_per_task: number | null;
  credits_per_person: number | null;
  off_hours_credits: number;
  by_kind: Record<string, number>;
  monthly: CostReport["monthly"];
  departments: (ExecDepartment & {
    credits: number;
    tasks: number;
    people: number;
    credits_per_person: number | null;
    cost: number | null;
  })[];
  use_cases: { name: string; people: number; tasks: number; credits: number; cost: number | null; credits_per_month: number | null }[];
  azure: Omit<CostReport["azure"], "daily">;
  min_group: number;
  use_case_min_people: number;
}

/** One figure against the same figure in the window before it.
 *
 *  `points` says which kind of comparison it is. A figure that is itself a
 *  percentage moves by percentage *points* — `change` is the difference and
 *  `change_pct` is null — and calling a move from 20% to 25% "up 25%" is the
 *  oldest wrong sentence in reporting. Everything else moves by a percentage,
 *  carried in `change_pct`.
 *
 *  `direction` and `mark` always travel together: the word and the shape are
 *  the status, and colour may be added on top but never instead
 *  (`standards/ux.md`). */
export interface Movement {
  value: number | null;
  previous: number | null;
  change: number | null;
  change_pct: number | null;
  points: boolean;
  direction: string;
  mark: string;
}

/** One line of the briefing. `text` is a finished sentence from the server and
 *  the page must render it as it stands — rebuilding one from `movement` would
 *  be a second set of words nobody tested. */
export interface BriefingSentence {
  text: string;
  measure: string | null;
  movement: Movement | null;
}

/** One headed group of sentences. A section with nothing to say is still sent,
 *  with `available: false` and a `note` saying why, because a section that
 *  silently vanished would look the same as one that collapsed to nothing. */
export interface BriefingSection {
  key: string;
  title: string;
  available: boolean;
  note: string | null;
  sentences: BriefingSentence[];
}

/** One of the four figures across the top of the briefing, with the movement
 *  behind it. Every one is a figure a section below also reports, so a tile can
 *  never say something the sentences contradict. `value` is null where there is
 *  genuinely nothing — no licences means no adoption percentage, and a zero
 *  there would be a measurement nobody took. */
export interface BriefingFigure {
  key: string;
  label: string;
  value: number | null;
  /** Written straight after the figure: "%" or " out of 10". */
  unit: string | null;
  movement: Movement;
}

/** One month of a briefing chart. `starts_window` marks the calendar month the
 *  current window opens in — not every month inside it, because a thirty-day
 *  window rarely starts on the first, so that month holds days from both
 *  windows. The chart draws a divider there and says so in words. */
export interface BriefingMonth {
  month: string;
  conversations?: number;
  people?: number;
  credits?: number;
  starts_window: boolean;
}

/** One bar of a comparison chart: a name, this window, and the one before. */
export interface BriefingPair {
  name: string;
  now: number;
  /** Null where the earlier window cannot be compared — a department that was
   *  under the size we will name then, and so was totalled away rather than
   *  measured at zero. No bar is drawn for it. */
  was: number | null;
}

/** Every series the briefing draws, keyed by the section it sits beside. Built
 *  server-side from the figures the sentences already report (`api/briefing.py`)
 *  — the page draws them and never aggregates. */
export interface BriefingCharts {
  months_note: string;
  adoption: BriefingMonth[];
  volume: BriefingMonth[];
  apps: BriefingPair[];
  departments: BriefingPair[];
  departments_note: string;
  cowork: BriefingPair[];
  quality: {
    levers: { name: string; average: number | null }[];
    levers_out_of: number;
    weekly: { week: string; score: number | null }[];
    weekly_out_of: number;
  };
  cost: BriefingMonth[];
}

/** The executive briefing (GET /metrics/exec/briefing).
 *
 *  Every sentence is assembled server-side from measured figures and the fixed
 *  thresholds in `thresholds`; no model writes any of it (`api/briefing.py`). */
export interface ExecBriefing {
  has_data: boolean;
  window: { from: string; to: string; days: number } | null;
  previous: { from: string; to: string; days: number } | null;
  collected_to: string | null;
  min_group: number;
  thresholds: {
    window_days: number;
    moves: { at_least: number | null; word: string; mark: string }[];
    adoption: { at_least: number; phrase: string }[];
    score: { at_least: number; phrase: string }[];
    min_app_conversations: number;
    min_group: number;
  };
  headline: BriefingSentence | null;
  figures: BriefingFigure[];
  sections: BriefingSection[];
  /** Null only when there is no window to brief on at all. */
  charts: BriefingCharts | null;
}

/** How Cowork use splits up (GET /metrics/breakdown, /metrics/exec/breakdown). */
export interface Breakdown {
  kinds: { key: string; tasks: number }[];
  task_types: { key: string; tasks: number }[];
  business_functions: { key: string; tasks: number }[];
  levers: { lever: Lever; average: number | null }[];
  scored: number;
  use_cases: { name: string; tasks: number; people: number }[];
  departments: { department: string; tasks: number; people: number; credits: number; departments?: number }[];
  /** Organisation view only: the executive cut names nobody. */
  people?: { user_id: string; name: string; department: string | null; tasks: number; credits: number }[];
  has_credits: boolean;
  min_group: number;
  /** Executive cut only: a use case is named only when at least this many people do it. */
  use_case_min_people?: number;
}

/** Use of every Copilot app (GET /metrics/usage).
 *
 *  The one report that is not Cowork-only: Cowork is one app among them
 *  (`api/usage.py`). `monthly` rows carry a column per app name, keyed by the
 *  names in `apps`, so the chart can stack them without aggregating anything. */
export interface UsageReport {
  summary: {
    conversations: number;
    prompts: number;
    people: number;
    apps_used: number;
    active_days: number;
    licensed_users: number;
    licensed_active: number;
    adoption_pct: number | null;
    conversations_per_person: number | null;
    prompts_per_conversation: number | null;
    cowork_conversations: number;
    cowork_pct: number | null;
    typed_prompts: number;
    system_prompts: number;
  };
  apps: {
    app_name: string;
    conversations: number;
    prompts: number;
    people: number;
    share_pct: number | null;
    first_date: string | null;
    last_date: string | null;
  }[];
  /** Every app ever collected, for the app slicer — not only the ones in this
   *  selection, so narrowing can never remove a choice. */
  app_names: string[];
  monthly: ({ month: string; conversations: number; people: number } & Record<string, number | string>)[];
  /** Successful interaction-read spans, not activity dates or old watermarks.
   * Population: current licence holders plus selected activity owners. */
  monthly_coverage: {
    month: string;
    state: "complete" | "partial" | "unverified";
    selection_partial: boolean;
    people: number;
    covered: number;
    partial: number;
    unverified: number;
  }[];
  engagement: { bucket: string; people: number; conversations: number }[];
  departments: {
    department: string;
    conversations: number;
    prompts: number;
    people: number;
    apps_used?: number;
    /** Only on the folded "Smaller departments" row. */
    departments?: number;
  }[];
  min_group: number;
}

/** Monthly prompt and conversation counts by surface (GET /metrics/usage/app-trends). */
export interface AppTrendReport {
  rows: { month: string; app_name: string; prompts: number; conversations: number }[];
  monthly_coverage: UsageReport["monthly_coverage"];
}

/** Per-person use across every Copilot app (GET /metrics/usage/people). */
export interface UsagePeople {
  total: number;
  rows: {
    user_id: string;
    name: string;
    department: string | null;
    job_title: string | null;
    country: string | null;
    conversations: number;
    prompts: number;
    apps_used: number;
    active_days: number;
    cowork_conversations: number;
    last_used_at: string | null;
  }[];
}

/** One group's Copilot use with its own adoption (`api/usage.py::rollup`).
 *
 *  The rows are the union of two populations — groups with activity, and groups
 *  holding a licence — so a group that holds licences and used nothing is a row
 *  of zeros rather than a missing row. `adoption_pct` is already 0..100: format
 *  it with `sharePct`; never infer the scale from the value.
 *
 *  The group's own name arrives under a different key on each table
 *  ("office", "country", "department", "manager"), so the key is a parameter. */
export type RollupRow<Key extends string> = {
  conversations: number;
  prompts: number;
  people: number;
  apps_used: number;
  /** People in this group holding a Copilot licence today. */
  licensed: number;
  /** Of those, how many used any Copilot app in the selection. */
  licensed_active: number;
  adoption_pct: number | null;
  conversations_per_person: number | null;
  last_used_at: string | null;
} & { [K in Key]: string };

/** Where Copilot is used from (GET /metrics/where-used).
 *
 *  Two different questions, deliberately not blended: `surfaces` is where the
 *  person was when they asked, and `offices`/`countries` are where the
 *  directory says that person *sits* — never where the session came from. There
 *  is no device, network or map location anywhere in the data (`api/surfaces.py`). */
export interface WhereUsed {
  summary: {
    conversations: number;
    people: number;
    prompts: number;
    /** Named surfaces, offices, countries and languages — the "not recorded"
     *  row is a directory gap, so it is never counted as one of them. */
    surfaces: number;
    offices: number;
    countries: number;
    languages: number;
    conversations_without_office: number;
    office_coverage_pct: number | null;
    conversations_without_country: number;
    country_coverage_pct: number | null;
    /** Counted from the messages, not the conversation totals above. */
    prompts_counted: number;
    prompts_with_language: number;
    language_coverage_pct: number | null;
    busiest_surface: string | null;
  };
  surfaces: {
    surface: string;
    conversations: number;
    prompts: number;
    people: number;
    share_pct: number | null;
    first_date: string | null;
    last_date: string | null;
  }[];
  offices: RollupRow<"office">[];
  countries: RollupRow<"country">[];
  languages: {
    /** The tag as the client sent it, tidied — null when none was recorded. */
    locale: string | null;
    language: string;
    prompts: number;
    people: number;
    share_pct: number | null;
  }[];
}

/** Who is getting the most out of Copilot (GET /metrics/leaderboards).
 *
 *  Organisation view only, and never on an executive page: a ranked list of
 *  named groups is the opposite of the executive cut's promise
 *  (`api/leaderboards.py`). `totals` is how many groups each board has in all,
 *  so a board cut to `limit` rows can say what it is not showing. */
export interface Leaderboards {
  departments: RollupRow<"department">[];
  offices: RollupRow<"office">[];
  /** Keyed on the manager's id, because two people can share a display name. */
  managers: (RollupRow<"manager"> & { manager_id: string })[];
  people: UsagePeople["rows"];
  totals: {
    departments: number;
    offices: number;
    managers: number;
    people: number;
  };
  limit: number;
}

/** Licence holders with nothing recorded in the selection
 *  (GET /metrics/laggards).
 *
 *  "Nothing recorded" means nothing in the dates the page is showing — there is
 *  no window baked into the server, so with no dates chosen it means never
 *  (`api/laggards.py`). `window` is what the page needs to say which of those
 *  two questions it is currently answering.
 *
 *  `last_used_at` and `days_since_last` are all-time and unfiltered on purpose:
 *  narrowed by the selection that defines "used nothing" they would always be
 *  null. `null` there means this person has no recorded use at all. */
export interface LaggardsReport {
  summary: {
    licensed: number;
    /** Licence holders with nothing in the selection. Always the whole count,
     *  even when `people` has been cut to the page's row limit. */
    unused: number;
    unused_pct: number | null;
    /** Of those, the ones with no recorded use ever. */
    never_used: number;
    /** The rest: they used Copilot once and have stopped. */
    lapsed: number;
  };
  people: {
    user_id: string;
    name: string;
    department: string | null;
    office: string | null;
    job_title: string | null;
    country: string | null;
    conversations_ever: number;
    last_used_at: string | null;
    days_since_last: number | null;
  }[];
  /** The usual group rollup plus the figure this page is for: licence holders
   *  in the group who used nothing. Ranked by it, not by adoption. */
  departments: (RollupRow<"department"> & { unused: number; unused_pct: number | null })[];
  offices: (RollupRow<"office"> & { unused: number; unused_pct: number | null })[];
  window: { date_from: string | null; date_to: string | null; all_time: boolean };
}

/** Quiet people matched with a busy colleague (GET /metrics/coaching-pairs).
 *
 *  The thresholds travel in the payload rather than being repeated in the page,
 *  so what the reader is told is what the server actually did. Groups smaller
 *  than `min_group` are not paired — a group that size has no meaningful
 *  average — and neither are groups where nobody used anything; both are
 *  counted in `summary` so the page can say so instead of quietly dropping
 *  them. A coach is matched with at most `max_per_coach` people, and anybody
 *  left over after that is in `unpaired`. */
export interface CoachingPairs {
  group_by: "department" | "manager" | "office";
  metric: "prompts" | "conversations";
  min_group: number;
  /** Quiet means under this share of the group's average use per licence holder. */
  quiet_share_pct: number;
  max_per_coach: number;
  summary: {
    licensed: number;
    groups: number;
    groups_with_pairs: number;
    licensed_groups: number;
    leaders: number;
    pairs: number;
    quiet: number;
    unpaired: number;
    small_groups: number;
    groups_without_a_coach: number;
    /** Groups big enough and active enough to pair, where nobody was quiet. */
    groups_with_nobody_quiet: number;
    /** People whose directory record does not say which group they are in.
     *  Never paired: two people who share only a blank field are strangers. */
    ungrouped: number;
  };
  groups: {
    group: string;
    group_id: string;
    licensed: number;
    active: number;
    adoption_pct: number | null;
    prompts: number;
    conversations: number;
    average: number | null;
    threshold: number | null;
    coaches: { user_id: string; name: string; conversations: number; prompts: number }[];
    pairs: {
      user_id: string;
      name: string;
      conversations: number;
      job_title: string | null;
      department: string | null;
      prompts: number;
      last_used_at: string | null;
      coach_user_id: string;
      coach_name: string;
      coach_job_title: string | null;
      coach_department: string | null;
      coach_conversations: number;
      coach_prompts: number;
      coach_last_used_at: string | null;
      gap: number;
    }[];
    quiet: number;
    unpaired: number;
  }[];
}

/** Copilot subscription seats over time (GET /metrics/licences).
 *
 *  Every figure here is already summed across the day's subscriptions: a
 *  tenant holding two Copilot SKUs writes two rows for one day, and the server
 *  adds them up so the page never shows one subscription as if it were the
 *  tenant (`api/licences.py`).
 *
 *  `history` only holds days that were actually collected. A missing day is
 *  missing, not zero — `summary.days_missing` counts them so the page can say
 *  the line is drawn across gaps rather than letting a reader take the join as
 *  a measurement. */
export interface LicenceReport {
  history: {
    date: string;
    /** Seats paid for. */
    seats: number;
    /** Seats handed out to somebody. */
    assigned: number;
    unassigned: number;
    suspended: number;
    warning: number;
    locked_out: number;
    /** How many subscriptions were recorded that day. */
    subscriptions: number;
    assigned_pct: number | null;
  }[];
  /** The subscriptions recorded on the latest day in the window, biggest
   *  first. A row collected before the subscription id was stored comes back
   *  named "Not recorded" with `recorded: false`, rather than being dropped —
   *  dropped, its seats would be missing from a breakdown sitting under a
   *  total that still counted them. */
  subscriptions: {
    sku_id: string | null;
    name: string;
    recorded: boolean;
    seats: number;
    assigned: number;
    unassigned: number;
    assigned_pct: number | null;
    status: string | null;
  }[];
  summary: {
    /** The day these figures were collected, which is not necessarily today. */
    as_at: string | null;
    seats: number;
    assigned: number;
    unassigned: number;
    assigned_pct: number | null;
    suspended: number;
    warning: number;
    locked_out: number;
    subscriptions: number;
    /** Movement from the first collected day in the window to the last. */
    seats_change: number;
    assigned_change: number;
    window_from: string | null;
    days_recorded: number;
    days_missing: number;
    /** Where the record itself begins and ends, whatever window is chosen. */
    history_from: string | null;
    history_to: string | null;
    /** People Graph says hold Copilot with the plan switched on. Not the same
     *  question as `assigned`: a seat consumed inside a bundle with Copilot
     *  switched off is on the invoice and is nobody's licence. */
    holders: number;
    holders_gap: number;
    /** The day the holder count was taken — always the last collection, never
     *  the end of the chosen window, because the directory snapshot is wiped
     *  and rewritten each sync and keeps no history. */
    holders_as_at: string | null;
    /** True only when that day is the same day as the seat figures, which is
     *  the only time the gap between them means anything. */
    holders_comparable: boolean;
  };
}

/** One reference item from the research catalogue — id, publisher, title and URL. */
export interface ReferenceItem {
  id: string;
  publisher: string;
  title: string;
  url: string;
}

/** A group of related references, keyed and labelled for display. */
export interface ReferenceGroup {
  key: string;
  label: string;
  references: ReferenceItem[];
}

/** GET /metrics/references — the research catalogue shipped inside the image
 *  (docs/research/references.json). Groups are ordered: Microsoft / Model providers
 *  / Research papers. `checked` is the timestamp when somebody last opened every link,
 *  or null if the file could not be read. `coaching` is the subset linked from the
 *  coaching pages, Microsoft's own guidance first. */
export interface References {
  checked: string | null;
  count: number;
  groups: ReferenceGroup[];
  coaching: ReferenceItem[];
}

/** Feedback on a single conversation for coaching analysis (GET /metrics/me/coaching-feedback). */
export interface CoachingFeedbackRow {
  conversation_id: string;
  useful: boolean;
}
