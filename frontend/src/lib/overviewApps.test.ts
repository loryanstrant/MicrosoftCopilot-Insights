import assert from "node:assert/strict";
import { test } from "node:test";
import { readFileSync } from "node:fs";
import { overviewApps } from "./overviewApps.ts";
import { APP_STYLE_INDEX, OTHER_COLOR, styleColor } from "./chartStyles.ts";

const rows = [
  ["Copilot Chat", 720], ["Cowork", 400], ["Outlook", 300], ["Teams", 250],
  ["Word", 180], ["Excel", 150], ["PowerPoint", 100], ["Copilot Chat (web)", 80],
  ["Copilot tasks", 60], ["OneNote", 40], ["Loop", 36],
].map(([app_name, conversations]) => ({ app_name: String(app_name), conversations: Number(conversations) }));
const names = rows.map((a) => a.app_name);

test("Overview uses the tested adapter rather than truncating app rows", () => {
  const source = readFileSync(new URL("../pages/OverviewPage.tsx", import.meta.url), "utf8");
  assert.match(source, /overviewApps\(usage\?\.apps \?\? \[\], usage\?\.app_names \?\? \[\]\)/);
  assert.match(source, /appNote && <p/);
  assert.match(source, /color: entry\.payload\?\.fill \?\? entry\.color/);
  assert.doesNotMatch(source, /usage\?\.apps[^;]*\.slice\(/);
});

test("Overview represents all eleven apps rather than silently dropping Loop", () => {
  const { apps, note } = overviewApps(rows, names);
  assert.equal(apps.length, 8);
  assert.equal(apps.reduce((n, a) => n + a.value, 0), 2316);
  assert.deepEqual(apps.at(-1)?.members, ["Copilot Chat (web)", "Copilot tasks", "OneNote", "Loop"]);
  assert.equal(apps.at(-1)?.value, 216);
  assert.equal(apps.at(-1)?.fill, OTHER_COLOR);
  assert.equal(note, "7 named apps shown; 4 apps grouped as Other (216 conversations). Includes: Copilot Chat (web), Copilot tasks, OneNote, Loop.");
  assert.ok(apps.every((a) => !a.fill.startsWith("url(")));
  assert.equal(apps[0].fill, styleColor(APP_STYLE_INDEX["Copilot Chat"]));
});

test("eight apps are all shown; the ninth folds without changing the approved cap", () => {
  const eight = overviewApps(rows.slice(0, 8), names);
  assert.equal(eight.apps.length, 8);
  assert.equal(eight.note, null);
  const nine = overviewApps(rows.slice(0, 9), names);
  assert.equal(nine.apps.length, 8);
  assert.equal(nine.apps.at(-1)?.value, 140);
  assert.ok(nine.note?.includes("2 apps grouped as Other"));
});

test("filtered one-app and empty selections do not claim grouping", () => {
  const single = overviewApps([rows.at(-1)!], names);
  assert.deepEqual(single.apps, [{ name: "Loop", value: 36, fill: styleColor(APP_STYLE_INDEX.Loop) }]);
  assert.equal(single.note, null);
  assert.deepEqual(overviewApps([], names), { apps: [], note: null });
  assert.deepEqual(overviewApps([{ app_name: "Word", conversations: 0 }], names), { apps: [], note: null });
});

test("ranking is deterministic and an existing Other is represented only once", () => {
  const before = JSON.stringify(rows);
  assert.deepEqual(overviewApps([...rows].reverse(), names), overviewApps(rows, names));
  assert.equal(JSON.stringify(rows), before);
  const grouped = overviewApps([...rows, { app_name: "Other", conversations: 5 }], names);
  assert.equal(grouped.apps.reduce((n, a) => n + a.value, 0), 2321);
  assert.equal(grouped.apps.filter((a) => a.name === "Other").length, 1);
  assert.ok(grouped.note?.includes("5 apps grouped as Other (221 conversations)"));
});
