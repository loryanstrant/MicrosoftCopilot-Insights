/** Sort by the name shown, without changing source arrays or filter IDs. */
export function namedOptions(people: ReadonlyArray<{ id: string; name: string }>) {
  const names = new Intl.Collator("en-GB", { sensitivity: "base", numeric: true });
  return people.map(({ id, name }) => ({ value: id, label: name }))
    .sort((a, b) => names.compare(a.label, b.label) || a.value.localeCompare(b.value));
}
