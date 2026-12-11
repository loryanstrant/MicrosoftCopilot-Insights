import { useEffect, useId, useRef, useState, type ReactNode } from "react";

/** Bubble width in pixels (Tailwind w-72). */
const BUBBLE = 288;

/** How long the bubble stays open after the pointer leaves, in milliseconds.
 *
 *  There is a gap of a few pixels between the "i" and the bubble below it, so
 *  a bubble that closed the instant the pointer left would be impossible to
 *  reach — and some bubbles now hold a link to the methodology. Long enough to
 *  cross the gap, short enough that a bubble never follows you up the page. */
const CLOSE_GRACE = 150;

/**
 * A small "i" beside a heading that explains what a box or chart shows.
 *
 * Opens on hover, on keyboard focus and on tap (touch has no hover), and the
 * text is tied to the button with aria-describedby so a screen reader reads it
 * with the button. Escape closes it.
 *
 * The bubble is display:none while closed. A merely invisible bubble still
 * takes up layout space, and one near the right edge widened the page enough
 * to give it a horizontal scroll bar. When it opens it lines up with whichever
 * side of the button keeps it on screen.
 *
 * Its contents can be used, not only read: the bubble takes pointer events, and
 * the open/close handlers sit on the wrapper rather than the button, so moving
 * into the bubble or tabbing to a link inside it keeps it open. Focus leaving
 * the whole thing closes it.
 */
export default function InfoTip({
  children,
  label = "What this shows",
}: {
  children: ReactNode;
  label?: string;
}) {
  const id = useId();
  const button = useRef<HTMLButtonElement>(null);
  const closing = useRef<number | null>(null);
  const [open, setOpen] = useState(false);
  const [alignRight, setAlignRight] = useState(false);

  const cancelClose = () => {
    if (closing.current !== null) {
      window.clearTimeout(closing.current);
      closing.current = null;
    }
  };

  const show = () => {
    cancelClose();
    const rect = button.current?.getBoundingClientRect();
    if (rect) setAlignRight(rect.left + BUBBLE > window.innerWidth - 16);
    setOpen(true);
  };

  const hide = () => {
    cancelClose();
    closing.current = window.setTimeout(() => setOpen(false), CLOSE_GRACE);
  };

  // A tip unmounted while closing (a drawer shut, a filter changed) would
  // otherwise set state on a component that is gone.
  useEffect(() => cancelClose, []);

  return (
    <span
      className="relative inline-flex align-middle"
      onMouseEnter={show}
      onMouseLeave={hide}
      onFocus={show}
      // Only when focus leaves the tip altogether: tabbing from the button to a
      // link inside the bubble moves focus to a descendant, which must not close
      // the thing being tabbed into.
      onBlur={(e) => {
        if (!e.currentTarget.contains(e.relatedTarget as Node | null)) setOpen(false);
      }}
      // On the wrapper, not the button: Escape has to work from a link inside
      // the bubble too, which is where a keyboard user ends up once a bubble
      // holds one. Focus returns to the "i" so Tab carries on from there.
      onKeyDown={(e) => {
        if (e.key !== "Escape") return;
        setOpen(false);
        button.current?.focus();
      }}
    >
      <button
        ref={button}
        type="button"
        aria-label={label}
        aria-describedby={id}
        aria-expanded={open}
        onClick={() => (open ? setOpen(false) : show())}
        className="ml-1.5 inline-flex h-4 w-4 items-center justify-center rounded-full border border-slate-300 text-[10px] font-semibold leading-none text-slate-400 hover:border-brand-500 hover:text-brand-600 focus:outline-none focus-visible:ring-2 focus-visible:ring-brand-500 dark:border-slate-600 dark:text-slate-500 dark:hover:text-brand-400"
      >
        i
      </button>
      <span
        id={id}
        role="tooltip"
        className={`absolute top-6 z-30 w-72 rounded-lg border border-slate-200 bg-white p-3 text-left text-xs font-normal normal-case leading-relaxed tracking-normal text-slate-600 shadow-lg dark:border-slate-700 dark:bg-slate-800 dark:text-slate-300 ${
          alignRight ? "right-0" : "left-0"
        } ${open ? "block" : "hidden"}`}
      >
        {children}
      </span>
    </span>
  );
}
