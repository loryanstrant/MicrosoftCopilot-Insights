import { copilotAppOptions } from "../lib/copilotApps";
import MultiSelect from "./MultiSelect";
import ReportFilters from "./ReportFilters";
import { namedOptions } from "../lib/filterOptions";
import { useFilters } from "../filters/FiltersContext";
import { fmtDate } from "../lib/format";
import { KIND_LABEL } from "../lib/kinds";
import type { TaskKind } from "../api/types";

const KIND_OPTIONS = (["typed", "scheduled", "likely_scheduled", "repeated", "schedule_setup"] as TaskKind[]).map(
  (k) => ({ value: k, label: KIND_LABEL[k] }),
);

/** How much of the page the Copilot app choice actually changes.
 *
 *  Every page's request carries the choice since phase 7b, but not every page
 *  can honour it: Schedules, Wastage, Tools & models and the credit figures
 *  account for work somebody handed over to Cowork, and a question typed into
 *  Copilot Chat has no schedule, no tool run and no credit. Those pages ignore
 *  the choice rather than emptying — an empty Schedules page reads as "nobody
 *  has a schedule".
 *
 *  `cowork` hides the slicer rather than disabling it
 *  (``docs/specs/phase-7-every-app.md``: "the app slicer is not shown. Hiding
 *  it is the honest option: showing it disabled invites the question 'why', and
 *  showing it live would promise a cut the page cannot make"). The note is then
 *  only needed when a choice made somewhere else is still active, because the
 *  *Reset* count includes it and an active filter the page ignores is the one
 *  thing ``docs/parity.md`` row 33 forbids. */
export type AppScope = "all" | "cowork" | "mixed";

const SCOPE_NOTE: Record<AppScope, string | null> = {
  all: null,
  cowork:
    "This page counts Cowork tasks only, so the Copilot app choice you made elsewhere doesn't change it.",
  mixed:
    "The Copilot app choice changes the every-app figures here. The Cowork sections count Cowork tasks whichever apps you pick.",
};

/** What the page's rows are, which is what decides whether *Task type* can bite.
 *
 *  The app slicer above has a scope because some pages count Cowork only. The
 *  *Task type* slicer needs the same treatment for a different reason: it reads
 *  `conversation_insights.kind`, which is a property of **one conversation**.
 *  Two pages list something else — Schedules lists rows from `schedules` and
 *  Wastage lists rows from `findings` — and neither table has a task type on it
 *  to filter by. So `api/metrics.py`'s `schedules_list` and `findings_list`
 *  use `_owner_conditions` for person slicers and ignore task type. Schedules
 *  also applies its run-span date window in `api/schedules.py`; the task-type
 *  chooser previously sat in the bar on both pages doing nothing at all.
 *
 *  Hidden rather than disabled or made live, for the reasons already settled for
 *  the app slicer (``docs/specs/phase-7-every-app.md``). Made live it would have
 *  to invent a join: a finding about a whole schedule is not "typed" or
 *  "scheduled", and the one finding with money attached to it — the licences
 *  nobody is using — is about the tenant and belongs to no conversation at all,
 *  so any condition here would quietly drop it. On Schedules it would also
 *  contradict the page's own controls, which already cut on that axis: the
 *  *When* column shows each schedule's cadence and the checkbox under the table
 *  takes in the briefs people repeat by hand.
 *
 *  `conversations` is every other page, where the chooser works and is shown. */
export type RowSubject = "conversations" | "schedules" | "findings" | "observed-prompts";

const KIND_NOTE: Record<RowSubject, string | null> = {
  conversations: null,
  "observed-prompts":
    "Source comparison does not use the task type you chose elsewhere: metadata-only prompts have no task type. Reset the filters to clear that carried choice.",
  schedules:
    "This page lists schedules rather than single tasks, so the task type you chose elsewhere doesn't change it. The checkbox above the table takes in the briefs people repeat by hand.",
  findings:
    "These findings are about whole schedules and about licences rather than single tasks, so the task type you chose elsewhere doesn't change them.",
};

/** Wastage's dates narrow only its unused-licence figure, not stored findings.
 *  Schedules now honours the range through its own endpoint (api/schedules.py),
 *  using the same UTC days as the conversation pages. Its page explains that
 *  the window selects schedules while their row totals keep all their runs. */
const DATE_NOTE: Record<RowSubject, string | null> = {
  conversations: null,
  "observed-prompts": null,
  schedules: null,
  findings:
    "The dates change the unused-licence figure. The other findings describe how things stand now, from the most recent analysis, so the dates don't change them.",
};

