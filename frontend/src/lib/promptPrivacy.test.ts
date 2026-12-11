import assert from "node:assert/strict";
import { test } from "node:test";
import { promptEvidenceQuotes, promptMessages } from "./promptPrivacy.ts";

test("legacy responses and unknown records never become displayed prompts", () => {
  const rows = [{kind:"response",text:"OLD RESPONSE"}, {kind:"prompt",text:"Keep my prompt"}, {kind:"other",text:"UNKNOWN"}];
  assert.deepEqual(promptMessages(rows), [{kind:"prompt",text:"Keep my prompt"}]);
  assert.equal(rows.length, 3);
});

test("response quotes are excluded without hiding user prompt evidence", () => {
  assert.deepEqual(promptEvidenceQuotes({frustration:{quote:"Complaint"}, correction:{
    earlier_prompt:{quote:"Earlier request"}, intervening_response:{quote:"DO NOT SHOW"},
    target:{quote:"Correct this"}, extra:{quote:"DO NOT SHOW"}}}),
    ["Complaint", "Earlier request", "Correct this"]);
  assert.deepEqual(promptEvidenceQuotes(null), []);
});
