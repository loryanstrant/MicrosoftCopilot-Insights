// Sidebar and report search share the same permitted destinations.

export interface NavItem {
  to: string;
  label: string;
}

export interface NavSection {
  id: string;
  label: string;
  heading?: string;
  items: NavItem[];
}

export interface NavAudience {
  hasPersonal: boolean;
  canViewExec: boolean;
  canViewOrg: boolean;
  isAdmin: boolean;
}

/** Which sections this person may see, with their pages, in menu order. */
export function navSections(audience: NavAudience): NavSection[] {
  const sections: NavSection[] = [];

  const primary: NavItem[] = [];
  if (audience.canViewExec) {
    primary.push({ to: "/overview", label: "Overview" },
      { to: "/adoption", label: "Adoption & engagement" });
  }
  if (audience.canViewOrg) primary.push({ to: "/prompt-quality", label: "Effectiveness" });
  if (audience.canViewExec) primary.push(
    { to: "/cost-summary", label: "Value & ROI" },
    { to: "/outcomes", label: "Outcomes & targets" },
  );
  if (primary.length) {
    sections.push({ id: "organisation", label: "Organisation", heading: "Organisation", items: primary });
  }

  if (audience.canViewOrg) {
    sections.push(
      {
        id: "adoption",
        label: "Apps & usage",
        heading: "Explore",
        items: [
          { to: "/usage", label: "Usage" },
          { to: "/where-used", label: "Where it’s used" },
          { to: "/source-comparison", label: "Source comparison" },
          { to: "/leaderboards", label: "Leaderboards" },
          { to: "/patterns", label: "Patterns" },
          { to: "/laggards", label: "Laggards" },
          { to: "/coaching-pairs", label: "Coaching pairs" },
        ],
      },
      {
        id: "licences",
        label: "Licences",
        items: [{ to: "/licences", label: "Licences" }],
      },
      {
        id: "cowork",
        label: "Cowork",
        items: [
          { to: "/schedules", label: "Schedules" },
          { to: "/wastage", label: "Wastage" },
          { to: "/tools", label: "Tools & models" },
        ],
      },
    );
  }

  const reports: NavItem[] = [];
  if (audience.canViewExec) reports.push({ to: "/briefing", label: "Executive briefing" });
  if (audience.canViewOrg) reports.push(
    { to: "/frustrated-prompts", label: "Frustrated prompts" },
    { to: "/people-coaching", label: "People coaching" },
    { to: "/conversations", label: "Conversations" },
    { to: "/use-cases", label: "Use cases" },
    { to: "/opportunities", label: "Opportunities" },
    { to: "/cost", label: "Cost" },
    { to: "/users", label: "Tenant users" },
  );
  if (reports.length) sections.push({ id: "reports", label: "All reports",
    heading: audience.canViewOrg ? undefined : "Explore", items: reports });

  if (audience.hasPersonal) {
    sections.push({ id: "you", label: "Personal", heading: "Personal",
      items: [{ to: "/me", label: "Your coaching" }] });
  }
  if (audience.isAdmin) {
    sections.push({ id: "freshness", label: "Data freshness",
      items: [{ to: "/run-history", label: "Data freshness" }] });
    sections.push({
      id: "administration",
      label: "Administration",
      items: [
        { to: "/admin-overview", label: "Admin overview" },
        { to: "/settings", label: "Settings" },
        { to: "/backfill", label: "Historical backfill" },
      ],
    });
    sections.push({ id: "setup", label: "Setup guide", items: [{ to: "/help", label: "Setup guide" }] });
  }

  sections.push({
    id: "help",
    label: "Help",
    items: [{ to: "/about", label: "About" }],
  });

  return sections;
}

export function searchReports(sections: NavSection[], query: string): NavItem[] {
  const term = query.trim().toLowerCase().replace(/-/g, " ");
  return sections.flatMap(({ items }) => items.filter(({ label, to }) =>
    `${label} ${to.replace(/-/g, " ")}`.toLowerCase().includes(term)));
}

/**
 * The id of the section holding the page now on screen, or null when the
 * address belongs to no menu entry (a redirect target, say, or a page reached
 * from a link inside another page).
 */
export function sectionForPath(sections: NavSection[], pathname: string): string | null {
  for (const section of sections) {
    for (const item of section.items) {
      if (pathname === item.to || pathname.startsWith(`${item.to}/`)) return section.id;
    }
  }
  return null;
}

/** Setup takes precedence in App; otherwise prefer the reader's own data. */
export function landingPath(audience: NavAudience): string {
  if (audience.hasPersonal) return "/me";
  if (audience.canViewExec) return "/overview";
  if (audience.isAdmin) return "/admin-overview";
  return "/about";
}

/** Where the open/closed state is kept, next to `cwi_theme`. */
export const NAV_OPEN_KEY = "cwi_nav_open";

/**
 * Turn whatever is in storage into a map of section id → open.
 *
 * Anything unexpected — no value, a half-written string, an array, a number
 * where a boolean should be — means "nothing is open", which is the state a
 * first-time visitor gets. A menu is not worth a crash.
 */
export function readOpenSections(raw: string | null | undefined): Record<string, boolean> {
  if (!raw) return {};
  let parsed: unknown;
  try {
    parsed = JSON.parse(raw);
  } catch {
    return {};
  }
  if (typeof parsed !== "object" || parsed === null || Array.isArray(parsed)) return {};
  const out: Record<string, boolean> = {};
  for (const [key, value] of Object.entries(parsed as Record<string, unknown>)) {
    if (typeof value === "boolean") out[key] = value;
  }
  return out;
}
