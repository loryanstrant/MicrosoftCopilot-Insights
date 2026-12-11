import type { ReactNode } from "react";
import type { FilterOptions } from "../api/types";
import type { LocationMeasure } from "./LocationCharts";
import { copilotAppOptions } from "../lib/copilotApps";
import MultiSelect from "./MultiSelect";
import ReportFilters from "./ReportFilters";
import { namedOptions } from "../lib/filterOptions";
import { fmtDate } from "../lib/format";

export const EMPTY_LOCATION_FILTERS = {
  dateFrom: "", dateTo: "", userSearch: "",
  apps: [] as string[], departments: [] as string[], offices: [] as string[],
  managers: [] as string[], chatTypes: [] as string[],
};
export type LocationFilters = typeof EMPTY_LOCATION_FILTERS;

export function locationQuery(filters: LocationFilters) {
  const p = new URLSearchParams();
  if (filters.dateFrom) p.set("date_from", filters.dateFrom);
  if (filters.dateTo) p.set("date_to", filters.dateTo);
  if (filters.userSearch.trim()) p.set("user_search", filters.userSearch.trim());
  for (const [key, values] of Object.entries({
    app: filters.apps, department: filters.departments, office: filters.offices,
    manager: filters.managers, chat_type: filters.chatTypes,
  })) {
    values.forEach((value) => p.append(key, value));
  }
  return p;
}

const options = (values: string[]) => values.map((value) => ({ value, label: value }));
const RANGES = [["7d", 7], ["30d", 30], ["90d", 90], ["1y", 365]] as const;

function Field({ label, id, reads, children }: { label: string; id?: string; reads?: string; children: ReactNode }) {
  const text = "mb-1 block text-xs font-medium text-slate-500 dark:text-slate-400";
  return <div className={id === "location-from" || id === "location-to" ? "report-filter-date" : undefined}>{id ? <label htmlFor={id} className={text}>{label}{reads ? <span className="font-normal"> · {fmtDate(reads)}</span> : null}</label> : <span className={text}>{label}</span>}{children}</div>;
}

export default function LocationToolbar({ filters, onChange, measure, onMeasure, directory, apps, offices }: {
  filters: LocationFilters;
  onChange: (patch: Partial<LocationFilters>) => void;
  measure: LocationMeasure;
  onMeasure: (value: LocationMeasure) => void;
  directory: FilterOptions | null;
  apps: string[];
  offices: string[];
}) {
  const activeCount = [...locationQuery(filters)].length;
  return (
    <ReportFilters activeCount={activeCount} resetLabel="Clear all" onReset={() => onChange(EMPTY_LOCATION_FILTERS)}
      hiddenCount={filters.offices.length + filters.chatTypes.length}
      extra={<>
        <MultiSelect label="Office" allLabel="All offices" options={options(offices)} selected={filters.offices} onChange={(offices) => onChange({ offices })} />
        <MultiSelect label="Chat type" allLabel="All chat types" options={options(["Work", "Web", "Temporary"])} selected={filters.chatTypes} onChange={(chatTypes) => onChange({ chatTypes })} />
        <Field label="Quick range">
          <div role="group" aria-label="Quick range" className="flex h-[38px] items-center gap-1">
            {RANGES.map(([label, days]) => (
              <button key={label} type="button" className="h-[38px] rounded-lg border border-slate-200 px-3 text-xs font-medium text-slate-600 hover:border-brand-400 hover:bg-brand-50 hover:text-brand-700 dark:border-slate-600 dark:text-slate-300 dark:hover:bg-slate-700" onClick={() => {
                const from = new Date();
                from.setUTCDate(from.getUTCDate() - days);
                onChange({ dateFrom: from.toISOString().slice(0, 10), dateTo: "" });
              }}>{label}</button>
            ))}
          </div>
        </Field>
        <Field label="Measure">
          <div role="group" aria-label="Measure" className="flex h-[38px] items-center gap-1 rounded-lg border border-slate-200 p-1 dark:border-slate-600">
            {([["prompts", "Prompts"], ["conversations", "Conversations"]] as const).map(([value, label]) => (
              <button key={value} type="button" aria-pressed={measure === value} onClick={() => onMeasure(value)} className={`h-[30px] rounded-md px-3 text-xs font-medium ${measure === value ? "bg-brand-600 text-white shadow-sm" : "text-slate-600 hover:bg-slate-100 dark:text-slate-300 dark:hover:bg-slate-700"}`}>{label}</button>
            ))}
          </div>
        </Field>
      </>}>
        <Field label="From" id="location-from" reads={filters.dateFrom}>
          <input id="location-from" type="date" value={filters.dateFrom} onChange={(e) => onChange({ dateFrom: e.target.value })} className="input h-[38px] px-2 text-xs dark:[color-scheme:dark]" />
        </Field>
        <Field label="To" id="location-to" reads={filters.dateTo}>
          <input id="location-to" type="date" value={filters.dateTo} onChange={(e) => onChange({ dateTo: e.target.value })} className="input h-[38px] px-2 text-xs dark:[color-scheme:dark]" />
        </Field>
      <Field label="Search user" id="location-user">
        <input id="location-user" type="search" maxLength={256} value={filters.userSearch} onChange={(e) => onChange({ userSearch: e.target.value })} placeholder="name or email" className="input h-[38px]" />
      </Field>
      <MultiSelect label="Department" allLabel="All departments" options={options(directory?.departments ?? [])} selected={filters.departments} onChange={(departments) => onChange({ departments })} />
      <MultiSelect label="Manager" allLabel="All managers" options={namedOptions(directory?.managers ?? [])} selected={filters.managers} onChange={(managers) => onChange({ managers })} />
      <MultiSelect label="App" allLabel="All apps" options={copilotAppOptions(apps)} selected={filters.apps} onChange={(apps) => onChange({ apps })} />
    </ReportFilters>
  );
}
