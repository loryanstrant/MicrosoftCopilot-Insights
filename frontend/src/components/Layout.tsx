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
  type NavAudience,
  searchReports,
  navSections,
  readOpenSections,
  sectionForPath,
} from "../lib/navSections";
import { useTheme } from "../theme/ThemeContext";
import CustomerLogo, { useHasCustomerBranding } from "./CustomerLogo";
import SvgDefs from "./SvgDefs";

function navClass({ isActive }: { isActive: boolean }, nested = false): string {
  return [
    "flex items-center gap-2 rounded-lg px-2 py-2 font-medium transition-colors",
    nested ? "text-[13px]" : "text-sm",
    isActive
      ? "bg-brand-600 text-white"
      : "text-slate-900 hover:bg-slate-100 dark:text-slate-200 dark:hover:bg-slate-700 dark:hover:text-white",
  ].join(" ");
}

const icons: Record<string, string> = {
  "/overview": "M2 10 10 2l8 8M4 8v10h4v-6h4v6h4V8",
  "/adoption": "M2 17a5 5 0 0 1 10 0M10 9a3 3 0 1 1-6 0 3 3 0 1 1 6 0M12 3a3 3 0 1 1 0 6q6 0 6 6",
  "/prompt-quality": "M2 2h16v16H2zM2 11h4l2-6 4 10 2-5h4",
  "/cost-summary": "M2 2v16h16M5 14l4-4 3 2 6-7",
  "/outcomes": "M3 18V2l7 2 7-2v9l-7 2-7-2",
  "/licences": "M2 4h16v12H2zM2 8h16M13 12h2",
  "/me": "M14 6a4 4 0 1 1-8 0 4 4 0 1 1 8 0M3 18a7 7 0 0 1 14 0",
  "/run-history": "M18 10a8 8 0 1 1-16 0 8 8 0 1 1 16 0M10 5v5l4 2",
  "/help": "M6 6a4 4 0 1 1 6 3.5Q10 11 10 13M10 16v1",
  "/about": "M18 10a8 8 0 1 1-16 0 8 8 0 1 1 16 0M10 9v5M10 6v.5",
  adoption: "M2 4h2m3 0h11M2 10h2m3 0h11M2 16h2m3 0h11",
  cowork: "M2 6h16v11H2zM7 6V3h6v3M2 9l8 3 8-3",
  administration: "M2 5h16M2 15h16M6 2v6m8 4v6",
  search: "M9 15a6 6 0 1 1 0-12 6 6 0 1 1 0 12M13 13l5 5",
};

