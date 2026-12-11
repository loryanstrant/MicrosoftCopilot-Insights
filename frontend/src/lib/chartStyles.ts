// One Okabe–Ito palette across the product, painted as solid colour. Lightness
// is the independent channel: there are more series identities than hues, so a
// repeated hue comes back a shade darker rather than carrying a texture.
export const CHART_COLORS = [
  "#0072B2", // blue
  "#E69F00", // orange
  "#009E73", // bluish green
  "#56B4E9", // sky blue
  "#D55E00", // vermilion
  "#CC79A7", // reddish purple
  "#F0E442", // yellow
  "#000000", // black
];

/** How many distinct series identities exist, the reserved Other included:
 *  twelve apps over eight hues, plus Other's grey. */
export const STYLE_SLOTS = 13;

/** How far the second cycle of hues is pushed towards black. */
const SHADE_MIX = 0.45;

// The twelve known apps have fixed identities, never their place in a ranking.
// Different fills even where hues repeat, so any filtered subset still works.
export const APP_STYLE_INDEX: Readonly<Record<string, number>> = Object.freeze({
  "Copilot Chat": 0,
  Cowork: 1,
  Outlook: 2,
  Teams: 3,
  Word: 4,
  Excel: 5,
  PowerPoint: 6,
  "Copilot Chat (web)": 7,
  "Copilot tasks": 8,
  OneNote: 9,
  Loop: 10,
  Forms: 11,
});

export const OTHER_STYLE_INDEX = 12;
export const OTHER_COLOR = "#6b7280";

/** Mix a hex colour towards black. 0 keeps it as it is, 1 is black. */
function shade(hex: string, amount: number): string {
  const rgb = parseInt(hex.slice(1), 16);
  return `#${[16, 8, 0]
    .map((shift) => Math.round(((rgb >> shift) & 255) * (1 - amount)).toString(16).padStart(2, "0"))
    .join("")}`;
}

/** The solid colour for a style slot. There are more slots than hues, so the
 *  second time round the palette the same hue comes back darker: two apps that
 *  share a hue still differ in lightness, which no kind of colour blindness
 *  takes away. Other keeps its own neutral grey. */
export function styleColor(i: number): string {
  if (i === OTHER_STYLE_INDEX) return OTHER_COLOR;
  const hue = CHART_COLORS[i % CHART_COLORS.length];
  return Math.floor(i / CHART_COLORS.length) % 2 === 0 ? hue : shade(hue, SHADE_MIX);
}

/** Solid paint for a series, whether there is one of them or ten. `count` is
 *  still taken — seventeen charts pass it — but the fill no longer depends on
 *  it: series are told apart by their own colour, the named legend beside them
 *  and the figures on the tooltip, never by a texture. */
export function seriesFill(i: number, count: number): string {
  return styleColor(i);
}

/** Unknown apps get free style slots, from the full unfiltered name list. Known
 *  apps never move. More unknown names than slots may reuse a hue, never a
 *  slot within the displayed set: callers fold to at most eight entries. */
export function appStyleIndices(allNames: string[], displayed: string[]): Map<string, number> {
  const assigned = new Map<string, number>();
  const used = new Set<number>();
  for (const name of displayed) {
    const known = Object.prototype.hasOwnProperty.call(APP_STYLE_INDEX, name) ? APP_STYLE_INDEX[name] : undefined;
    if (known !== undefined) {
      assigned.set(name, known);
      used.add(known);
    }
  }
  const unknown = allNames.filter((name) => !Object.prototype.hasOwnProperty.call(APP_STYLE_INDEX, name)).sort();
  // Order all unknown names first, then allocate the ones actually displayed.
  // This has deterministic ordering, but an unknown app's colour can change if
  // its neighbours change; only registry names promise a fixed identity.
  for (const name of [...unknown, ...displayed].filter((n) => displayed.includes(n))) {
    if (assigned.has(name)) continue;
    const free = Array.from({ length: STYLE_SLOTS }, (_, i) => i)
      .find((i) => i !== OTHER_STYLE_INDEX && !used.has(i)) ?? -1;
    assigned.set(name, free);
    used.add(free);
  }
  return assigned;
}

export interface CategorySlice {
  name: string;
  value: number;
  /** Names inside the aggregate; absent on an individual category. */
  members?: string[];
}

/** Preserve the total and keep Other reserved, including a source category
 *  already named Other. Ranking never decides how a registered app looks. */
export function topCategories(slices: CategorySlice[], keep = 8): CategorySlice[] {
  const limit = Math.max(2, Math.min(8, keep));
  const sorted = slices.filter((s) => s.value > 0 && s.name !== "Other")
    .sort((a, b) => b.value - a.value || a.name.localeCompare(b.name));
  const existingOther = slices.filter((s) => s.name === "Other" && s.value > 0);
  const folded = sorted.length + (existingOther.length ? 1 : 0) > limit;
  const named = folded ? sorted.slice(0, limit - 1) : sorted;
  const rest = [...(folded ? sorted.slice(limit - 1) : []), ...existingOther];
  return rest.length ? [...named, {
    name: "Other",
    value: rest.reduce((n, s) => n + s.value, 0),
    members: rest.flatMap((s) => s.members ?? [s.name]),
  }] : named;
}

