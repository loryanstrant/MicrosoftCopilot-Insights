import {
  type ReactNode,
  useCallback,
  useEffect,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
} from "react";
import { NavLink, useLocation } from "react-router-dom";
import { useAuth } from "../auth/AuthContext";
import {
  NAV_OPEN_KEY,
  landingPath,
  navSections,
  readOpenSections,
  sectionForPath,
} from "../lib/navSections";
import { useTheme } from "../theme/ThemeContext";
import CustomerLogo, { useHasCustomerBranding } from "./CustomerLogo";
import SvgDefs from "./SvgDefs";

function navClass({ isActive }: { isActive: boolean }, nested = false): string {
  return [
    "block rounded-lg px-3 py-2 font-normal transition-colors",
    nested ? "text-[13px]" : "text-sm",
    isActive
      ? "bg-brand-600 text-white"
      : "text-slate-600 hover:bg-slate-100 hover:text-slate-900 dark:text-slate-300 dark:hover:bg-slate-700 dark:hover:text-white",
  ].join(" ");
}

function BrandMark() {
  return (
    <img
      src="/app-logo.png"
      alt="Microsoft Copilot Insights"
      className="h-9 w-9 shrink-0 rounded-lg object-contain"
    />
  );
}

// Saving and the state React holds are written in one place, the way the theme
// does it, so the menu on screen and the menu remembered for next time cannot
// drift apart. Storage being unavailable (a locked-down private window, where
// reading it throws rather than returning nothing) must not take the menu down
// with it, in either direction.
function rememberOpen(state: Record<string, boolean>): Record<string, boolean> {
  try {
    localStorage.setItem(NAV_OPEN_KEY, JSON.stringify(state));
  } catch {
    /* the menu still works for this visit; it just won't be remembered */
  }
  return state;
}

function loadOpen(): Record<string, boolean> {
  try {
    return readOpenSections(localStorage.getItem(NAV_OPEN_KEY));
  } catch {
    return {};
  }
}

function NavSectionToggle({
  label,
  open,
  here,
  controls,
  onToggle,
}: {
  label: string;
  open: boolean;
  here: boolean;
  controls: string;
  onToggle: () => void;
}) {
  return (
    <button
      type="button"
      aria-expanded={open}
      aria-controls={controls}
      onClick={(e) => {
        // The whole nav closes the mobile drawer when clicked; folding a
        // section open is not leaving the page, so it must not.
        e.stopPropagation();
        onToggle();
      }}
      className={[
        "mt-2 flex w-full items-center justify-between gap-2 rounded-lg border px-3 py-2",
        "border-slate-200 bg-slate-100 text-left text-sm font-semibold text-slate-700 transition-colors",
        "hover:bg-slate-200 dark:border-slate-600 dark:bg-slate-700 dark:text-slate-200 dark:hover:bg-slate-600",
      ].join(" ")}
    >
      <span className="flex min-w-0 items-center gap-1.5">
        {/* A triangle that points down when the section is open and along when
            it is shut: the state is a shape, never a colour. */}
        <span aria-hidden>{open ? "▾" : "▸"}</span>
        <span className="truncate">{label}</span>
      </span>
      {/* The headings used to carry a count of the pages inside. It told the
          reader nothing he wanted — he knows what Adoption holds once he has
          opened it — so the only thing on the right now is the mark saying the
          page on screen is folded away in here. */}
      {here && !open && (
        <span className="flex shrink-0 items-center gap-1">
          <span aria-hidden title="The page you are on is in here">
            ●
          </span>
          <span className="sr-only">the page you are on is in here</span>
        </span>
      )}
    </button>
  );
}

