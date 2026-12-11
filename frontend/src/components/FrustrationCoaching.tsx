import InfoTip from "./InfoTip";
import FrustrationAssessment from "./FrustrationAssessment";
import type { FrustrationReport } from "../api/frustration";
import { copilotAppName } from "../lib/copilotApps";
import {
  checkedNote,
  frustrationDenominator,
  frustrationRowKey,
  frustrationShare,
  ownFindingsEmptyReason,
} from "../lib/frustration";
import type { EventTimeFormatter } from "../lib/format";

/** How many of your own prompts are listed. Enough to recognise the pattern,
 *  not a second copy of Your conversations. */
const SHOWN = 5;

/**
 * Your own frustrated prompts, on Your coaching.
 *
 * Only ever the signed-in person's own findings: it reads /metrics/me/frustration,
 * which derives the person from the token, and the conversations it links to
 * open through the personal drawer. Nobody else's prompts can appear here.
 *
 * The section is loaded on its own, so a failure leaves it out rather than
 * taking the rest of Your coaching with it (``docs/specs/frustrated-prompts.md``).
 */
export default function FrustrationCoaching({
  report,
  onOpenTask,
  id,
  fmtDayTime,
}: {
  report: FrustrationReport;
  onOpenTask: (conversationId: string) => void;
  id: string;
  fmtDayTime: EventTimeFormatter;
}) {
  const s = report.summary;
  const share = frustrationShare(s);
  // The rows this endpoint returns are the ones with a finding, newest first,
  // and `total_rows` is how many there are. The count under the list comes from
  // that total rather than from the rows in hand: the list is a slice, so
  // counting it would quietly undercount somebody's own findings.
  const found = report.rows.filter(
    (r) => r.frustration === "present" || r.correction === "present",
  );
  const listed = found.slice(0, SHOWN);
  const total = Math.max(report.total_rows, found.length);
  const emptyReason = listed.length === 0 ? ownFindingsEmptyReason(s, report.total_rows) : null;

  return (
    <section
      id={id}
      aria-labelledby={`${id}-title`}
      className="card scroll-mt-20 space-y-4 p-5"
    >
      <div>
        <h2
          id={`${id}-title`}
          className="text-lg font-semibold text-slate-900 dark:text-slate-100"
        >
          Frustration and corrections in your prompts
          <InfoTip label="About frustration and corrections">
            Two separate findings, recorded one prompt at a time: clear frustration aimed at
            Copilot, and an repeated or corrective request expressed in the user prompts. A prompt can
            carry both. Only your own prompts are read here, and only you see this section.
          </InfoTip>
        </h2>
        <p className="mt-0.5 text-sm text-slate-500 dark:text-slate-400">
          Prompts of yours where the model read clear frustration with Copilot, or an instruction
          putting something right.
        </p>
      </div>

      {/* Said before the figures, not after them: the figures are easy to read
          as a mark against the person, and they are not one. */}
      <p className="rounded-lg bg-slate-50 p-3 text-xs text-slate-500 dark:bg-slate-900/40 dark:text-slate-400">
        These are model assessments of the recorded exchange, not a measure of how you work.
        Nobody is scored on them, and being frustrated with Copilot is not a fault. Swearing on
        its own is not counted as frustration.
      </p>

      <div className="grid gap-4 sm:grid-cols-3">
        <div>
          <div className="text-xs font-medium uppercase tracking-wide text-slate-400">
            Frustration
          </div>
          <div className="mt-1 text-2xl font-bold text-slate-900 dark:text-slate-100">
            {s.frustration.toLocaleString()}
          </div>
          <div className="text-sm text-slate-500 dark:text-slate-400">
            {share
              ? `${share} of your prompts that could be judged on frustration`
              : "No percentage yet — none of your prompts could be judged on frustration"}
          </div>
        </div>
        <div>
          <div className="text-xs font-medium uppercase tracking-wide text-slate-400">
            Corrective instructions
          </div>
          <div className="mt-1 text-2xl font-bold text-slate-900 dark:text-slate-100">
            {s.correction.toLocaleString()}
          </div>
          <div className="text-sm text-slate-500 dark:text-slate-400">
            Supported by earlier and current user prompts; not proof Copilot failed
          </div>
        </div>
        <div>
          <div className="text-xs font-medium uppercase tracking-wide text-slate-400">
            Prompts checked
          </div>
          <div className="mt-1 text-2xl font-bold text-slate-900 dark:text-slate-100">
            {s.checked.toLocaleString()} / {s.eligible.toLocaleString()}
          </div>
          <div className="text-sm text-slate-500 dark:text-slate-400">
            {checkedNote(s, "yours")}
          </div>
        </div>
      </div>

      {share && (
        <p className="text-xs text-slate-600 dark:text-slate-300">
          The percentage counts only the prompts whose frustration could be judged —{" "}
          {frustrationDenominator(s)}. Prompts still waiting, and prompts where frustration
          could not be judged, are left out rather than counted as nothing found. A prompt
          whose frustration was judged still counts here even if the correction could not be.
        </p>
      )}

      {emptyReason ? (
        <div className="rounded-xl border border-dashed border-slate-300 p-5 text-sm text-slate-500 dark:border-slate-600 dark:text-slate-400">
          <span aria-hidden>○ </span>
          {emptyReason}
        </div>
      ) : (
        <ul className="space-y-2">
          {listed.map((r) => (
            <li
              key={frustrationRowKey(r)}
              className="flex flex-wrap items-center justify-between gap-x-4 gap-y-1 rounded-lg border border-slate-200 p-3 text-sm dark:border-slate-700"
            >
              <span className="flex flex-wrap items-center gap-x-3 gap-y-1">
                <span className="whitespace-nowrap text-slate-400">{fmtDayTime(r.created_at)}</span>
                <span className="text-slate-600 dark:text-slate-300">
                  {copilotAppName(r.app)}
                </span>
                <FrustrationAssessment row={r} />
              </span>
              <button
                type="button"
                onClick={() => onOpenTask(r.conversation_id)}
                className="whitespace-nowrap text-xs font-medium text-brand-600 hover:underline dark:text-brand-400"
              >
                Open conversation →
              </button>
            </li>
          ))}
        </ul>
      )}

      {listed.length > 0 && total > listed.length && (
        <p className="text-xs text-slate-600 dark:text-slate-300">
          Showing the newest {listed.length} of {total.toLocaleString()} of your prompts with a
          finding. The rest are in Your conversations below.
        </p>
      )}
    </section>
  );
}