export const APP_PLOT_HEIGHT = 326;

/** The thinnest band worth drawing, in pixels. This was twelve while bands
 *  carried a texture, because a texture needs that much height before anyone
 *  can tell which one it is. A solid colour needs only enough band to see the
 *  colour at all, so the floor is four and far fewer apps get folded away. */
export const MIN_READABLE_BAND = 4;

/** Named apps that survive every fold, so the chart can never become a single
 *  grey band. The busiest few are what the chart is read for; an app that is
 *  genuinely hard to see is still better named than silently merged away. */
export const MIN_NAMED_APPS = 4;

/** Fold tiny bands rather than falsify their height.
 *
 *  Two rules, both learned the hard way:
 *
 *  1. **Thinness is judged over the whole series, not month by month.** A
 *     series is folded only when its *tallest* month is still under
 *     :data:`MIN_READABLE_BAND` — that is, when there is nowhere on the chart
 *     its band can be seen at all. Judging each month separately folded a
 *     well-used app out of the chart because of one quiet month, and once the API started returning
 *     every calendar month (sparse ones included) a single sparse month could
 *     fold **every** app at once, leaving one grey "Other" where the apps
 *     visual used to be.
 *  2. **At least :data:`MIN_NAMED_APPS` named apps always survive** (or all of
 *     them, when there are fewer). Nothing — not the thin fold, not the
 *     Other-is-too-thin fold below — may take the chart past that floor.
 *
 *  The explicit y-axis domain and plot height are shared with the chart, so the
 *  threshold is measured against the tallest month, including a partial month
 *  at either end. Totals are exact either way: a folded app's months are summed
 *  into Other, never dropped, and every app stays in the table below the chart. */
export function readableAppCategories(slices: CategorySlice[], months: Record<string, string | number>[]) {
  const domain = Math.max(1, ...months.map((month) => slices.reduce((sum, s) => sum + Number(month[s.name] ?? 0), 0)));
  const monthly = (names: string[], month: Record<string, string | number>) =>
    names.reduce((n, name) => n + Number(month[name] ?? 0), 0);
  /** Can this series be read anywhere on the chart? A series with nothing to
   *  draw — no months at all, or zero in every one — has no band to be too
   *  thin, so it is left where it is rather than folded on a technicality. */
  const readable = (names: string[]) => {
    const tallest = Math.max(0, ...months.map((month) => monthly(names, month)));
    return tallest === 0 || tallest * APP_PLOT_HEIGHT / domain >= MIN_READABLE_BAND;
  };

  let categories = topCategories(slices);
  const named = categories.filter((s) => s.name !== "Other");
  const byValue = (a: CategorySlice, b: CategorySlice) => b.value - a.value || a.name.localeCompare(b.name);
  const floor = Math.min(MIN_NAMED_APPS, named.length);
  const kept = new Set([...named].sort(byValue).slice(0, floor).map((s) => s.name));

  const thin = named.filter((s) => !kept.has(s.name) && !readable([s.name]));
  if (thin.length) {
    const rest = named.filter((s) => !thin.includes(s));
    const existing = categories.find((s) => s.name === "Other");
    categories = [...rest, {
      name: "Other", value: thin.reduce((sum,s)=>sum+s.value,existing?.value ?? 0),
      members: [...thin.map((s)=>s.name), ...(existing?.members ?? [])],
    }];
  }
  // Other must be recognisable too. Fold another category if the aggregate
  // would otherwise be unreadable everywhere; totals remain exact, and the
  // floor above stops this eating the named apps the chart exists to show.
  while (categories.filter((s) => s.name !== "Other").length > floor) {
    const other = categories.find((s)=>s.name === "Other");
    if (!other || readable(other.members ?? [other.name])) break;
    // Only ever an app the floor does not protect, and ordered by the SAME
    // comparator the floor was chosen with. A plain ascending sort with no
    // tie-break picks the alphabetically-earlier app on a tie — which is the
    // one `kept` protected — so it folded away a protected app and left the
    // expendable one with the identical value standing.
    const expendable = categories
      .filter((s) => s.name !== "Other" && !kept.has(s.name))
      .sort(byValue);
    const smallest = expendable[expendable.length - 1];
    if (!smallest) break;
    other.value += smallest.value;
    other.members = [...(other.members ?? []),smallest.name];
    categories = categories.filter((s)=>s !== smallest);
  }
  return {categories, domain, thin:thin.length > 0};
}