export default function Layout({ children }: { children: ReactNode }) {
  const { user, logout } = useAuth();
  const { theme, toggle } = useTheme();
  const hasCustomerBranding = useHasCustomerBranding();
  const canViewOrg = user?.can_view_org ?? false;
  const canViewExec = user?.can_view_exec ?? false;
  const hasPersonal = user?.has_personal_view ?? false;
  const primaryName = user?.display_name ?? user?.upn ?? user?.username;
  const identifier = user?.upn ?? user?.username;
  // Below md the sidebar isn't there to share a row with main any more — it
  // becomes an off-canvas drawer, so its own open/close state lives here.
  const [mobileNavOpen, setMobileNavOpen] = useState(false);
  const drawerRef = useRef<HTMLElement>(null);
  const toggleRef = useRef<HTMLButtonElement>(null);
  const mainRef = useRef<HTMLElement>(null);
  const { pathname } = useLocation();

  // With every role switched on the menu was thirty-six rows long and ran off
  // the bottom of the screen. Folded, it is about a dozen: one row per section,
  // plus the one-page sections shown as plain links.
  const audience = useMemo(
    () => ({
      hasPersonal,
      canViewExec,
      canViewOrg,
      isAdmin: user?.role === "admin",
    }),
    [hasPersonal, canViewExec, canViewOrg, user?.role],
  );
  const sections = useMemo(() => navSections(audience), [audience]);
  // "/" shows the landing page in place rather than redirecting to it, so the
  // address alone does not say which page is on screen.
  const activeSection = sectionForPath(
    sections,
    pathname === "/" ? landingPath(audience) : pathname,
  );
  const [openSections, setOpenSections] = useState<Record<string, boolean>>(loadOpen);
  const arrivedFrom = useRef<string | null>(null);

  // You arrive with the section you have landed in open, so the page you are on
  // is visible without hunting for it — on a first visit, after a redirect, or
  // following a link from inside another page.
  //
  // The exception is the one state that would otherwise be impossible to keep:
  // a section you deliberately folded away while standing in it. Reloading that
  // page is not going anywhere, so the fold survives it, and the heading says
  // the page you are on is inside. Walking away and coming back opens it again.
  useEffect(() => {
    if (!activeSection) return;
    const movedHere = arrivedFrom.current !== null && arrivedFrom.current !== activeSection;
    arrivedFrom.current = activeSection;
    setOpenSections((prev) => {
      if (prev[activeSection]) return prev;
      if (!movedHere && prev[activeSection] === false) return prev;
      return rememberOpen({ ...prev, [activeSection]: true });
    });
  }, [activeSection]);

  const toggleSection = useCallback((id: string) => {
    setOpenSections((prev) => rememberOpen({ ...prev, [id]: !prev[id] }));
  }, []);

  // Every page opens at its own top. The element that scrolls is <main>, not
  // the window, so the browser has no scroll position of its own to restore
  // and `window.scrollTo` would do nothing: without this, leaving a page
  // half-way down dropped you half-way down the next one.
  // Keyed on the path alone, so that if a page ever moves its state into the
  // query string, changing it leaves you where you were reading. (Today the
  // filter bar keeps its state in React context, so nothing writes to the
  // query string at all.)
  // Before paint rather than after, so the new page is never briefly shown at
  // the old offset.
  useLayoutEffect(() => {
    const main = mainRef.current;
    if (main) main.scrollTop = 0;
  }, [pathname]);

  // Closing hands the keyboard back to the button that opened the drawer.
  // Without that, dismissing it leaves focus on an element that has just slid
  // off screen, and the next Tab starts again from the top of the document.
  const closeNav = useCallback(() => {
    setMobileNavOpen(false);
    toggleRef.current?.focus();
  }, []);

  useEffect(() => {
    const main = mainRef.current;
    if (!mobileNavOpen) {
      main?.removeAttribute("inert");
      return;
    }
    // The page behind the drawer is covered by the dimmer, so it has to be out
    // of the keyboard's reach as well — otherwise Tab walks straight through
    // the drawer into content nobody can see.
    main?.setAttribute("inert", "");
    drawerRef.current?.focus();
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") closeNav();
    };
    // Widening past the breakpoint puts the sidebar back in the row, where an
    // "open drawer" is a state that no longer means anything.
    const wide = window.matchMedia("(min-width: 768px)");
    const onWide = () => wide.matches && setMobileNavOpen(false);
    window.addEventListener("keydown", onKey);
    wide.addEventListener("change", onWide);
    return () => {
      window.removeEventListener("keydown", onKey);
      wide.removeEventListener("change", onWide);
      main?.removeAttribute("inert");
    };
  }, [mobileNavOpen, closeNav]);

  return (
    <div className="relative flex h-dvh min-h-0 flex-col overflow-clip md:flex-row">
      <SvgDefs />
      <header className="flex items-center gap-3 border-b border-slate-200 px-4 py-3 dark:border-slate-700 md:hidden">
        <button
          type="button"
          ref={toggleRef}
          onClick={() => (mobileNavOpen ? closeNav() : setMobileNavOpen(true))}
          aria-expanded={mobileNavOpen}
          aria-controls="app-sidebar"
          aria-label={mobileNavOpen ? "Close the menu" : "Open the menu"}
          className="flex h-9 w-9 shrink-0 items-center justify-center rounded-lg border border-slate-200 text-slate-600 hover:bg-slate-50 dark:border-slate-600 dark:text-slate-300 dark:hover:bg-slate-700"
        >
          <span aria-hidden>{mobileNavOpen ? "✕" : "☰"}</span>
        </button>
        <BrandMark />
        <span className="text-sm font-semibold text-slate-900 dark:text-white">
          Microsoft Copilot Insights
        </span>
      </header>
      {mobileNavOpen && (
        <button
          type="button"
          aria-label="Close the menu"
          className="fixed inset-0 z-30 bg-slate-900/40 md:hidden"
          onClick={closeNav}
        />
      )}
      <aside
        id="app-sidebar"
        ref={drawerRef}
        tabIndex={-1}
        className={`fixed inset-y-0 left-0 z-40 flex w-60 shrink-0 flex-col overflow-hidden border-r border-slate-200 bg-white shadow-xl transition-transform duration-200 dark:border-slate-700 dark:bg-slate-800 md:static md:z-auto md:translate-x-0 md:shadow-none md:transition-none ${
          mobileNavOpen ? "translate-x-0" : "-translate-x-full"
        }`}
      >
        {/* The customer's own logo, above the product mark and separated from
            it by a hairline. Its own strip rather than a square beside the
            product mark, because corporate logos are usually wide wordmarks
            and a 36px square slot shrinks one to an illegible sliver. */}
        {hasCustomerBranding && (
          <div className="flex items-center border-b border-slate-200 px-5 py-3 dark:border-slate-700">
            <CustomerLogo placement="sidebar" />
          </div>
        )}
        <div className="flex items-center gap-3 px-5 py-5">
          <BrandMark />
          <div>
            <div className="text-sm font-semibold text-brand-600 dark:text-brand-500">
              Microsoft Copilot
            </div>
            <div className="text-lg font-bold leading-tight text-slate-900 dark:text-white">
              Insights
            </div>
          </div>
        </div>
        <nav className="min-h-0 flex-1 space-y-1 overflow-y-auto px-3" onClick={closeNav}>
          {sections.map((section) => {
            // A heading over a single page hides nothing and costs a click to
            // get past — Your coaching and About are one page each — so those
            // are shown as the link itself, under no heading at all.
            if (section.items.length === 1) {
              const only = section.items[0];
              return (
                <div key={section.id} className="pt-4">
                  <NavLink to={only.to} className={navClass}>
                    {only.label}
                  </NavLink>
                </div>
              );
            }
            const open = openSections[section.id] ?? false;
            const panelId = `nav-section-${section.id}`;
            return (
              <div key={section.id}>
                <NavSectionToggle
                  label={section.label}
                  open={open}
                  here={section.id === activeSection}
                  controls={panelId}
                  onToggle={() => toggleSection(section.id)}
                />
                {/* Hidden rather than removed, so the button it belongs to
                    always points at something real for a screen reader. */}
                <div id={panelId} hidden={!open} className="space-y-1 pb-1 pl-5 pt-1">
                  {section.items.map((item) => (
                    <NavLink key={item.to} to={item.to} className={(state) => navClass(state, true)}>
                      {item.label}
                    </NavLink>
                  ))}
                </div>
              </div>
            );
          })}
        </nav>
        <div className="shrink-0 space-y-3 border-t border-slate-200 px-4 py-4 text-sm dark:border-slate-700">
          <button
            onClick={toggle}
            className="flex w-full items-center justify-between rounded-lg border border-slate-200 px-3 py-1.5 text-sm text-slate-600 hover:bg-slate-50 dark:border-slate-600 dark:text-slate-300 dark:hover:bg-slate-700"
          >
            <span>{theme === "dark" ? "Dark" : "Light"} mode</span>
            <span aria-hidden>{theme === "dark" ? "🌙" : "☀️"}</span>
          </button>
          <div>
            <div
              className="truncate font-medium text-slate-800 dark:text-slate-100"
              title={primaryName}
            >
              {primaryName}
            </div>
            {/* The identifier line is the UPN, not the account name: with demo
                data bound, the local admin is a directory person whose account
                name ("admin") says nothing about who is on screen. Suppressed
                when it would only repeat the line above it. */}
            {identifier && identifier !== primaryName && (
              <div
                className="truncate text-xs text-slate-400 dark:text-slate-500"
                title={identifier}
              >
                {identifier}
              </div>
            )}
            <div className="mb-3 mt-1 text-xs uppercase tracking-wide text-slate-400">
              {user?.role}
            </div>
            <button
              onClick={logout}
              className="w-full rounded-lg border border-slate-200 px-3 py-1.5 text-sm text-slate-600 hover:bg-slate-50 dark:border-slate-600 dark:text-slate-300 dark:hover:bg-slate-700"
            >
              Sign out
            </button>
          </div>
        </div>
      </aside>
      <main ref={mainRef} className="min-h-0 min-w-0 flex-1 overflow-auto">
        <div className="mx-auto w-full max-w-[1600px] px-4 py-8 md:px-8">{children}</div>
      </main>
    </div>
  );
}
