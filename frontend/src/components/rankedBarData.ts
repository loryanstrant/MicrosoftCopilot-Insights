export type RankedBar = { id: string; name: string; value: number };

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
