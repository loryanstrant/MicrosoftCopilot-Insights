import { useEffect, useState } from "react";
import { api } from "../api/client";
import type { References } from "../api/types";

// One request per page load, shared by About and by every coaching list on the
// page. The list cannot change while the app is running — it ships inside the
// image — so a second request could only ever get the same answer back.
let cached: Promise<References> | null = null;

/** The research behind the scoring and the coaching, or an empty list.
 *
 * Nothing on a page waits for this and nothing fails without it: a reference
 * list that could not be read leaves the sources block out, rather than taking
 * down the page somebody opened because they wanted to know how a figure was
 * worked out. */
export function useReferences(): References | null {
  const [refs, setRefs] = useState<References | null>(null);
  useEffect(() => {
    let active = true;
    cached ??= api<References>("/metrics/references").catch(() => {
      cached = null;
      return { checked: null, count: 0, groups: [], coaching: [] };
    });
    cached.then((r) => active && setRefs(r));
    return () => {
      active = false;
    };
  }, []);
  return refs;
}
