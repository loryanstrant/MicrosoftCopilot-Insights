import { useEffect, useId, useRef, useState } from "react";
import { bulkChange, bulkLabel, CLEARED_MESSAGE, isTicked, toggleChange, type TickChange } from "../lib/tickList";

export interface Option {
  value: string;
  label: string;
  icon?: string;
}

/**
 * Multi-select checklist dropdown.
 *
 * Semantics match a Power BI slicer: an empty `selected` array means "All"
 * (every option is shown as checked). Unchecking one item switches to an
 * explicit include-list of the remaining options, so every chart updates to
 * exclude it. Re-checking everything collapses back to "All".
 *
 * "Unselect all" clears the ticks in the open list only. The report keeps its
 * filter until the first tick, and closing the list brings the old ticks back.
 */
export default function MultiSelect({
  label,
  options,
  selected,
  onChange,
  allLabel = "All",
}: {
  label: string;
  options: Option[];
  selected: string[];
  onChange: (values: string[]) => void;
  allLabel?: string;
}) {
  const [open, setOpen] = useState(false);
  const [search, setSearch] = useState("");
  const [cleared, setCleared] = useState(false);
  const [alignRight, setAlignRight] = useState(false);
  const id = useId();
  const ref = useRef<HTMLDivElement>(null);
  const button = useRef<HTMLButtonElement>(null);

  useEffect(() => {
    function onDoc(e: MouseEvent) {
      if (ref.current && !ref.current.contains(e.target as Node)) setOpen(false);
    }
    document.addEventListener("mousedown", onDoc);
    return () => document.removeEventListener("mousedown", onDoc);
  }, []);

  useEffect(() => {
    if (!open) setCleared(false);
  }, [open]);

  const allValues = options.map((o) => o.value);
  const isAll = selected.length === 0;
  const ticks = { selected, cleared };

  function apply(change: TickChange) {
    setCleared(change.cleared);
    if (change.selected) onChange(change.selected);
  }

  const onlySelected = selected.length === 1 ? options.find((o) => o.value === selected[0]) : undefined;
  const summary = isAll
    ? allLabel
    : selected.length === 1
      ? onlySelected?.label ?? "1 selected"
      : `${selected.length} selected`;

  const matches = options.filter((o) => o.label.toLocaleLowerCase().includes(search.trim().toLocaleLowerCase()));

  return (
    <div className="relative min-w-0 w-44" ref={ref} onKeyDown={(e) => {
      if (e.key === "Escape" && open) { e.stopPropagation(); setOpen(false); button.current?.focus(); }
    }} onBlur={(e) => {
      // Tabbing out closes the list, so Reset never leaves a cleared one open.
      // Focus moving to an element that contains the list is not leaving it.
      const to = e.relatedTarget;
      if (to && !e.currentTarget.contains(to) && !to.contains(e.currentTarget)) setOpen(false);
    }}>
      <label id={`${id}-label`} className="mb-1 block text-xs font-medium text-slate-500 dark:text-slate-400">
        {label}
      </label>
      <button
        type="button"
        ref={button}
        aria-labelledby={`${id}-label ${id}-summary`}
        aria-expanded={open}
        aria-controls={open ? `${id}-choices` : undefined}
        title={summary}
        onClick={() => {
          const rect = button.current?.getBoundingClientRect();
          const edge = ref.current?.closest("main")?.getBoundingClientRect().right ?? window.innerWidth;
          setAlignRight(!!rect && rect.left + 256 > edge - 16);
          setSearch("");
          setOpen((o) => !o);
        }}
        className="input flex h-[38px] w-full items-center justify-between px-2 text-left"
      >
        <span className="flex min-w-0 items-center gap-2">
          {onlySelected?.icon && <img src={onlySelected.icon} alt="" width={16} height={16} className="shrink-0 object-contain" />}
          <span id={`${id}-summary`} className={`truncate ${isAll ? "text-slate-400" : ""}`}>{summary}</span>
        </span>
        <svg width="14" height="14" viewBox="0 0 20 20" fill="none" className="ml-1 shrink-0 text-slate-400">
          <path d="M6 8l4 4 4-4" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round" />
        </svg>
      </button>
      {open && (
        <div id={`${id}-choices`} role="group" aria-label={`${label} choices`} className={`absolute ${alignRight ? "right-0" : "left-0"} z-30 mt-1 max-h-64 w-64 max-w-[calc(100vw-2rem)] overflow-auto rounded-lg border border-slate-200 bg-white p-1 shadow-lg dark:border-slate-600 dark:bg-slate-800`}>
          {options.length > 8 && <input type="search" aria-label={`Search ${label.toLowerCase()}`}
            value={search} onChange={(e) => setSearch(e.target.value)} placeholder="Search choices"
            className="input mb-1" />}
          {options.length > 0 && <button
            type="button"
            onClick={() => apply(bulkChange(ticks, allValues))}
            className="mb-1 w-full rounded-md px-2 py-1.5 text-left text-xs font-medium text-brand-600 hover:bg-slate-50 dark:text-brand-400 dark:hover:bg-slate-700"
          >
            {bulkLabel(ticks, allValues)}
          </button>}
          <p role="status" className={cleared ? "px-2 pb-1.5 text-xs text-slate-500 dark:text-slate-400" : "sr-only"}>
            {cleared ? CLEARED_MESSAGE : ""}
          </p>
          {options.length === 0 && (
            <div className="px-2 py-1.5 text-xs text-slate-400">No options</div>
          )}
          {options.length > 0 && matches.length === 0 && <div className="px-2 py-1.5 text-xs text-slate-500 dark:text-slate-400">No matching choices. Clear the search to see all.</div>}
          {matches.map((o) => (
            <label
              key={o.value}
              className="flex cursor-pointer items-center gap-2 rounded-md px-2 py-1.5 text-sm text-slate-700 hover:bg-slate-50 dark:text-slate-200 dark:hover:bg-slate-700"
            >
              <input
                type="checkbox"
                checked={isTicked(ticks, o.value)}
                onChange={() => apply(toggleChange(ticks, o.value, allValues))}
                className="h-4 w-4 shrink-0 rounded border-slate-300 text-brand-600 focus:ring-brand-500"
              />
              {o.icon && <img src={o.icon} alt="" width={16} height={16} className="shrink-0 object-contain" />}
              <span className="min-w-0 break-words" title={o.label}>{o.label}</span>
            </label>
          ))}
        </div>
      )}
    </div>
  );
}