// Global slicer bar: date range, person and org dimensions, the Copilot app,
// and a reset. Dimensions with no values in the data are hidden.
export default function FilterBar({
  showPeople = true,
  appScope = "all",
  appOptions,
  subject = "conversations",
  afterDates,
  extraFilters,
  extraActiveCount = 0,
  onResetExtra,
}: {
  showPeople?: boolean;
  appScope?: AppScope;
  appOptions?: string[];
  subject?: RowSubject;
  afterDates?: React.ReactNode;
  extraFilters?: React.ReactNode;
  extraActiveCount?: number;
  onResetExtra?: () => void;
}) {
  const f = useFilters();
  const o = f.options;

  const userOpts = namedOptions(o?.users ?? []);
  const mgrOpts = namedOptions(o?.managers ?? []);
  const appOpts = copilotAppOptions(appOptions ?? o?.apps ?? []);
  // Hidden on a Cowork-only page, and on a page where nothing has been
  // collected from more than one app — a slicer with one choice in it is a
  // decoration.
  const showApps = appScope !== "cowork" && appOpts.length > 0;
  // On a Cowork-only page the note only earns its line once an app choice is
  // actually active, carried in from a page that honours it.
  const scopeNote =
    appOpts.length === 0 || (appScope === "cowork" && f.apps.length === 0)
      ? null
      : SCOPE_NOTE[appScope];
  const showKinds = subject === "conversations";
  // Each note earns its line only while the choice it is about is actually
  // active, the same test the app note uses: a sentence explaining a filter
  // nobody has set is noise on every page load.
  const notes = [
    scopeNote,
    !showKinds && f.kinds.length > 0 ? KIND_NOTE[subject] : null,
    f.dateFrom || f.dateTo ? DATE_NOTE[subject] : null,
  ].filter((n): n is string => !!n);

  const extra = <>
    {showPeople && (o?.countries ?? []).length > 0 && <MultiSelect
      label="Country" allLabel="All countries"
      options={(o?.countries ?? []).map((c) => ({ value: c, label: c }))}
      selected={f.countries} onChange={(v) => f.set({ countries: v })} />}
    {showKinds && (<MultiSelect label="Task type" allLabel="All tasks" options={KIND_OPTIONS}
      selected={f.kinds} onChange={(v) => f.set({ kinds: v })} />)}
    {extraFilters}
    {afterDates}
  </>;
  const hasExtra = (showPeople && (o?.countries ?? []).length > 0) || showKinds || !!extraFilters || !!afterDates;
  const hiddenCount = (showPeople ? f.countries.length : 0) + (showKinds ? f.kinds.length : 0)
    + (extraFilters ? extraActiveCount : 0);
  return (
    <ReportFilters extra={hasExtra ? extra : undefined} hiddenCount={hiddenCount}
      activeCount={f.activeCount + extraActiveCount} onReset={() => { f.reset(); onResetExtra?.(); }}
      notes={notes.map((note) => (
        <p key={note} className="mt-3 text-xs text-slate-400 dark:text-slate-500">
          <span aria-hidden>○ </span>{note}
        </p>
      ))}>
      <Field label="From" htmlFor="filter-from" reads={f.dateFrom}>
        <input id="filter-from" type="date" value={f.dateFrom}
          onChange={(e) => f.set({ dateFrom: e.target.value })} className="input h-[38px] px-2 text-xs dark:[color-scheme:dark]" />
      </Field>
      <Field label="To" htmlFor="filter-to" reads={f.dateTo}>
        <input id="filter-to" type="date" value={f.dateTo}
          onChange={(e) => f.set({ dateTo: e.target.value })} className="input h-[38px] px-2 text-xs dark:[color-scheme:dark]" />
      </Field>
      {showPeople && <>
        <MultiSelect label="Person" allLabel="Everyone" options={userOpts}
          selected={f.users} onChange={(v) => f.set({ users: v })} />
        {(o?.departments ?? []).length > 0 && <MultiSelect label="Department" allLabel="All departments"
          options={(o?.departments ?? []).map((d) => ({ value: d, label: d }))}
          selected={f.departments} onChange={(v) => f.set({ departments: v })} />}
        {mgrOpts.length > 0 && <MultiSelect label="Manager" allLabel="All managers" options={mgrOpts}
          selected={f.managers} onChange={(v) => f.set({ managers: v })} />}
      </>}
      {showApps && <MultiSelect label="Copilot app" allLabel="All apps" options={appOpts}
        selected={f.apps} onChange={(v) => f.set({ apps: v })} />}
    </ReportFilters>
  );
}

/** A labelled control. `reads` is for the two date boxes: the browser's own
 *  date control takes its order from the machine, so the same box asks for
 *  `dd/mm/yyyy` here and `mm/dd/yyyy` on an American laptop, and no attribute
 *  or stylesheet can change that. Saying the chosen day back in words beside
 *  the label is the one fix that works on every machine — whatever order the
 *  box wanted, you can see which day it took.
 *
 *  It goes in the label rather than under the box on purpose: the bar is laid
 *  out with its controls aligned along the bottom, so a line added underneath
 *  would push these two boxes out of line with everything beside them. */
function Field({
  label,
  htmlFor,
  reads,
  children,
}: {
  label: string;
  htmlFor: string;
  reads?: string;
  children: React.ReactNode;
}) {
  return (
    <div className="report-filter-date">
      <label
        htmlFor={htmlFor}
        className="mb-1 block text-xs font-medium text-slate-500 dark:text-slate-400"
      >
        {label}
        {reads ? <span className="font-normal"> · {fmtDate(reads)}</span> : null}
      </label>
      {children}
    </div>
  );
}
