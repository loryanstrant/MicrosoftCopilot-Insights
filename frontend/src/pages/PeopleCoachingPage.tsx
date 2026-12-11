// One person's coaching, for whoever is responsible for adoption: how clearly
// they ask Copilot for things, the lever worth working on, and a tip against
// each recent prompt.
//
// This was a drawer over the Delegation page's people table until phase 7c. It
// is a page now because that is what the navigation approved on 17 November
// 2026 has under Quality (``docs/consolidation.md`` → Navigation), and because a
// drawer could only ever show the people that table had rows for — people with
// a scored brief. Coaching is most useful about somebody who has not been
// coached yet, so the chooser here lists everybody the reader is allowed to see
// (acceptance 7c.2).
//
// Nothing on this page decides who may read what. The prompts and responses
// behind the coaching are withheld by the server, on the route, for a reader
// without the Prompt reader role — ``/metrics/personal/{id}/analysis`` depends
// on ``prompt_reader`` and passes the payload through ``for_org_viewer``
// (``api/routers/metrics.py``). The scores, the levers and the flags are not
// withheld, which is the split ``docs/specs/phase-7-every-app.md`` → People
// coaching asks for. The page renders what it is given and marks withheld
// wording as withheld rather than as missing; adding a check of our own here
// would be a second opinion about access that could disagree with the first.
import { useEffect, useMemo, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { api } from "../api/client";
import type { PersonalAnalysis, UserOption } from "../api/types";
import DataTable, { type Column } from "../components/DataTable";
import InfoTip from "../components/InfoTip";
import TaskDrawer from "../components/TaskDrawer";
import { useFilters } from "../filters/FiltersContext";
import { frameworkVersions } from "../lib/analysis";
import { YourCoaching } from "./PersonalPage";

/** The person the page is about, as a query parameter.
 *
 *  In the address rather than in component state so that the link on Prompt
 *  quality's people table can name somebody, the reader can send the page to a
 *  colleague, and Back walks the people they looked at instead of leaving the
 *  page altogether. */
const PERSON_PARAM = "person";

const PEOPLE_COLUMNS: Column<UserOption>[] = [
  {
    key: "name",
    header: "Person",
    accessor: (r) => r.name,
    // The name is the link, so the chooser is usable from the keyboard and the
    // browser shows where a row goes before it is followed.
    render: (r) => (
      <Link
        to={`?${PERSON_PARAM}=${encodeURIComponent(r.id)}`}
        className="whitespace-nowrap font-medium text-brand-600 hover:underline dark:text-brand-400"
      >
        {r.name}
      </Link>
    ),
  },
  { key: "department", header: "Department", accessor: (r) => r.department ?? "", filter: "select" },
  {
    key: "tasks",
    header: "Conversations",
    type: "number",
    align: "right",
    accessor: (r) => r.tasks,
    filterable: false,
  },
];

/** Everybody this reader may look up, newest-busiest first.
 *
 *  The same list the Person slicer in the shared bar is built from, loaded once
 *  for the whole app by ``FiltersProvider`` and only ever handed to a reader
 *  with the organisation view. Reusing it rather than asking for a people list
 *  of our own keeps one answer to "who may this reader see": whoever appears in
 *  that slicer appears here. A person with no Copilot activity at all has no
 *  coaching to show and is not in either. */
function usePeople(): UserOption[] | null {
  const { options } = useFilters();
  return options?.users ?? null;
}

export default function PeopleCoachingPage() {
  const [params, setParams] = useSearchParams();
  const people = usePeople();
  const chosenId = params.get(PERSON_PARAM);
  const [analysis, setAnalysis] = useState<PersonalAnalysis | null>(null);
  const [failed, setFailed] = useState(false);
  const [task, setTask] = useState<string | null>(null);
  // Null until somebody is chosen and their coaching has loaded, and null after
  // that for a person who has no scored brief yet — which is most of the time on
  // this page, because the chooser deliberately lists everybody rather than only
  // the people with a score (acceptance 7c.2). The card below therefore has to
  // read correctly with no version at all, and must not fall back to a number of
  // its own: this person's figures are labelled with the version that scored
  // *their* briefs, which is not necessarily the one their colleagues are being
  // scored under this week.
  const framework = frameworkVersions(analysis);

  // The chooser is also what the page knows the person's name from, so their
  // coaching is only asked for once they have been found in it. That is not a
  // second access check — the server decides that — it is the page refusing to
  // head a stranger's figures with a name it does not have, and it costs
  // nothing: everybody with a Copilot conversation is in this list, and
  // somebody without one has no coaching either way.
  const chosen = useMemo(
    () => (chosenId && people ? people.find((p) => p.id === chosenId) ?? null : null),
    [people, chosenId],
  );
  const unknown = !!chosenId && !!people && !chosen;

  useEffect(() => {
    if (!chosen) {
      setAnalysis(null);
      setFailed(false);
      return;
    }
    let cancelled = false;
    setAnalysis(null);
    setFailed(false);
    api<PersonalAnalysis>(`/metrics/personal/${encodeURIComponent(chosen.id)}/analysis`)
      .then((d) => !cancelled && setAnalysis(d))
      .catch(() => !cancelled && setFailed(true));
    return () => {
      cancelled = true;
    };
  }, [chosen]);

  return (
    <div className="space-y-8">
      <div>
        <h1 className="text-2xl font-bold">People coaching</h1>
        <p className="mt-1 text-sm text-slate-500 dark:text-slate-400">
          Look somebody up to see how they brief Copilot, the one thing worth working on, and a tip
          against each of their recent prompts.
        </p>
      </div>

      {/* No slicer bar. One person's coaching comes from an endpoint that takes
          no filters — it covers everything collected for them, from every
          Copilot app — so a date range or a department above it would look
          applied and change nothing, which is the one thing ``docs/parity.md``
          row 33 forbids. The chooser has its own filter boxes for finding a
          name, and the whole-organisation figures live on Prompt quality, where
          the bar does work. */}
      <div className="card p-5 text-sm text-slate-600 dark:text-slate-300">
        <p>
          Coaching covers everything collected for the person, from every Copilot app, whatever is
          chosen in the filters on other pages.{" "}
          {framework?.mixed && <span aria-hidden>◐ </span>}
          {framework == null
            ? "Brief scores are labelled with the brief-quality framework version that produced them. Compare only scores calculated with the same version."
            : framework.mixed
              ? `Mixed versions: their brief scores come from brief-quality framework ${framework.phrase}, so their figures mix more than one scale. Compare only scores calculated with the same version.`
              : `Their brief scores come from brief-quality framework ${framework.phrase}. Compare them only with scores calculated with the same version.`}{" "}
          <Link to="/about#methodology" className="text-brand-600 hover:underline dark:text-brand-400">
            How the score is worked out →
          </Link>
        </p>
        <p className="mt-2 text-xs text-slate-400 dark:text-slate-500">
          <span aria-hidden>○ </span>
          Coaching is for helping somebody ask better, never for measuring them. Reading a person&rsquo;s
          own words needs the prompt-reading role; their scores and flags do not, so some of this page
          may be withheld from you and the rest still shown.
        </p>
      </div>

      <div className="card overflow-hidden">
        <div className="border-b border-slate-100 px-5 py-4 dark:border-slate-700">
          <h2 className="text-sm font-semibold text-slate-700 dark:text-slate-200">
            Who to look at
            <InfoTip>
              Everybody you can see in this report, with how many Copilot conversations each has.
              Somebody with no scored brief yet is still here — their coaching says why there is
              none.
            </InfoTip>
          </h2>
          <p className="text-xs text-slate-400 dark:text-slate-500">
            Select a name. Type in a box under a heading to narrow the list.
          </p>
        </div>
        {people === null ? (
          <div className="px-5 py-6 text-sm text-slate-400">Loading the people you can see…</div>
        ) : (
          <DataTable
            rows={people}
            columns={PEOPLE_COLUMNS}
            getRowKey={(r) => r.id}
            initialSort={{ key: "tasks", dir: "desc" }}
            filterable
            emptyMessage="Nobody has used Copilot yet, so there is nobody to coach."
            maxBodyHeight="max(240px, calc(100vh - 34rem))"
            rowClassName={(r) =>
              r.id === chosenId
                ? "bg-brand-50 dark:bg-brand-900/20"
                : "hover:bg-slate-50 dark:hover:bg-slate-700/40"
            }
          />
        )}
      </div>

      {!chosenId && (
        <div className="card p-10 text-center">
          <h2 className="mb-2 text-lg font-semibold text-slate-800 dark:text-slate-100">
            Select somebody above
          </h2>
          <p className="mx-auto max-w-lg text-sm text-slate-500 dark:text-slate-400">
            Their brief score, how each lever compares with the organisation, the lever worth working
            on and a tip against each recent prompt appear here.
          </p>
        </div>
      )}

      {unknown && (
        <div className="card p-10 text-center">
          <h2 className="mb-2 text-lg font-semibold text-slate-800 dark:text-slate-100">
            Nobody by that name in this report
          </h2>
          <p className="mx-auto max-w-lg text-sm text-slate-500 dark:text-slate-400">
            The link you followed names somebody who has no Copilot activity here. Select a name
            above instead.
          </p>
        </div>
      )}

      {chosen && (
        <div className="space-y-3">
          <div className="flex flex-wrap items-baseline justify-between gap-3">
            <div>
              <h2 className="text-lg font-semibold text-slate-900 dark:text-slate-100">{chosen.name}</h2>
              {chosen.department && (
                <p className="text-sm text-slate-500 dark:text-slate-400">{chosen.department}</p>
              )}
            </div>
            <button
              type="button"
              onClick={() => setParams({}, { replace: true })}
              className="btn-secondary whitespace-nowrap"
            >
              Clear
            </button>
          </div>
          {!analysis && !failed && <div className="muted text-sm">Loading their coaching…</div>}
          {failed && (
            <div className="card p-5 text-sm text-slate-500 dark:text-slate-400">
              <span aria-hidden>○ </span>
              This person&rsquo;s coaching couldn&rsquo;t be loaded. It may be somebody who is no longer
              in the directory.
            </div>
          )}
          {/* Exactly as the drawer rendered it, including the name: passing one
              is what tells the component somebody else is reading, so it writes
              "How Ada briefs Cowork" rather than "How you brief Cowork" and
              leaves out the "was this tip useful?" control, which only the
              person being coached can honestly answer. */}
          {analysis && <YourCoaching a={analysis} onOpenTask={setTask} name={chosen.name} />}
        </div>
      )}

      {task && <TaskDrawer taskId={task} onClose={() => setTask(null)} />}
    </div>
  );
}
