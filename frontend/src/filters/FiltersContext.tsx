import {
  createContext,
  useContext,
  useEffect,
  useMemo,
  useRef,
  useLayoutEffect,
  useState,
  type ReactNode,
} from "react";
import { api } from "../api/client";
import type { FilterOptions } from "../api/types";
import { useLocation, useNavigate, useNavigationType } from "react-router-dom";
import { useAuth } from "../auth/AuthContext";
import { nextVisit, permittedReports, reportScope, resolveVisit, type Visit } from "./reportScope";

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
  offices?: string[];
  chatTypes?: string[];
}

export interface Filters extends FilterState {
  options: FilterOptions | null;
  set: (patch: Partial<FilterState>) => void;
  reset: () => void;
  activeCount: number;
  paused: string[];
  blocked: ReturnType<typeof reportScope>["blocked"];
  clearPaused: () => void;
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
  offices: [],
  chatTypes: [],
};

const FiltersContext = createContext<Filters | null>(null);
const Journey = createContext<{
  visit: Visit;
  destinations: Map<string, string>;
  go: (path: string, patch?: Partial<FilterState>, person?: string) => void;
} | null>(null);

export function useJourney() {
  const journey = useContext(Journey);
  if (!journey) throw new Error("Report navigation needs FiltersProvider");
  return journey;
}

/** Keep view choices with this visit, never in browser history or persistent storage. */
export function useReportState<T>(name: string, initial: T) {
  const { visit: { local } } = useJourney();
  const read = () => local.has(name) ? local.get(name) as T : initial;
  const [state, setState] = useState(() => ({ local, value: read() }));
  if (state.local !== local) setState({ local, value: read() });
  useLayoutEffect(() => { local.set(name, state.value); }, [local, name, state.value]);
  const set = (value: React.SetStateAction<T>) => setState(old => ({
    local, value: typeof value === "function" ? (value as (previous: T) => T)(old.value) : value,
  }));
  return [state.value, set] as const;
}

/** `enabled`: whether to load the filter choices. They list people and
 *  departments, so only the organisation view may have them. */
export function FiltersProvider({ children, enabled }: { children: ReactNode; enabled: boolean }) {
  const { user } = useAuth();
  return <SessionFilters key={JSON.stringify([user?.username, enabled, user?.can_view_exec, user?.can_read_prompts])}
    enabled={enabled}>{children}</SessionFilters>;
}

function SessionFilters({ children, enabled }: { children: ReactNode; enabled: boolean }) {
  const { user } = useAuth();
  const { pathname, key } = useLocation();
  const action = useNavigationType();
  const navigate = useNavigate();
  const destinations = useMemo(() => permittedReports({
    canViewOrg: enabled, canViewExec: !!user?.can_view_exec, hasPersonal: false, isAdmin: false,
  }), [enabled, user?.can_view_exec]);
  const visits = useRef(new Map<string, Visit>());
  const pending = useRef<Visit>();
  const [current, setCurrent] = useState(() => ({ key, visit: nextVisit(pathname, EMPTY) }));
  const { visit } = current;
  // Resolve synchronously before consumers can issue a request for the wrong visit.
  if (key !== current.key) {
    setCurrent({ key, visit: resolveVisit(pathname, action, visit, EMPTY, visits.current.get(key), pending.current) });
  }
  useLayoutEffect(() => {
    pending.current = undefined;
    visits.current.set(key, visit);
  }, [key, visit]);
  const go = (path: string, patch?: Partial<FilterState>, person?: string) => {
    if (!destinations.has(path)) return;
    pending.current = nextVisit(path, visit.selection, visit.path, patch, person);
    navigate(path);
  };
  const [options, setOptions] = useState<FilterOptions | null>(null);

  useEffect(() => {
    if (!enabled) {
      setOptions(null);
      return;
    }
    let active = true;
    (async () => {
      try {
        const choices = await api<FilterOptions>("/metrics/filters");
        if (active) setOptions(choices);
      } catch {
        /* ignore — filters are optional */
      }
    })();
    return () => { active = false; };
  }, [enabled]);

  const value = useMemo<Filters>(() => {
    const { applied, activeCount, paused, blocked, resetPatch } = reportScope(pathname, enabled, visit.selection, EMPTY);
    const set = (patch: Partial<FilterState>) => setCurrent(old => old.key !== key ? old : ({
      key, visit: { ...old.visit, selection: { ...old.visit.selection, ...patch } },
    }));
    const reset = () => set(resetPatch);
    const directory = !blocked.has("users") || ["/where-used", "/people-coaching"].includes(visit.path);
    return { ...applied, options: directory ? options : null, set, reset, activeCount, paused, blocked,
      clearPaused: () => set(applied) };
  }, [key, visit, pathname, enabled, options]);

  return <Journey.Provider value={{ visit, destinations, go }}>
    <FiltersContext.Provider value={value}>{children}</FiltersContext.Provider>
  </Journey.Provider>;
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
  f.apps.forEach((v) => p.append("app", v));
  f.offices?.forEach(v => p.append("office", v));
  f.chatTypes?.forEach(v => p.append("chat_type", v));
  if (f.includeExcluded) p.set("include_excluded", "true");
  const s = p.toString();
  return s ? `?${s}` : "";
}

/** A dependency key so effects re-run when any filter changes. */
export function filterDeps(f: FilterState): string {
  return metricsQuery(f);
}
