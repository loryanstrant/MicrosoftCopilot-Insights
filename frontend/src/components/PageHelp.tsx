import { useEffect, useRef, type ReactNode } from "react";
import { createPortal } from "react-dom";

/**
 * A "How to read this page" panel: what each part of the page shows and what
 * to do with it. Opens as a side panel so the page stays in view beside it.
 */
export default function PageHelp({
  title,
  open,
  onClose,
  children,
}: {
  title: string;
  open: boolean;
  onClose: () => void;
  children: ReactNode;
}) {
  const panel = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!open) return;
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && onClose();
    window.addEventListener("keydown", onKey);
    panel.current?.focus();
    return () => window.removeEventListener("keydown", onKey);
  }, [open, onClose]);
  if (!open) return null;
  // Rendered on <body>: inside the page, its spacing rules pushed the panel down.
  return createPortal(
    <div className="fixed inset-0 z-40 flex justify-end" role="dialog" aria-modal="true" aria-label={title}>
      <button type="button" aria-label="Close" className="absolute inset-0 bg-slate-900/30" onClick={onClose} />
      <div
        ref={panel}
        tabIndex={-1}
        className="relative flex h-full w-full max-w-md flex-col overflow-y-auto bg-white p-6 shadow-xl outline-none dark:bg-slate-800"
      >
        <div className="mb-4 flex items-start justify-between gap-4">
          <h2 className="text-lg font-semibold text-slate-900 dark:text-slate-100">{title}</h2>
          <button type="button" onClick={onClose} className="btn-secondary px-2 py-1 text-xs">
            Close
          </button>
        </div>
        <div className="space-y-5 text-sm leading-relaxed text-slate-600 dark:text-slate-300">{children}</div>
      </div>
    </div>,
    document.body,
  );
}

/** One part of the page, in the help panel. */
export function HelpItem({ title, children, href, onGo }: { title: string; children: ReactNode; href?: string; onGo?: () => void }) {
  return (
    <div>
      <h3 className="font-semibold text-slate-800 dark:text-slate-100">
        {href && onGo ? (
          <a
            href={href}
            onClick={(e) => {
              e.preventDefault();
              onGo();
            }}
            className="hover:text-brand-600 hover:underline dark:hover:text-brand-400"
          >
            {title}
          </a>
        ) : (
          title
        )}
      </h3>
      <div className="mt-1">{children}</div>
    </div>
  );
}
