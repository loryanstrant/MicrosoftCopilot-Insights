import { copilotAppName } from "./copilotApps.ts";
import { OTHER_STYLE_INDEX, appStyleIndices, styleColor, topCategories } from "./chartStyles.ts";

/** Overview is one measure with named axis bars, each labelled on the axis.
 * Group names, never conversations: the chart and headline share a total. */
export function overviewApps(rows: { app_name: string; conversations: number }[], allNames: string[]) {
  const categories = topCategories(rows.map((a) => ({ name: a.app_name, value: a.conversations })), 8);
  const styles = appStyleIndices(allNames, categories.filter((a) => a.name !== "Other").map((a) => a.name));
  const apps = categories.map((a) => ({
    ...a,
    ...(a.members ? { members: a.members.map(copilotAppName) } : {}),
    fill: styleColor(a.name === "Other" ? OTHER_STYLE_INDEX : (styles.get(a.name) ?? 0)),
  }));
  const other = apps.find((a) => a.name === "Other");
  const named = apps.filter((a) => a.name !== "Other").length;
  const grouped = other?.members?.length ?? 0;
  const note = other && grouped > 0
    ? `${named} named ${named === 1 ? "app" : "apps"} shown; ${grouped} ${grouped === 1 ? "app" : "apps"} grouped as Other (${other.value.toLocaleString()} conversations). Includes: ${other.members!.join(", ")}.`
    : null;
  return { apps, note };
}
