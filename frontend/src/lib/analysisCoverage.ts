// Coverage uses raw counts, not the already-rounded API percentage.
// The last run's organisation-wide snapshot is not today's filtered backlog.
export function coveragePercent(analysed: number, awaiting: number): string {
  const total = analysed + awaiting;
  if (!total) return "—";
  const percent = 100 * analysed / total;
  if (percent > 0 && percent < 1) return "Under 1%";
  return `${Math.round(percent * 10) / 10}%`;
}

export function lastRunBacklog(backlog: number, waitingForQuota: number): string | null {
  if (backlog <= 0 && waitingForQuota <= 0) return null;
  const count = backlog > 0 ? backlog : waitingForQuota;
  const why = waitingForQuota > 0
    ? " Some were deferred because the Azure OpenAI deployment was rate limited or out of quota."
    : "";
  return `At the end of the last analysis run, ${count.toLocaleString()} ${count === 1 ? "conversation was" : "conversations were"} left for later analysis across the organisation.${why} This recorded snapshot is not the current waiting count for this selection.`;
}
