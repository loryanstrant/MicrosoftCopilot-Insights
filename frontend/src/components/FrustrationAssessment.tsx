import { assessmentLines } from "../lib/frustration";
import type { FrustrationFinding } from "../api/frustration";

const TONE: Record<string, string> = {
  finding: "text-amber-700 dark:text-amber-400",
  gap: "text-slate-400 dark:text-slate-500",
  none: "text-slate-400 dark:text-slate-500",
};

/**
 * What the classifier found on one prompt, in words.
 *
 * A shape leads every line, because the reader may not see the colour
 * (``docs/ui-standard.md`` §11). Both findings can be true of the same prompt,
 * so this is a list rather than a single tag.
 */
export default function FrustrationAssessment({
  row,
}: {
  row: { frustration: FrustrationFinding; correction: FrustrationFinding };
}) {
  return (
    <div className="space-y-0.5">
      {assessmentLines(row).map((line) => (
        <div
          key={line.text}
          className={`whitespace-nowrap text-xs font-medium ${TONE[line.tone]}`}
        >
          <span aria-hidden>{line.mark} </span>
          {line.text}
        </div>
      ))}
    </div>
  );
}
