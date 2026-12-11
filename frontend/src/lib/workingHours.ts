// The working day, in the half-hour steps Settings offers.
//
// Hours are stored as hours past midnight, where 8.5 is 08:30 and 24 is
// midnight at the end of the day. They were whole numbers until the API
// learned halves, and the old formatter did integer arithmetic on them: handed
// 8.5 it rendered "8.5am", which is not a time anybody writes.

/** Every half hour of the day, 0 through 24 inclusive — 49 of them. */
export const HALF_HOURS: number[] = Array.from({ length: 49 }, (_, i) => i / 2);

/** A start can be any half hour except the last: a day has to have length. */
export const START_HOURS: number[] = HALF_HOURS.slice(0, HALF_HOURS.length - 1);

/** An end can be any half hour except the first, up to and including 24:00. */
export const END_HOURS: number[] = HALF_HOURS.slice(1);

/** An hour past midnight as a person reads a clock: 8.5 -> "8:30am".
 *
 *  Minutes are always shown, so the options in a dropdown line up with each
 *  other rather than mixing "8am" with "8:30am". Both ends of the day read
 *  "12:00am", which is correct for each: 0 is the midnight the day starts on
 *  and 24 is the one it ends on, and the two never appear in the same list. */
export function fmtHour(h: number): string {
  const total = Math.round(h * 60);
  const hours = Math.floor(total / 60);
  const mins = total % 60;
  const suffix = hours < 12 || hours === 24 ? "am" : "pm";
  const display = hours % 12 === 0 ? 12 : hours % 12;
  return `${display}:${String(mins).padStart(2, "0")}${suffix}`;
}
