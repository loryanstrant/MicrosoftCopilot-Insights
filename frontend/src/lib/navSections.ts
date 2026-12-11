// The left-hand menu, as data.
//
// It used to be a wall of JSX: nine headings and every link written out one
// after another, which is why nothing could fold them or say which section you
// were in. Describing the menu once, here, lets the sidebar render it and lets
// the tests check it.
//
// The sections themselves are the ones approved on 17 November 2026
// (`docs/consolidation.md` → Navigation); only the folding is new. Pages that
// approval lists but that are not built yet are simply absent rather than shown
// dead: Quality summary under At a glance is the one still missing. Tasks became
// Conversations in phase 7b, when the page widened past Cowork. Quality was
// filled in by phase 7c: Delegation became Prompt quality once the scores behind
// it covered every Copilot app, and People coaching — the person drawer that
// used to open over Delegation's people table — became the page the approved
// navigation always had. Both old addresses redirect (`App.tsx`), because a link
// in a briefing outlives a rename.
//
// Two later additions, both asked for after the first look at the built screens:
// By app, which the Copilot Usage Reporter had and this did not, and Coaching
// pairs, which used to share the Laggards page with the people it suggests
// coaching for. Two different questions, so two screens.
//
// Frustrated prompts sits under Quality beside Prompt quality, which is where
// the approved specification places it (`docs/specs/frustrated-prompts.md`):
// the findings are about one prompt at a time, like the brief score, and the
// page lists the conversations behind them.

export interface NavItem {
  to: string;
  label: string;
}

export interface NavSection {
  id: string;
  label: string;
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

  if (audience.hasPersonal) {
    sections.push({
      id: "you",
      label: "You",
      items: [{ to: "/me", label: "Your coaching" }],
    });
  }

  // Organisation links are hidden for people without access — the locked state
  // is explained once, on the personal page, rather than as a row of dead
  // links. Executives get the pages that name nobody; the organisation view
  // gets those and everything else.
  if (audience.canViewExec) {
    sections.push({
      id: "at-a-glance",
      label: "At a glance",
      items: [
        { to: "/briefing", label: "Executive briefing" },
        { to: "/overview", label: "Overview" },
        { to: "/adoption", label: "Adoption" },
        { to: "/cost-summary", label: "Cost summary" },
      ],
    });
  }

  if (audience.canViewOrg) {
    sections.push(
      {
        id: "adoption",
        label: "Adoption",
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
        id: "quality",
        label: "Quality",
        items: [
          { to: "/prompt-quality", label: "Prompt quality" },
          { to: "/frustrated-prompts", label: "Frustrated prompts" },
          { to: "/people-coaching", label: "People coaching" },
          { to: "/conversations", label: "Conversations" },
        ],
      },
      {
        id: "what-its-used-for",
        label: "What it’s used for",
        items: [
          { to: "/use-cases", label: "Use cases" },
          { to: "/opportunities", label: "Opportunities" },
        ],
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
      {
        id: "cost-and-value",
        label: "Cost & value",
        items: [
          { to: "/cost", label: "Cost" },
          { to: "/licences", label: "Licences" },
          { to: "/users", label: "Tenant users" },
        ],
      },
    );
  }

  if (audience.isAdmin) {
    sections.push({
      id: "administration",
      label: "Administration",
      items: [
        { to: "/admin-overview", label: "Admin overview" },
        { to: "/settings", label: "Settings" },
        { to: "/backfill", label: "Historical backfill" },
        { to: "/run-history", label: "Run history" },
        { to: "/help", label: "Setup guide" },
      ],
    });
  }

  sections.push({
    id: "help",
    label: "Help",
    items: [{ to: "/about", label: "About" }],
  });

  return sections;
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

/**
 * The page "/" actually shows, as an address in the menu.
 *
 * The landing page is rendered in place rather than redirected to (`App.tsx` →
 * `landing`), so somebody who has just signed in is looking at, say, their own
 * coaching page while the address bar still says "/". Without this the menu
 * would decide no section was in use and open nothing at all, on the one load
 * that every reader gets. The order has to match `App.tsx`; the setup redirect
 * is not here because it changes the address itself.
 */
export function landingPath(audience: NavAudience): string {
  if (audience.hasPersonal) return "/me";
  if (audience.canViewOrg) return "/overview";
  if (audience.canViewExec) return "/briefing";
  if (audience.isAdmin) return "/admin-overview";
  return "/me";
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
