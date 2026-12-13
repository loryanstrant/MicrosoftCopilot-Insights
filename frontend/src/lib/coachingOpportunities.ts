import type { AnalysisReport, Lever } from "../api/types";

export function rankOpportunities({ scored, levers }: Pick<AnalysisReport, "scored" | "levers">) {
  if (!scored) return [];
  return levers
    .filter(row => row.weakest > 0 && row.average != null)
    .sort((a, b) => b.weakest - a.weakest)
    .map(row => ({ ...row, percent: 100 * row.weakest / scored }));
}

export function previousDates(from: string, to: string) {
  const start = Date.parse(from);
  const end = Date.parse(to);
  if (!Number.isFinite(start + end) || end < start) return null;
  const last = start - 86_400_000;
  const first = last - (end - start);
  if (first < Date.parse("0001-01-01")) return null;
  return { dateFrom: new Date(first).toISOString().slice(0, 10), dateTo: new Date(last).toISOString().slice(0, 10) };
}

type Comparison = Pick<AnalysisReport, "scored" | "framework_versions" | "levers">;

export function previousCount(
  current: Comparison, previous: Comparison | null, lever: Lever,
) {
  if (!previous?.scored || current.framework_versions.length !== 1 ||
      previous.framework_versions.length !== 1 ||
      current.framework_versions[0] !== previous.framework_versions[0]) return null;
  const row = previous.levers.find(item => item.lever === lever);
  return row?.average == null ? null : row.weakest;
}

export const examples: Record<Lever, {
  title: string; scenario: string; before: string; after: string;
}> = {
  expectation: {
    title: "Show people what a usable answer looks like",
    scenario: "Meeting follow-up",
    before: "Summarise the meeting notes for me.",
    after: "From these meeting notes, make a table of decisions, owners and due dates. Mark missing owners as “unassigned”. Finish with the actions that need my attention before Friday.",
  },
  goal: {
    title: "Name the decision you need to make",
    scenario: "Project planning",
    before: "Look at the project plan.",
    after: "Identify which dependencies could delay the launch so I can decide what to escalate today.",
  },
  context: {
    title: "Explain who needs the answer and why",
    scenario: "Project update",
    before: "Draft a progress update.",
    after: "Draft a progress update for new sponsors who missed the kickoff. Explain why the timeline changed and what needs their approval.",
  },
  sources: {
    title: "Point to the evidence to use",
    scenario: "Budget review",
    before: "Explain the change in costs.",
    after: "Compare the actuals and forecast sheets in the attached budget workbook. Cite the rows behind each change.",
  },
  deliverable: {
    title: "Specify where to put the result",
    scenario: "Handover",
    before: "Prepare a handover.",
    after: "Create a Word document called Shift handover in the project folder and return a link to the draft.",
  },
  guardrails: {
    title: "Set boundaries before delegating",
    scenario: "Email follow-up",
    before: "Follow up on the open queries.",
    after: "Draft replies to the open queries. Do not send them or change the tracker until I approve.",
  },
  done_criteria: {
    title: "Define when the task is finished",
    scenario: "Action review",
    before: "Check for overdue actions.",
    after: "Check every open action against its due date. List overdue items and flag missing dates. If none are overdue, say so explicitly.",
  },
};
