import assert from "node:assert/strict";
import { test } from "node:test";
import { backfillCount, backfillRange, backfillWindows } from "./backfillStats.ts";

test("missing historical backfill fields are not zeroes", () => {
  const legacy = { lookback_days: 7, prompts: 12 };
  assert.equal(backfillRange(legacy), "7 days (dates not recorded)");
  assert.equal(backfillWindows(legacy), "Not recorded");
  assert.equal(backfillCount(legacy.prompts), "12");
  assert.equal(backfillCount(undefined), "Not recorded");
  assert.equal(backfillRange(null), "Not recorded");
});

test("recorded zeroes and the requested calendar range are shown", () => {
  const run = {
    requested_from: "2026-07-01T01:00:00+00:00",
    requested_until: "2026-07-08T01:00:00+00:00",
    user_windows_queried: 0,
    user_windows_empty: 0,
    user_windows_skipped: 3,
  };
  assert.equal(backfillRange(run), "1 Jul 2026 – 8 Jul 2026");
  assert.equal(backfillWindows(run), "0 queried (0 empty) · 3 skipped");
  assert.equal(backfillCount(0), "0");
});
