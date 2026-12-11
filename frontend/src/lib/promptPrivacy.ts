/** Ignore legacy response records even before the database cleanup runs. */
export function promptMessages<T extends { kind: string }>(messages: readonly T[]): T[] {
  return messages.filter((message) => message.kind === "prompt");
}

/** Only named user-prompt quotes are displayable; never walk arbitrary evidence. */
export function promptEvidenceQuotes(evidence: unknown): string[] {
  const object = (value: unknown): Record<string, unknown> =>
    value && typeof value === "object" && !Array.isArray(value) ? value as Record<string, unknown> : {};
  const root = object(evidence);
  const correction = object(root.correction);
  const quotes = [object(root.frustration).quote, object(correction.earlier_prompt).quote,
    object(correction.target).quote];
  return [...new Set(quotes.filter((value): value is string => typeof value === "string" && value.length > 0))];
}
