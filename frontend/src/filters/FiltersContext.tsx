import {
  createContext,
  useContext,
  useEffect,
  useMemo,
  useState,
  type ReactNode,
} from "react";
import { api } from "../api/client";
import type { FilterOptions } from "../api/types";

// A shared slicer. Categorical filters are multi-select: [] means "All".
export interface FilterState {
  dateFrom: string;
  dateTo: string;
  users: string[];        // user_ids
  departments: string[];
  managers: string[];     // manager user_ids
  countries: string[];
  kinds: string[];        // typed | scheduled | …
  apps: string[];         // Copilot app display names: Cowork, Copilot Chat, Word, …
  includeExcluded: boolean;
}

export interface Filters extends FilterState {
  options: FilterOptions | null;
  set: (patch: Partial<FilterState>) => void;
  reset: () => void;
  activeCount: number;
}

const EMPTY: FilterState = {
  dateFrom: "",
  dateTo: "",
  users: [],
  departments: [],
  managers: [],
  countries: [],
  kinds: [],
  apps: [],
  includeExcluded: false,
};

const FiltersContext = createContext<Filters | null>(null);

/** `enabled`: whether to load the filter choices. They list people and
 *  departments, so only the organisation view may have them. */
export function FiltersProvider({ children, enabled }: { children: ReactNode; enabled: boolean }) {
  const [state, setState] = useState<FilterState>(EMPTY);
  const [options, setOptions] = useState<FilterOptions | null>(null);

  useEffect(() => {
    if (!enabled) {
      setOptions(null);
      return;
    }
    (async () => {
      try {
        setOptions(await api<FilterOptions>("/metrics/filters"));
      } catch {
        /* ignore — filters are optional */
      }
    })();
  }, [enabled]);

  const value = useMemo<Filters>(() => {
    const set = (patch: Partial<FilterState>) => setState((s) => ({ ...s, ...patch }));
    const reset = () => setState(EMPTY);
    const activeCount =
      (state.dateFrom ? 1 : 0) +
      (state.dateTo ? 1 : 0) +
      state.users.length +
      state.departments.length +
      state.managers.length +
      state.countries.length +
      state.kinds.length +
      state.apps.length +
      (state.includeExcluded ? 1 : 0);
    return { ...state, options, set, reset, activeCount };
  }, [state, options]);

  return <FiltersContext.Provider value={value}>{children}</FiltersContext.Provider>;
}

export function useFilters(): Filters {
  const ctx = useContext(FiltersContext);
  if (!ctx) throw new Error("useFilters must be used within FiltersProvider");
  return ctx;
}

/** Serialise active filters into a metrics query string (repeated params). */
export function metricsQuery(f: FilterState): string {
  const p = new URLSearchParams();
  if (f.dateFrom) p.set("date_from", f.dateFrom);
  if (f.dateTo) p.set("date_to", f.dateTo);
  f.users.forEach((v) => p.append("user", v));
  f.departments.forEach((v) => p.append("department", v));
  f.managers.forEach((v) => p.append("manager", v));
  f.countries.forEach((v) => p.append("country", v));
  f.kinds.forEach((v) => p.append("kind", v));
  // The app slicer moved into the shared bar in phase 7b, so every page's
  // request carries it. The pages that are about Cowork accept it and ignore
  // it — refusing it would break a page the moment somebody arrived from Usage
  // with "Word" still chosen — and the bar says so on those pages rather than
  // quietly doing nothing (`docs/parity.md` row 33).
  f.apps.forEach((v) => p.append("app", v));
  if (f.includeExcluded) p.set("include_excluded", "true");
  const s = p.toString();
  return s ? `?${s}` : "";
}

/** A dependency key so effects re-run when any filter changes. */
export function filterDeps(f: FilterState): string {
  return metricsQuery(f);
}
