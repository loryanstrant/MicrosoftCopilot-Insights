import { type ReactNode } from "react";
import ExportButton from "./ExportButton";
import InfoTip from "./InfoTip";

/** A table in a card: heading, an "i" that explains it, a line of plain words
 *  under the heading, and the export button on the right.
 *
 *  Shared because the chrome is identical on every reporting table and was
 *  being re-typed each time, which is how two tables end up with the heading in
 *  one size and the subtitle in another. */
export default function TableCard({
  title,
  info,
  subtitle,
  exportPath,
  exportFilename,
  children,
}: {
  title: string;
  /** What the table shows and how it is worked out, behind an "i". */
  info: ReactNode;
  subtitle: ReactNode;
  /** Omit both to leave the table without an export. */
  exportPath?: string;
  exportFilename?: string;
  children: ReactNode;
}) {
  return (
    <div className="card overflow-hidden">
      <div className="flex items-start justify-between gap-4 border-b border-slate-100 px-5 py-4 dark:border-slate-700">
        <div>
          <h3 className="text-sm font-semibold text-slate-700 dark:text-slate-200">
            {title}
            <InfoTip label={`About ${title}`}>{info}</InfoTip>
          </h3>
          <p className="text-xs text-slate-400 dark:text-slate-500">{subtitle}</p>
        </div>
        {exportPath && exportFilename && (
          <ExportButton path={exportPath} filename={exportFilename} />
        )}
      </div>
      {children}
    </div>
  );
}
