// The access groups are set by Microsoft Entra object ID, never by name: names
// aren't unique, and the check that lets people in takes IDs only. The server
// refuses anything else as well (shared/object_ids.py); this says so sooner.
const OBJECT_ID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

/** The same sentence the server answers with. */
export const OBJECT_ID_MESSAGE =
  "Enter the group's object ID, not its name. It looks like " +
  "1a2b3c4d-1111-2222-3333-444455556666.";

/** Blank is allowed: it is how a group is cleared. */
export function isObjectIdOrBlank(value: string): boolean {
  const text = value.trim();
  return text === "" || OBJECT_ID.test(text);
}
