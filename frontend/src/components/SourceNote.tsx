// A short note saying where a figure came from, or how far to trust it.
//
// Credit figures need three of these. Microsoft's cost management API is a
// preview release and can change under us; a remaining-credits figure is an
// estimate and never a statement of fact; and a month Microsoft has not
// finished reporting is partial. Each note carries a shape *and* the word, so
// it reads the same for someone who cannot tell the colours apart
// (dev-standards `standards/ux.md`).
const MARK = {
  preview: { shape: "◐", word: "Preview" },
  estimate: { shape: "◐", word: "Estimate" },
  partial: { shape: "◐", word: "Partial" },
  info: { shape: "○", word: "Note" },
} as const;

export type NoteTone = keyof typeof MARK;

export default function SourceNote({
  tone = "info",
  className = "",
  children,
}: {
  tone?: NoteTone;
  className?: string;
  children: React.ReactNode;
}) {
  const mark = MARK[tone];
  return (
    <p
      className={`flex items-start gap-2 rounded-lg border border-slate-200 bg-slate-50 px-3 py-2 text-xs leading-relaxed text-slate-600 dark:border-slate-700 dark:bg-slate-800/40 dark:text-slate-300 ${className}`}
    >
      <span aria-hidden="true" className="select-none leading-5">
        {mark.shape}
      </span>
      <span>
        <span className="font-semibold">{mark.word}.</span> {children}
      </span>
    </p>
  );
}
