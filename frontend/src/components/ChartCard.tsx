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
      className={`card scroll-mt-20 ${flush ? "py-5" : "p-5"} ${className}`}
    >
      <div className={`mb-4 flex items-start justify-between gap-4 ${flush ? "px-5" : ""}`}>
        <div className="min-w-0">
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
            <p className={section ? "mt-0.5 text-sm text-slate-500 dark:text-slate-400" : "text-xs text-slate-400 dark:text-slate-500"}>
              {subtitle}
            </p>
          )}
        </div>
        {action && <div className="shrink-0">{action}</div>}
      </div>
      {children}
    </section>
  );
}
