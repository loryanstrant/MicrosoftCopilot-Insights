export interface Counts {
  assigned: number;
  active: number;
  regular: number;
}

export interface Department extends Counts {
  department: string;
  departments?: number;
}

export function comparisonNote(reason?: string) {
  if (reason === "no_previous_snapshot") return "No complete licence snapshot for the previous period’s end date.";
  if (reason === "insufficient_coverage") return "Too few people have both assignments and uninterrupted collection across all 56 days.";
  return "Dated licence history is unavailable. Changes can’t be calculated.";
}

export function ranked(rows: Department[]) {
  const share = (row: Counts) => row.active ? row.regular / row.active : Infinity;
  return [...rows].sort((a, b) => share(a) - share(b) || a.department.localeCompare(b.department));
}

export function bands(row: Counts) {
  return [
    { label: "3–4 weeks", count: row.regular, colour: "bg-brand-500" },
    { label: "1–2 weeks", count: row.active - row.regular, colour: "bg-teal-500" },
    { label: "No recorded activity", count: row.assigned - row.active, colour: "bg-slate-500" },
  ];
}
