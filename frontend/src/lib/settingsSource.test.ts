// What the Settings page must still do, read from its own source.
//
// There is no DOM in this suite (`node --test`, no bundler), so these are
// source-contract assertions in the style of overviewApps.test.ts: coarse, but
// they catch the exact regressions that were reported as bugs, each of which
// looked fine in a build and a type check.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";

const SOURCE = readFileSync(new URL("../pages/SettingsPage.tsx", import.meta.url), "utf8");

test("the Microsoft Graph card can be saved from the card itself", () => {
  // The whole page is one form with one save handler, so the fault was not a
  // missing handler — it was that the only submit buttons were two cards
  // further down, and Test connection uses the STORED credentials. Anyone who
  // typed a tenant ID and pressed Test tested the old one.
  const heading = SOURCE.indexOf("Microsoft Graph</h2>");
  assert.ok(heading > 0, "could not find the Microsoft Graph card");
  // Up to the Test connection button, which is the one this Save has to come
  // before — the markup between them is the card's own controls.
  const graphCard = SOURCE.slice(heading, SOURCE.indexOf('onClick={onTest}', heading));
  assert.ok(graphCard.length > 0, "could not find the Graph card's buttons");
  assert.match(graphCard, /type="submit"/, "the Graph card has no Save button");
  // Its own save handler would be a second way to write the config; there is
  // deliberately only one.
  assert.equal(SOURCE.match(/api<AppConfig>\("\/admin\/config", \{/g)?.length, 1);
});

test("saving says so in words, not only in colour", () => {
  assert.match(SOURCE, /graphNote/);
  assert.match(SOURCE, /"◐ Saving…" : "Save"/);
  assert.match(SOURCE, /● Saved\./);
  assert.match(SOURCE, /○ Not saved — /);
});

test("licences that do not include Copilot are folded away, not dimmed", () => {
  // Dimming with opacity is invisible to a colour-blind reader and left every
  // one of a tenant's licences on screen anyway.
  assert.doesNotMatch(SOURCE, /opacity-60 dark:border-slate-700/);
  assert.match(SOURCE, /<details/);
  assert.match(SOURCE, /Other licences in your tenant \(\{otherSkus\.length\}\)/);
  // Closed by default: a `<details>` with `open` would be the old long list.
  const summary = SOURCE.slice(SOURCE.indexOf("Other licences in your tenant") - 400, SOURCE.indexOf("Other licences in your tenant"));
  assert.doesNotMatch(summary, /<details[^>]*\sopen/);
  // Alphabetical, case-insensitively, so a name can be found by eye.
  assert.match(SOURCE, /localeCompare\(b\.name, undefined, \{ sensitivity: "base" \}\)/);
  // And the rows themselves still say which is which in words.
  assert.match(SOURCE, /"Includes Copilot" : "Does not include Copilot"/);
});

test("the working-hours dropdowns are the shared half-hour steps", () => {
  assert.match(SOURCE, /from "\.\.\/lib\/workingHours"/);
  assert.match(SOURCE, /\{START_HOURS\.map/);
  assert.match(SOURCE, /\{END_HOURS\.map/);
  // The old local formatter did integer arithmetic and rendered 8.5 as
  // "8.5am"; nothing may define a second one here.
  assert.doesNotMatch(SOURCE, /function fmtHour/);
  assert.doesNotMatch(SOURCE, /const HOURS =/);
});
