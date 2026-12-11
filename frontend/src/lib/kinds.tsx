import type { FindingRow, TaskKind } from "../api/types";

/** How each kind of task is named in the UI. */
export const KIND_LABEL: Record<TaskKind, string> = {
  typed: "Typed",
  scheduled: "Scheduled run",
  repeated: "Repeated",
  schedule_setup: "Set up a schedule",
  likely_scheduled: "Likely scheduled run",
};

/** Shape plus word, never colour alone. */
export const SEVERITY: Record<FindingRow["severity"], { mark: string; word: string; cls: string }> = {
  high: { mark: "●", word: "High", cls: "text-red-700 dark:text-red-400" },
  medium: { mark: "◐", word: "Medium", cls: "text-amber-700 dark:text-amber-400" },
  low: { mark: "○", word: "Low", cls: "text-slate-500 dark:text-slate-400" },
};

export const FINDING_KIND: Record<FindingRow["kind"], string> = {
  // Every Copilot app, unlike the six below it — which is why it says
  // "Copilot" and they say Cowork or nothing.
  //
  // "Runs that find nothing" used to be one of them and is gone: it was found
  // by reading Cowork's answer, which is no longer kept (`lib/promptsOnly.ts`).
  unused_licences: "Copilot licences nobody is using",
  over_frequent: "Very frequent schedules",
  off_hours: "Runs outside working hours",
  approval_fatigue: "Approval fatigue",
  stalled: "Stalled on an approval",
  duplicate: "Duplicate schedules",
  never_ran: "Schedules that never ran",
};

export function KindTag({ kind }: { kind: TaskKind | null | undefined }) {
  if (!kind || kind === "typed") return null;
  return (
    <span className="mr-2 inline-flex shrink-0 items-center rounded-full bg-slate-100 px-2 py-0.5 text-[11px] font-medium text-slate-600 dark:bg-slate-700 dark:text-slate-300">
      {kind === "scheduled" || kind === "likely_scheduled" ? "⏱ " : ""}
      {KIND_LABEL[kind]}
    </span>
  );
}
