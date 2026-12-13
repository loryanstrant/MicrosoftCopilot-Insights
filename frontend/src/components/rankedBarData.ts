export type RankedBar = { id: string; name: string; value: number };

export type ComparisonRow = {
  id: string;
  name: string;
  value: number | null;
  members?: string[];
  fill?: string;
};

export function comparisonRows(rows: ComparisonRow[], scale: number, ranked = true) {
  const data = rows.map((row) => ({
    ...row,
    width: row.value == null || scale <= 0 ? null : Math.max(0, Math.min(100, row.value / scale * 100)),
  }));
  return ranked ? data.sort((a, b) => (b.value ?? -Infinity) - (a.value ?? -Infinity)) : data;
}

export function countShare(value: number, total: number) {
  if (total <= 0) return value.toLocaleString();
  const pct = value / total * 100;
  const share = pct > 0 && pct < 0.1 ? "<0.1" : pct > 99.9 && pct < 100 ? ">99.9"
    : pct.toLocaleString(undefined, { maximumFractionDigits: 1 });
  return `${value.toLocaleString()} (${share}%)`;
}

export const GROUP_BAR_LIMIT = 10;
export const PEOPLE_BAR_LIMIT = 15;

/** Preserve API rank and draw only positive, measured counts. */
export function rankedBarData<T>(
  rows: T[], name: (row: T) => string, count: (row: T) => number, limit: number,
  id: (row: T) => string = name,
): RankedBar[] {
  return rows.map((row) => ({ id: id(row), name: name(row), value: count(row) }))
    .filter((row) => row.value > 0).slice(0, limit);
}
