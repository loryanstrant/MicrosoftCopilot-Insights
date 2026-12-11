import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import { eventOnlyActivity, promptTextUnavailable } from "./contentAvailability.ts";

test("only explicit source metadata establishes unavailable prompt wording", () => {
  assert.equal(promptTextUnavailable({}), false);
  assert.equal(promptTextUnavailable({ content_available: true }), false);
  assert.equal(promptTextUnavailable({ content_available_prompts: 2 }), false);
  assert.equal(promptTextUnavailable({ content_available: false }), true);
  assert.equal(promptTextUnavailable({ content_available_prompts: 0 }), true);
  assert.equal(promptTextUnavailable({ content_status: "Prompt text not available" }), true);
});

test("event-only activity is not a measured zero or a replacement for observed prompts", () => {
  assert.equal(eventOnlyActivity({ prompts: 0 }), false);
  assert.equal(eventOnlyActivity({ prompts: 0, activity_recorded: false }), false);
  assert.equal(eventOnlyActivity({ prompts: 0, activity_recorded: true }), true);
  assert.equal(eventOnlyActivity({ prompts: 3, activity_recorded: true }), false);
});

test("conversation views distinguish unavailable content before permission-hidden content", () => {
  const columns = readFileSync(new URL("./taskColumns.tsx", import.meta.url), "utf8");
  const drawer = readFileSync(new URL("../components/TaskDrawer.tsx", import.meta.url), "utf8");
  assert.match(columns, /promptTextUnavailable\(r\) \?/);
  assert.match(drawer, /textUnavailable \? "Prompt text not available" : hidden/);
  assert.match(drawer, /!textUnavailable && <AnalysisPanel/);
  assert.doesNotMatch(drawer, /<Chip label="(?:Working steps|Responses)"/);
  assert.match(drawer, /promptMessages\(detail.messages\)/);
  assert.match(drawer, /promptTextUnavailable\(m\)/);
  assert.match(drawer, /\[m.source_status, m.app_name, m.app_status, m.time_basis\]/);
  assert.match(drawer, /<MessageText text=\{m.text \?\? ""\}/);
  assert.match(drawer, /\{hidden \? \(/);
  assert.doesNotMatch(drawer, /hidden && !textUnavailable \? \(/);
});
