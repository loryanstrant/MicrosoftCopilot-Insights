import type { CreditPrice, TaskRow } from "../api/types";
import type { Column } from "../components/DataTable";
import AppTrendLabel from "../components/AppTrendLabel";
import RestrictedText from "../components/RestrictedText";
import { ScoreTag } from "./analysis";
import { copilotAppName } from "./copilotApps";
import { fmtCredits, fmtMoney, type EventTimeFormatter } from "./format";
import { KIND_LABEL, KindTag } from "./kinds";
import { promptTextUnavailable } from "./contentAvailability";
import { unavailableNote } from "./promptsOnly";

/** What a task table can no longer show, for the page drawing it to print once
 *  beside the table.
 *
 *  Two columns have gone — how the task turned out, and how long Cowork worked
 *  on it — and both were read off Copilot's answer, which is not kept. A table
 *  that simply lost two columns would leave a reader thinking nobody had looked,
 *  so the page says what is missing and why (`lib/promptsOnly.ts`). */
export const TASK_TABLE_NOTE = unavailableNote("Task outcomes and working time");

/** The task table's columns, shared by the organisation and personal views.
 *
 *  ``showCredits`` adds what each task cost: a share of the day's credits,
 *  split equally across the tasks that ran, or the amount a task stored before
 *  the prompts-only correction was estimated at. Both are estimates. Leave it
 *  off until Microsoft has reported some of the tasks, or it is a column of
 *  dashes.
 *
 *  Print `TASK_TABLE_NOTE` next to wherever these columns are drawn. */
