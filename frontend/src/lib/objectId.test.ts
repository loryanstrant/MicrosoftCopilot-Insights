import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import { isObjectIdOrBlank, OBJECT_ID_MESSAGE } from "./objectId.ts";

const ID = "abcdef01-2345-6789-abcd-ef0123456789";

test("an object ID or a blank box is accepted", () => {
  for (const ok of ["", "   ", ID, ID.toUpperCase(), `  ${ID}\n`]) {
    assert.equal(isObjectIdOrBlank(ok), true, JSON.stringify(ok));
  }
});

test("a name, or anything that only resembles an object ID, is refused", () => {
  for (const bad of ["Copilot reporting", ID.slice(0, -1), `${ID}0`, `{${ID}}`, `${ID} ${ID}`, ID.replace("a", "g")]) {
    assert.equal(isObjectIdOrBlank(bad), false, bad);
  }
});

test("the example in the message is itself acceptable, and the server says the same", () => {
  const example = OBJECT_ID_MESSAGE.match(/[0-9a-f-]{36}/)?.[0] ?? "";
  assert.equal(isObjectIdOrBlank(example) && example !== "", true);
  const server = readFileSync(new URL("../../../shared/object_ids.py", import.meta.url), "utf8");
  assert.ok(server.includes("Enter the group's object ID, not its name. It looks like "));
  assert.ok(server.includes(example));
});
