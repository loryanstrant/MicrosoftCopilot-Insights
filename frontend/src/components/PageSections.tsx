import { useEffect, useState } from "react";

export interface PageSection {
  id: string;
  label: string;
}

/**
 * A sticky row of links to the sections of a long page, so people can see
 * what the page holds and jump straight to it. The link for the section in
 * view is highlighted as the page scrolls.
 */
export default function PageSections({ sections, children }: { sections: PageSection[]; children?: React.ReactNode }) {
  const [current, setCurrent] = useState<string | null>(sections[0]?.id ?? null);

  useEffect(() => {
    const els = sections.map((s) => document.getElementById(s.id)).filter((e): e is HTMLElement => !!e);
    if (els.length === 0) return;
    // The section whose top has most recently passed the band just under the bar.
    const seen = new Map<string, boolean>();
    const observer = new IntersectionObserver(
      (entries) => {
        for (const e of entries) seen.set(e.target.id, e.isIntersecting);
        const first = sections.find((s) => seen.get(s.id));
        if (first) setCurrent(first.id);
      },
      { rootMargin: "-80px 0px -60% 0px" },
    );
    els.forEach((el) => observer.observe(el));
    return () => observer.disconnect();
  }, [sections]);

  const jump = (id: string) => {
    const el = document.getElementById(id);
    if (!el) return;
    el.scrollIntoView({ behavior: "smooth", block: "start" });
    setCurrent(id);
    // Move focus with the view, for keyboard and screen-reader users.
    el.setAttribute("tabindex", "-1");
    el.focus({ preventScroll: true });
  };

  return (
    <nav
      aria-label="On this page"
      className="sticky top-0 z-20 -mx-2 flex flex-wrap items-center gap-x-1 gap-y-2 rounded-xl border border-slate-200 bg-white/95 px-3 py-2 shadow-sm backdrop-blur dark:border-slate-700 dark:bg-slate-800/95"
    >
      <span className="mr-1 text-xs font-semibold uppercase tracking-wide text-slate-400">On this page</span>
      {sections.map((s) => (
        <a
          key={s.id}
          href={`#${s.id}`}
          onClick={(e) => {
            e.preventDefault();
            jump(s.id);
          }}
          aria-current={current === s.id ? "location" : undefined}
          className={`rounded-full px-3 py-1 text-xs font-medium transition-colors ${
            current === s.id
              ? "bg-brand-600 text-white"
              : "text-slate-600 hover:bg-slate-100 hover:text-slate-900 dark:text-slate-300 dark:hover:bg-slate-700 dark:hover:text-white"
          }`}
        >
          {s.label}
        </a>
      ))}
      {children && <span className="ml-auto">{children}</span>}
    </nav>
  );
}