export function taskColumns({
  fmtDateTime,
  showPerson,
  showApp = false,
  showCredits = false,
  price = null,
  textHidden = false,
}: {
  fmtDateTime: EventTimeFormatter;
  showPerson: boolean;
  /** Which Copilot app each conversation happened in. On for the Conversations
   *  page, which lists every app since phase 7b; off where the rows are all
   *  Cowork tasks and the column would say "Cowork" the whole way down. */
  showApp?: boolean;
  showCredits?: boolean;
  price?: CreditPrice | null;
  /** Wording withheld for the whole response. A list endpoint flags every row
   *  itself; a detail response carries the flag once, on its envelope, so the
   *  page reading it passes the flag in (``docs/specs/access-model.md``). */
  textHidden?: boolean;
}): Column<TaskRow>[] {
  const cols: Column<TaskRow>[] = [
    {
      key: "started",
      header: "Started",
      type: "date",
      accessor: (r) => r.started_at,
      render: (r) => <span className="whitespace-nowrap">{fmtDateTime(r.started_at)}</span>,
      filterable: false,
    },
  ];
  if (showPerson) {
    cols.push({
      key: "person",
      header: "Person",
      accessor: (r) => r.user_name,
      render: (r) => (
        <span
          className="whitespace-nowrap font-medium text-slate-800 dark:text-slate-100"
          title={r.department ?? undefined}
        >
          {r.user_name || "Unknown"}
        </span>
      ),
    });
  }
  if (showApp) {
    cols.push({
      key: "app",
      header: "App",
      // Both lines are searchable, so typing "web" finds the conversations
      // somebody had in Copilot Chat on the web.
      accessor: (r) => `${copilotAppName(r.app_name ?? "")} ${r.surface ?? ""}`,
      // A handed-over task is marked as one in words as well as by its app
      // name, because the columns to its right — tools and credits — are empty
      // by design on everything else, and the mark is what tells "nothing to
      // report" apart from "not collected yet".
      //
      // The surface goes underneath because the app alone is ambiguous in both
      // directions: "Copilot Chat" happens at work and on the web, and one
      // surface ("Inside an Office app") covers Word, Excel and Outlook at once.
      // Hidden when it would only repeat the app name, as it does for Cowork.
      render: (r) => {
        const surface = r.surface && r.surface !== r.app_name ? r.surface : null;
        return (
          <div className="whitespace-nowrap">
            <div>
              <AppTrendLabel app={r.app_name || "Unknown"} />
              {r.is_cowork && (
                <span className="ml-1.5 text-xs text-slate-400" title="Handed over to Cowork">
                  ◆ task
                </span>
              )}
            </div>
            {surface && (
              <div
                className="text-xs text-slate-400 dark:text-slate-500"
                title="Where the person was when they asked"
              >
                {surface}
              </div>
            )}
          </div>
        );
      },
    });
  }
  cols.push(
    {
      key: "title",
      // "Task" where every row is a handed-over task; "Conversation" on the
      // page that lists chat alongside them, where a typed question is not a
      // task anybody delegated.
      header: showApp ? "Conversation" : "Task",
      fill: true,
      accessor: (r) => `${r.kind ? KIND_LABEL[r.kind] ?? "" : ""} ${r.title ?? ""}`,
      render: (r) => {
        // A title missing because it was withheld is not a task with no
        // prompt in the window; only the flag tells the two apart.
        const hidden = (r.text_hidden ?? textHidden) && !r.title;
        // Tags sit above the brief rather than beside it: beside it they ate a
        // third of the column and the brief was cut off after a few words.
        const hasTags = !!r.kind && r.kind !== "typed";
        return (
          <div
            className="min-w-0 text-slate-700 dark:text-slate-200"
            title={r.title ?? undefined}
          >
            {hasTags && (
              <div className="mb-0.5 flex items-center">
                <KindTag kind={r.kind} />
              </div>
            )}
            {promptTextUnavailable(r) ? (
              <div className="text-xs text-slate-500 dark:text-slate-400">Prompt text not available</div>
            ) : hidden ? (
              <RestrictedText variant="inline" prompts={r.prompt_count} words={r.word_count} />
            ) : (
              <div className="truncate">{r.title || "No prompt in the collected window"}</div>
            )}
          </div>
        );
      },
    },
    {
      key: "prompts",
      header: "Prompts",
      type: "number",
      align: "right",
      accessor: (r) => r.prompt_count,
      filterable: false,
    },
    {
      key: "tools",
      header: "Tools",
      type: "number",
      align: "right",
      accessor: (r) => r.tools,
      // Shown as a dash with an explanation until Purview catches up, so a
      // task that used no tools is never confused with one not yet matched.
      render: (r) =>
        r.enriched ? (
          <span title={r.model ? `Model: ${r.model}` : undefined}>{r.tools ?? 0}</span>
        ) : (
          <span className="text-slate-400" title="Not yet matched to the audit log">
            —
          </span>
        ),
      filterable: false,
    },
    // There was an Active column here — working time, and elapsed and waiting
    // time on hover. All three were measured from the timing of Copilot's
    // replies, so they are gone rather than zero (`TASK_TABLE_NOTE`).
    ...(showCredits
      ? [
          {
            key: "credits",
            header: "Credits",
            type: "number" as const,
            align: "right" as const,
            accessor: (r: TaskRow) => r.credits,
            render: (r: TaskRow) =>
              r.credits == null ? (
                <span className="text-slate-400" title="No credits export covers this task yet">
                  —
                </span>
              ) : (
                <span
                  className="whitespace-nowrap tabular-nums"
                  title={`Estimated${
                    price?.price ? ` · ≈ ${fmtMoney(r.credits * price.price, price.currency)}` : ""
                  }`}
                >
                  {fmtCredits(r.credits)}
                </span>
              ),
            filterable: false,
          },
        ]
      : []),
    {
      key: "score",
      header: "Brief",
      type: "number",
      align: "right",
      accessor: (r) => r.score,
      // Scheduled runs are briefed by Cowork, so they're never scored.
      render: (r) => <ScoreTag score={r.score} compact />,
      filterable: false,
    },
    // There was an Outcome column here. How a task turned out was judged from
    // Cowork's final answer, which is not kept, so it is unavailable rather
    // than "unclear" — see `TASK_TABLE_NOTE`.
  );
  return cols;
}