function NavIcon({ name }: { name: string }) {
  return <svg aria-hidden width="16" height="16" viewBox="0 0 20 20" className="shrink-0"
    fill="none" stroke="currentColor" strokeWidth="1.4" strokeLinecap="round" strokeLinejoin="round">
    <path d={icons[name] ?? "M4 2h9l3 3v13H4z"} />
  </svg>;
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
  icon,
  label,
  open,
  here,
  controls,
  onToggle,
}: {
  icon: string;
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
      className={`${navClass({ isActive: false })} w-full text-left`}
    >
      <NavIcon name={icon} />
      <span className="flex-1">{label}</span>
      <span aria-hidden>{open ? "▾" : "▸"}</span>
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

export default function Layout({ children, audience }: { children: ReactNode; audience: NavAudience }) {
  const { user, logout } = useAuth();
  const { theme, toggle } = useTheme();
  const hasCustomerBranding = useHasCustomerBranding();
  const primaryName = user?.display_name ?? user?.upn ?? user?.username;
  const identifier = user?.upn ?? user?.username;
  // Below md the sidebar isn't there to share a row with main any more — it
  // becomes an off-canvas drawer, so its own open/close state lives here.
  const [mobileNavOpen, setMobileNavOpen] = useState(false);
  const drawerRef = useRef<HTMLElement>(null);
  const toggleRef = useRef<HTMLButtonElement>(null);
  const mainRef = useRef<HTMLElement>(null);
  const { pathname } = useLocation();

  const sections = useMemo(() => navSections(audience), [audience]);
  const activeSection = sectionForPath(sections, pathname);
  const dialog = useRef<HTMLDialogElement>(null);
  const searchInput = useRef<HTMLInputElement>(null);
  const [query, setQuery] = useState("");
  const results = searchReports(sections, query);
  const openSearch = useCallback(() => {
    setQuery("");
    dialog.current?.showModal();
    searchInput.current?.focus();
  }, []);

  useEffect(() => {
    const shortcut = (e: KeyboardEvent) => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k" && !e.altKey) {
        e.preventDefault();
        if (!dialog.current?.open) openSearch();
      }
    };
    window.addEventListener("keydown", shortcut);
    return () => window.removeEventListener("keydown", shortcut);
  }, [openSearch]);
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
    if (!mobileNavOpen) return;
    setMobileNavOpen(false);
    requestAnimationFrame(() => toggleRef.current?.focus());
  }, [mobileNavOpen]);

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
      if (e.key === "Escape" && !dialog.current?.open) closeNav();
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
      <dialog ref={dialog} aria-label="Search reports" onClose={() => setQuery("")}
        className="m-auto w-[min(30rem,92vw)] rounded-xl bg-white p-4 text-slate-900 shadow-xl backdrop:bg-slate-900/40 dark:bg-slate-800 dark:text-white">
        <div className="flex items-center gap-3">
          <input ref={searchInput} className="input min-w-0 flex-1" type="text" aria-label="Search reports"
            placeholder="Search reports" value={query} onChange={(e) => setQuery(e.target.value)}
            onKeyDown={(e) => {
              const first = dialog.current?.querySelector("a");
              if (e.key === "Enter" && !e.nativeEvent.isComposing) first?.click();
              if (e.key === "ArrowDown") first?.focus();
            }} />
          <button type="button" aria-label="Close search" className="p-2" onClick={() => dialog.current?.close()}>✕</button>
        </div>
        <div className="mt-3 max-h-[55dvh] overflow-y-auto p-1">
          {!results.length && <p role="status">No matching reports</p>}
          {results.map((item) => <NavLink key={item.to} to={item.to} className={navClass}
            onClick={() => { dialog.current?.close(); closeNav(); }}>{item.label}</NavLink>)}
        </div>
      </dialog>
      <header className={`flex items-center gap-3 border-b border-slate-200 px-4 py-3 dark:border-slate-700 md:hidden ${mobileNavOpen ? "invisible" : ""}`}>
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
        aria-label="Sidebar"
        className={`fixed inset-y-0 left-0 z-40 flex w-60 max-w-[90vw] shrink-0 flex-col overflow-y-auto border-r border-slate-200 bg-white shadow-xl dark:border-slate-700 dark:bg-slate-800 md:static md:visible md:z-auto md:shadow-none ${
          mobileNavOpen ? "visible" : "invisible"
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
        <div className="flex items-center gap-3 px-4 py-4">
          <BrandMark />
          <div>
            <div className="text-sm font-semibold text-brand-600 dark:text-brand-500">
              Microsoft Copilot
            </div>
            <div className="text-lg font-bold leading-tight text-slate-900 dark:text-white">
              Insights
            </div>
          </div>
          <button type="button" aria-label="Close navigation" onClick={closeNav} className="ml-auto p-1 md:hidden">✕</button>
        </div>
        <button type="button" aria-keyshortcuts="Control+k Meta+k" aria-haspopup="dialog"
          className="mx-3 flex items-center gap-2 rounded-lg border border-slate-200 px-3 py-2 text-sm text-slate-600 hover:bg-slate-50 dark:border-slate-600 dark:text-slate-200 dark:hover:bg-slate-700"
          onClick={openSearch}>
          <NavIcon name="search" /> Search reports <kbd className="ml-auto text-xs">Ctrl K</kbd>
        </button>
        <nav aria-label="Reports" className="min-h-48 flex-1 space-y-1 overflow-y-auto px-3 pb-3" onClick={(e) => {
          if ((e.target as Element).closest("a")) closeNav();
        }}>
          {sections.map((section) => {
            const heading = section.heading && <h2 className="px-2 pb-2 pt-6 text-[11px] font-bold uppercase text-slate-600 dark:text-slate-300">{section.heading}</h2>;
            if (section.id === "organisation" || section.items.length === 1) {
              return (
                <div key={section.id} className="space-y-1">
                  {heading}
                  {section.items.map((item) => (
                    <NavLink key={item.to} to={item.to} className={navClass}>
                      <NavIcon name={item.to} />{item.label}
                    </NavLink>
                  ))}
                </div>
              );
            }
            const open = openSections[section.id] ?? false;
            const panelId = `nav-section-${section.id}`;
            return (
              <div key={section.id}>
                {heading}
                <NavSectionToggle
                  icon={section.id}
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
        <div className="shrink-0 space-y-3 border-t border-slate-200 px-3 py-3 text-sm dark:border-slate-700">
          <button
            onClick={toggle}
            className="flex w-full items-center justify-between rounded-lg border border-slate-200 px-3 py-1.5 text-sm text-slate-600 hover:bg-slate-50 dark:border-slate-600 dark:text-slate-300 dark:hover:bg-slate-700"
          >
            <span>{theme === "dark" ? "Dark" : "Light"} mode</span>
            <span aria-hidden>{theme === "dark" ? "🌙" : "☀️"}</span>
          </button>
          <div className="flex items-center gap-2">
            <span aria-hidden className="grid h-8 w-8 shrink-0 place-items-center rounded-full bg-brand-50 text-xs font-semibold text-brand-700 dark:bg-slate-700 dark:text-brand-300">
              {primaryName?.trim().split(/\s+/).slice(0, 2).map(part => part[0]).join("").toUpperCase()}
            </span>
            <div className="min-w-0 flex-1">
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
            <div className="text-xs uppercase tracking-wide text-slate-600 dark:text-slate-300">
              {user?.role}
            </div>
            </div>
            <button
              onClick={logout}
              className="shrink-0 rounded-lg border border-slate-200 px-2 py-1.5 text-sm text-slate-600 hover:bg-slate-50 dark:border-slate-600 dark:text-slate-300 dark:hover:bg-slate-700"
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
