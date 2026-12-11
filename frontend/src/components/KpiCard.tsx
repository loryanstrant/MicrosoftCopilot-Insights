import { type ReactNode } from "react";
import InfoTip from "./InfoTip";

export default function KpiCard({
  label,
  value,
  hint,
  info,
}: {
  label: string;
  value: string | number;
  hint?: string;
  /** What the figure means and how it is worked out, behind an "i". Takes
   *  markup, not only text, so a figure the research explains can link to it. */
  info?: ReactNode;
}) {
  return (
    // Only the glow is clipped: clipping the card itself would cut off the
    // explanation bubble that opens below the label.
    <div className="relative rounded-xl border border-slate-200 bg-gradient-to-br from-white to-slate-50 p-5 shadow-sm transition-shadow hover:shadow-md dark:border-slate-700 dark:from-slate-800 dark:to-slate-900/60">
      <div className="pointer-events-none absolute inset-0 overflow-hidden rounded-xl">
        <div className="absolute -right-6 -top-6 h-20 w-20 rounded-full bg-brand-500/10 blur-2xl" />
      </div>
      <div className="flex min-h-[2.5rem] items-start text-sm font-medium leading-tight text-slate-500 dark:text-slate-400">
        <span>
          {label}
          {info && <InfoTip label={`About ${label}`}>{info}</InfoTip>}
        </span>
      </div>
      <div className="mt-2 bg-gradient-to-br from-slate-900 to-slate-500 bg-clip-text text-3xl font-bold tabular-nums text-transparent dark:from-white dark:to-slate-400">
        {value}
      </div>
      {/* Always rendered, even when empty. A conditional hint made tiles in the
          same grid row different heights, so a row with one subtitle looked
          ragged rather than deliberate. */}
      <div className="mt-1 min-h-[1rem] text-xs text-slate-400 dark:text-slate-500">
        {hint}
      </div>
    </div>
  );
}
