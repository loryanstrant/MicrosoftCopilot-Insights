import { useId, useState, type ReactNode } from "react";

/** Shared compact row; extra controls keep their state while folded away. */
export default function ReportFilters({ children, extra, hiddenCount = 0, activeCount, onReset, resetLabel = "Reset", notes }: {
  children: ReactNode;
  extra?: ReactNode;
  hiddenCount?: number;
  activeCount: number;
  onReset: () => void;
  resetLabel?: string;
  notes?: ReactNode;
}) {
  const [open, setOpen] = useState(false);
  const panelId = useId();
  return (
    <div className="card p-4" role="group" aria-label="Report filters">
      <div className="report-filter-row">
        {children}
        {extra && <button type="button" className="btn-secondary report-filter-action"
          aria-expanded={open} aria-controls={panelId} onClick={() => setOpen(!open)}>
          {open ? "Fewer filters" : "More filters"}{hiddenCount > 0 ? ` (${hiddenCount})` : ""}
          <span aria-hidden className="ml-1">{open ? "▴" : "▾"}</span>
        </button>}
        {activeCount > 0 && <button type="button" onClick={onReset} className="btn-secondary report-filter-action">
          {resetLabel} ({activeCount})
        </button>}
      </div>
      {extra && <div id={panelId} hidden={!open}
        className={open ? "report-filter-extra" : "hidden"}>{extra}</div>}
      {notes}
    </div>
  );
}
