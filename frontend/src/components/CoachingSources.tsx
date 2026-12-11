import { Link } from "react-router-dom";
import { useReferences } from "../lib/useReferences";

/**
 * Where the coaching advice comes from, folded away under a list of tips.
 *
 * Microsoft's own prompting guidance is first, because advice lands better when
 * it points at material the organisation already trusts
 * (``docs/brief-quality.md`` → *References in the product*). The order is the
 * server's, not this component's: the file lists Microsoft first and the order
 * is preserved all the way here.
 *
 * Folded, because somebody reading a tip wants the tip. It is the person who
 * doubts the advice who opens it, and they are exactly who it is for.
 *
 * Nothing personal is in it, so it is shown wherever coaching is — including a
 * manager reading somebody else's coaching. Only the "was this useful?" control
 * beside it is restricted to the person who was coached.
 */
export default function CoachingSources() {
  const refs = useReferences();
  if (!refs || refs.coaching.length === 0) return null;
  return (
    <details className="mt-4 border-t border-slate-100 pt-3 text-sm dark:border-slate-700">
      <summary className="cursor-pointer text-brand-600 dark:text-brand-400">
        Where this advice comes from
      </summary>
      <p className="mt-2 text-slate-600 dark:text-slate-300">
        The coaching follows published guidance on briefing an AI assistant — Microsoft&rsquo;s
        own first.
      </p>
      <ul className="mt-2 space-y-1.5">
        {refs.coaching.map((r) => (
          <li key={r.id}>
            <a
              href={r.url}
              target="_blank"
              rel="noopener noreferrer"
              className="text-brand-600 hover:underline dark:text-brand-500"
            >
              {r.title}
            </a>{" "}
            <span className="text-xs text-slate-500 dark:text-slate-400">— {r.publisher}</span>
          </li>
        ))}
      </ul>
      <p className="mt-2 text-xs text-slate-500 dark:text-slate-400">
        All {refs.count} sources behind the scoring are on{" "}
        <Link to="/about#methodology" className="text-brand-600 hover:underline dark:text-brand-500">
          About → Methodology
        </Link>
        .
      </p>
    </details>
  );
}
