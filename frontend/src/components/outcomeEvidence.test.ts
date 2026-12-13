import assert from "node:assert/strict";
import { test } from "node:test";
import { reviseCash, reviseMeasurement } from "./outcomeEvidence.ts";

const cash = {
  currency: "AUD", benefit: "200", actual_cost: "120", benefit_source: "Receipts",
  cost_source: "Ledger", benefit_verified: true, cost_verified: true,
};

test("cash corrections require fresh substantiation without changing the saved values", () => {
  const next = reviseCash(cash, { currency: "EUR" });
  assert.equal(next.currency, "EUR");
  assert.equal(next.benefit_verified, false);
  assert.equal(next.cost_verified, false);
  assert.equal(cash.currency, "AUD");
  assert.equal(cash.benefit_verified, true);
});

test("correcting a measurement invalidates the prior review and linked attestations", () => {
  const next = reviseMeasurement({
    start: "2025-03-01", end: "2025-03-31", value: "80", source_type: "operations",
    source: "Register", validation: "validated", validated_on: "2025-04-01",
    validation_reference: "Review", cash,
  }, { end: "2025-03-30" });
  assert.equal(next.validation, "pending");
  assert.equal(next.validated_on, null);
  assert.equal(next.validation_reference, null);
  assert.equal(next.cash?.cost_verified, false);
  assert.equal(next.cash?.benefit_verified, false);
});
