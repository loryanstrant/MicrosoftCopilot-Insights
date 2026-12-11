import { Fragment } from "react";

/** The sentence, as plain text, for the inline form's hover title. */
const SENTENCE = "Hidden. Reading what people typed needs the prompt reader role.";

/** The counts as separate terms, leaving out any we weren't given rather than
 *  claiming a confident "0 words".
 *
 *  There was a response count here too. Copilot's answers are not kept, so
 *  there is nothing to count — and a "0 responses" beside a locked prompt would
 *  have read as a conversation Copilot never replied to
 *  (`lib/promptsOnly.ts`). */
function countParts(
  prompts: number | null | undefined,
  words: number | null | undefined,
): string[] {
  const parts: string[] = [];
  if (prompts != null) parts.push(`${prompts.toLocaleString()} prompt${prompts === 1 ? "" : "s"}`);
  if (words != null) parts.push(`${words.toLocaleString()} word${words === 1 ? "" : "s"}`);
  return parts;
}

/**
 * The locked treatment shown where prompt wording would have been.
 *
 * Wording withheld from an organisation viewer without the prompt reader role
 * comes back as null, with `text_hidden` and the counts beside it (issue #19,
 * `docs/specs/access-model.md`). A null on its own renders as nothing at all,
 * which reads as broken data; this says what is missing, why, and how much of
 * it there is — a locked door with a sign on it rather than a wall.
 *
 * `panel` is the full treatment for the conversation drawer, where the prompts
 * would have been. `inline` is for a table cell or a list row,
 * where a panel would wreck the layout: the lock and the word, with the
 * sentence and the counts on hover.
 *
 * Shape and words carry it, never colour: the lock is a shape, "Hidden" is the
 * word, and both still say the same thing with the colour taken out.
 */
export default function RestrictedText({
  variant = "panel",
  prompts = null,
  words = null,
  className = "",
}: {
  /** "panel" where the messages would have been; "inline" in a cell or a row. */
  variant?: "panel" | "inline";
  prompts?: number | null;
  words?: number | null;
  className?: string;
}) {
  const parts = countParts(prompts, words);

  if (variant === "inline") {
    return (
      <span
        className={`inline-flex items-center gap-1.5 whitespace-nowrap text-slate-500 dark:text-slate-400 ${className}`}
        title={parts.length > 0 ? `${SENTENCE} ${parts.join(" · ")}` : SENTENCE}
      >
        <span aria-hidden>🔒</span>
        Hidden
      </span>
    );
  }

  return (
    <div
      className={`rounded-xl border border-dashed border-slate-300 p-5 text-center dark:border-slate-600 ${className}`}
    >
      <div className="text-2xl leading-none" aria-hidden>
        🔒
      </div>
      <p className="mx-auto mt-3 max-w-md text-sm text-slate-600 dark:text-slate-300">
        Hidden. Reading what people typed needs the{" "}
        <span className="font-semibold">prompt reader</span> role.
      </p>
      {parts.length > 0 && (
        // The separators sit between the terms rather than inside them, so a
        // narrow panel wraps "412 words" onto its own line whole.
        <p className="mt-1.5 text-sm text-slate-400 dark:text-slate-500">
          {parts.map((part, i) => (
            <Fragment key={part}>
              {i > 0 && " · "}
              <span className="whitespace-nowrap">{part}</span>
            </Fragment>
          ))}
        </p>
      )}
    </div>
  );
}
