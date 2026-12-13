export const emptyScenario = {
  currency: "", days: "", people: "", licence: "", metered: "", hourly: "", minutes: "",
};
export type Scenario = typeof emptyScenario;

// The frontend targets ES2020, before supportedValuesOf entered the TS library.
export const currencies = (Intl as typeof Intl & {
  supportedValuesOf(key: "currency"): string[];
}).supportedValuesOf("currency");

export function modelScenario(input: Scenario) {
  if (!currencies.includes(input.currency)) return null;
  const { days, people, licence, metered, hourly, minutes } = input;
  const positiveCount = (s: string) => /^\d+$/.test(s) && Number.isSafeInteger(+s) && +s > 0;
  if (!positiveCount(days) || !positiveCount(people)) return null;
  if (![licence, metered, hourly, minutes].every(s =>
    /^(?:\d+\.?\d*|\.\d+)$/.test(s) && +s < Number.MAX_SAFE_INTEGER
  ) || +hourly <= 0 || +minutes > +days * 1440) return null;

  const cost = +licence + +metered;
  const rate = +people * +hourly / 60;
  const benefit = rate * +minutes;
  const threshold = cost / rate;
  const netAt = (time: number) => {
    const delta = rate * time - cost;
    return Math.abs(delta) <= Number.EPSILON * cost * 2 ? 0 : delta;
  };
  const net = netAt(+minutes);
  const roi = cost ? net / cost * 100 : null;
  // Compare proportional alternatives, not fixed guesses about minutes saved.
  const times = new Set([+minutes]);
  if (net !== 0) times.add(threshold);
  const base = +minutes || threshold;
  for (const factor of [1/3, 2/3, 4/3]) {
    const time = base * factor;
    if (time <= +days * 1440 && netAt(time) !== 0) times.add(time);
  }
  const rows = [...times].sort((a, b) => a - b).map(time => ({
    time, net: netAt(time), selected: time === +minutes,
  }));
  if (![cost, benefit, threshold, roi ?? 0, ...rows.map(r => r.net)].every(Number.isFinite)) return null;
  return { cost, benefit, net, threshold, roi, rows };
}
