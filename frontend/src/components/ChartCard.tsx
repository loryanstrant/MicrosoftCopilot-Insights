import { type ReactNode } from "react";
import InfoTip from "./InfoTip";

export default function ChartCard({
  title,
  subtitle,
  children,
  className = "",
  action,
  info,
  flush = false,
  id,
  size = "small",
}: {
  title: string;
  /** What the chart shows and how to read it, behind an "i". Takes markup, not
   *  only text, so a chart the research explains can link to it. */
  info?: ReactNode;
  /** Edge-to-edge content (a table): the header keeps its inset, the body doesn't. */
  flush?: boolean;
  subtitle?: string;
  children: ReactNode;
  className?: string;
  /** Optional control rendered at the right of the header (e.g. a sort toggle). */
  action?: ReactNode;
  /** Anchor for "On this page" links. */
  id?: string;
  /** "section": a page section with a full-size heading, rather than a chart caption. */
  size?: "small" | "section";
}) {
  const section = size === "section";
  return (
    <section
      id={id}
      aria-labelledby={id ? `${id}-title` : undefined}
      // scroll-mt clears the sticky "On this page" bar when a link jumps here.
      className={`card min-w-0 scroll-mt-20 ${flush ? "py-4" : "p-4"} ${className}`}
    >
      <div className={`mb-3 flex flex-wrap items-start justify-between gap-2 ${flush ? "px-4" : ""}`}>
        <div className="min-w-0 flex-[1_1_12rem] [overflow-wrap:anywhere]">
          {section ? (
            <h2 id={id ? `${id}-title` : undefined} className="text-lg font-semibold text-slate-900 dark:text-slate-100">
              {title}
              {info && <InfoTip label={`About ${title}`}>{info}</InfoTip>}
            </h2>
          ) : (
            <h3 id={id ? `${id}-title` : undefined} className="text-sm font-semibold text-slate-700 dark:text-slate-200">
              {title}
              {info && <InfoTip label={`About ${title}`}>{info}</InfoTip>}
            </h3>
          )}
          {subtitle && (
            <p className={`mt-0.5 text-slate-600 dark:text-slate-300 ${section ? "text-sm" : "text-xs"}`}>
              {subtitle}
            </p>
          )}
        </div>
        {action && <div className="max-w-full">{action}</div>}
      </div>
      {children}
    </section>
  );
}
