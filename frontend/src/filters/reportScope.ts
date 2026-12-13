import type { FilterState } from "./FiltersContext";
import { navSections, type NavAudience } from "../lib/navSections.ts";

const dimensions = {
  dateFrom: "From", dateTo: "To", users: "Person", departments: "Department",
  managers: "Manager", countries: "Country", kinds: "Task type", apps: "Copilot app",
  offices: "Office", chatTypes: "Chat type", includeExcluded: "Test activity",
};
type Dimension = keyof typeof dimensions;
const people: Dimension[] = ["users", "departments", "managers", "countries"];
const independent = ["/users", "/people-coaching", "/opportunities", "/me", "/outcomes"];
const executive = ["/adoption", "/cost-summary", "/briefing", "/outcomes"];
const cowork = ["/cost-summary", "/cost", "/tools", "/schedules", "/wastage"];

export function reportPath(path: string) {
  return path.toLowerCase().replace(/\/+$/, "") || "/";
}

export function reportScope(pathname: string, org: boolean, selection: FilterState, empty: FilterState) {
  const path = reportPath(pathname);
  const blocked = new Set<Dimension>();
  if (!org || executive.includes(path)) people.forEach(key => blocked.add(key));
  if (!org || !["/usage", "/where-used", "/coaching-pairs", "/source-comparison"].includes(path)) blocked.add("offices");
  // Coaching pairs uses directory conversation-type codes, not Work/Web/Temporary.
  if (!org || !["/usage", "/where-used"].includes(path)) blocked.add("chatTypes");
  if (cowork.includes(path) || path === "/adoption") blocked.add("apps");
  if (["/schedules", "/wastage", "/source-comparison", "/where-used"].includes(path)) blocked.add("kinds");
  if (path === "/where-used") {
    blocked.add("users");
    blocked.add("countries");
    blocked.add("includeExcluded");
  }
  const keys = Object.keys(dimensions) as Dimension[];
  if (independent.includes(path)) keys.forEach(key => blocked.add(key));
  const applied = { ...selection };
  const paused: string[] = [];
  let activeCount = 0;
  for (const key of keys) {
    const value = selection[key];
    const count = Array.isArray(value) ? value.length : Number(!!value);
    if (blocked.has(key)) {
      Object.assign(applied, { [key]: empty[key] });
      if (count) paused.push(dimensions[key]);
    } else activeCount += count;
  }
  const resetPatch = Object.fromEntries(Object.entries(empty).filter(([k]) => !blocked.has(k as Dimension)));
  return { applied, paused, activeCount, blocked, resetPatch };
}

export const related: Record<string, string[]> = {
  "/overview": ["/adoption", "/prompt-quality", "/cost-summary", "/outcomes"],
  "/outcomes": ["/overview", "/adoption", "/cost-summary"],
  "/briefing": ["/overview", "/adoption", "/cost-summary"],
  "/adoption": ["/overview", "/usage", "/leaderboards", "/outcomes"],
  "/cost-summary": ["/overview", "/cost", "/licences"],
  "/usage": ["/where-used", "/leaderboards", "/conversations"],
  "/where-used": ["/usage", "/coaching-pairs"],
  "/leaderboards": ["/usage", "/coaching-pairs"],
  "/source-comparison": ["/usage", "/where-used"],
  "/prompt-quality": ["/frustrated-prompts", "/people-coaching", "/conversations", "/outcomes"],
  "/conversations": ["/prompt-quality", "/usage"],
  "/frustrated-prompts": ["/prompt-quality", "/conversations"],
  "/people-coaching": ["/prompt-quality", "/coaching-pairs"],
  "/coaching-pairs": ["/laggards", "/people-coaching"],
  "/laggards": ["/coaching-pairs", "/licences"],
  "/licences": ["/laggards", "/users"],
  "/users": ["/licences", "/usage"],
  "/patterns": ["/usage", "/conversations"],
  "/use-cases": ["/opportunities", "/prompt-quality"],
  "/opportunities": ["/use-cases", "/prompt-quality"],
  "/cost": ["/cost-summary", "/wastage", "/tools"],
  "/tools": ["/cost", "/schedules"],
  "/schedules": ["/wastage", "/tools"],
  "/wastage": ["/schedules", "/licences"],
};

export function permittedReports(audience: NavAudience) {
  return new Map(navSections(audience).flatMap(section => section.items)
    .filter(item => Object.prototype.hasOwnProperty.call(related, item.to)).map(item => [item.to, item.label]));
}

export interface Visit {
  path: string;
  selection: FilterState;
  person?: string;
  from?: string;
  local: Map<string, unknown>;
}

export function nextVisit(path: string, selection: FilterState, from?: string,
  patch?: Partial<FilterState>, person?: string): Visit {
  return { path: reportPath(path), selection: { ...selection, ...patch }, from, person, local: new Map() };
}

export function resolveVisit(path: string, action: string, previous: Visit, empty: FilterState,
  restored?: Visit, pending?: Visit) {
  if (action === "POP") return restored ?? nextVisit(path, empty);
  if (action === "PUSH" && pending?.path === path) return pending;
  return nextVisit(path, previous.selection, action === "PUSH" ? previous.path : undefined);
}
