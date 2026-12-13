import type { ReactNode } from "react";
import { useNavigate } from "react-router-dom";
import { useFilters, useJourney, type FilterState } from "./FiltersContext";
import { related } from "./reportScope";

const link = "font-medium text-brand-700 underline underline-offset-2 dark:text-brand-300";

/** A drill is a same-tab action. Only the static, permitted path reaches the router. */
export function ReportLink({ to, patch, person, children, className = link }: {
  to: string;
  patch?: Partial<FilterState>;
  person?: string;
  children?: ReactNode;
  className?: string;
}) {
  const { destinations, go } = useJourney();
  const label = destinations.get(to);
  if (!label) return null;
  return <button type="button" className={className} onClick={() => go(to, patch, person)}>
    {children ?? label}
    {children && <span className="sr-only"> — {label}</span>}
  </button>;
}

export function ReportNavigation() {
  const { visit, destinations } = useJourney();
  const { paused, clearPaused } = useFilters();
  const navigate = useNavigate();
  const back = visit.from && destinations.get(visit.from);
  const links = (related[visit.path] ?? []).filter(path => destinations.has(path));
  return <div className="mt-3 space-y-2 text-xs">
    {paused.length > 0 && <p role="status" className="muted">
      Not applied here: {paused.join(", ")}. These choices resume on reports that support them.{" "}
      <button type="button" className={link} onClick={clearPaused}>Clear unused choices</button>
    </p>}
    <nav aria-label="Related reports" className="flex flex-wrap items-center gap-x-4 gap-y-2">
      {back && <button type="button" className={link} onClick={() => navigate(-1)}>← Back to {back}</button>}
      {links.length > 0 && <span className="muted">Explore:</span>}
      {links.map(path => <ReportLink key={path} to={path} />)}
    </nav>
  </div>;
}
