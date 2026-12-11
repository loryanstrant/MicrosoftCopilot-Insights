import { useFilters } from "../filters/FiltersContext";

export type AdoptionMeasure = "prompts" | "conversations";

export function SegmentedButtons<T extends string>({
  label, value, options, onChange,
}: {
  label: string;
  value: T;
  options: ReadonlyArray<{ value: T; label: string }>;
  onChange: (value: T) => void;
}) {
  return (
    <div role="group" aria-label={label} className="inline-flex min-h-[38px] items-center rounded-lg border border-slate-200 p-0.5 dark:border-slate-600">
      {options.map((option) => (
        <button
          key={option.value}
          type="button"
          aria-pressed={option.value === value}
          onClick={() => onChange(option.value)}
          className={`rounded-md px-2.5 py-1.5 text-xs font-medium ${option.value === value
            ? "bg-brand-600 text-white"
            : "text-slate-700 hover:bg-slate-100 dark:text-slate-200 dark:hover:bg-slate-700"}`}
        >
          {option.label}
        </button>
      ))}
    </div>
  );
}

const RANGES = [["7d", 7], ["30d", 30], ["90d", 90], ["1y", 365]] as const;
const isoDay = (d: Date) => d.toISOString().slice(0, 10);
const after = (day: Date, offset: number) => {
  const copy = new Date(day);
  copy.setUTCDate(copy.getUTCDate() + offset);
  return isoDay(copy);
};

export default function AdoptionControls({ measure, onMeasure }: {
  measure: AdoptionMeasure;
  onMeasure: (value: AdoptionMeasure) => void;
}) {
  const filters = useFilters();
  const now = new Date();
  const to = isoDay(now);
  return (
    <>
      <div>
        <span className="mb-1 block text-xs font-medium text-slate-500 dark:text-slate-400">Quick range</span>
        <div role="group" aria-label="Quick range" className="flex gap-1">
          {RANGES.map(([label, days]) => {
            const from = after(now, 1 - days);
            const active = filters.dateFrom === from && filters.dateTo === to;
            return (
              <button
                key={label}
                className={active ? "btn-primary h-[38px] px-2 text-xs" : "btn-secondary h-[38px] px-2 text-xs"}
                type="button"
                aria-pressed={active}
                onClick={() => filters.set({ dateFrom: from, dateTo: to })}
              >
                {label}
              </button>
            );
          })}
        </div>
      </div>
      <div>
        <span className="mb-1 block text-xs font-medium text-slate-500 dark:text-slate-400">Measure</span>
        <SegmentedButtons<AdoptionMeasure>
          label="Measure"
          value={measure}
          options={[{ value: "prompts", label: "Prompts" }, { value: "conversations", label: "Conversations" }]}
          onChange={onMeasure}
        />
      </div>
    </>
  );
}
