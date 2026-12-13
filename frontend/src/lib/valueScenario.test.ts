import assert from "node:assert/strict";
import test from "node:test";
import { emptyScenario, modelScenario } from "./valueScenario.ts";

const example = {
  currency: "AUD", days: "28", people: "720", licence: "26000",
  metered: "1360", hourly: "60", minutes: "45",
};

test("period costs, capacity, ROI and signed sensitivity match the approved example", () => {
  const model = modelScenario(example)!;
  assert.equal(model.cost, 27360);
  assert.equal(model.benefit, 32400);
  assert.equal(model.net, 5040);
  assert.equal(model.roi?.toFixed(1), "18.4");
  assert.equal(model.threshold, 38);
  assert.deepEqual(model.rows.map(r => [r.time, r.net]), [
    [15, -16560], [30, -5760], [38, 0], [45, 5040], [60, 15840],
  ]);
  assert.deepEqual(model.rows.filter(r => r.selected).map(r => r.time), [45]);
});

test("unknowns and invalid assumptions cannot become a result", () => {
  for (const key of Object.keys(emptyScenario)) {
    assert.equal(modelScenario({ ...example, [key]: "" }), null);
  }
  for (const patch of [
    { days: "0" }, { people: "0" }, { people: "1.2" }, { currency: "ZZZ" },
    { hourly: "0" }, { minutes: "40321" }, { licence: "-1" }, { metered: "NaN" },
  ]) assert.equal(modelScenario({ ...example, ...patch }), null);
});

test("explicit zero spend has no ROI and zero usable time yields a loss with costs", () => {
  const free = modelScenario({ ...example, licence: "0", metered: "0" })!;
  assert.equal(free.roi, null);
  assert.equal(free.threshold, 0);
  assert.equal(modelScenario({ ...example, minutes: "0" })?.roi, -100);
});

test("decimal break-even has one selected zero row, with no duplicate billing sources", () => {
  const input = { ...example, people: "1", hourly: "0.3", minutes: "60",
    licence: "0.1", metered: "0.2", azure: 100, credits: 400 };
  const result = modelScenario(input)!;
  assert.equal(result.net, 0);
  assert.equal(result.rows.filter(r => r.net === 0).length, 1);
  assert.equal(result.rows.find(r => r.selected)?.net, 0);
});
