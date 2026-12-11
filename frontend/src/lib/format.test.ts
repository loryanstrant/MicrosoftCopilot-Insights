// Dates read the same on every machine.
//
// Run with `npm test` from `frontend/`, which sets LC_ALL to American English
// first. That is the whole point: before this, every date was handed to the
// browser with no locale, so the same page read "5/2/2026" meaning 5 February
// to one person and 2 May to another, and nothing on it said which. These
// assertions fail the moment a date helper goes back to following the host.
//
// Node runs this TypeScript directly (type stripping, Node 22). There is no
// bundler and no DOM here on purpose — `format.ts` imports nothing, which is
// what makes it testable this cheaply.
import assert from "node:assert/strict";
import { test } from "node:test";

import {
  DISPLAY_LOCALE,
  countShare,
  pct,
  sharePct,
  eventTimeFormatters,
  fmtBuildStamp,
  fmtDateLong,
  fmtDate,
  fmtDayShort,
  fmtMonth,
} from "./format.ts";

// The date everything below is about: 2 May 2026, which an American machine
// would write 5/2/2026 and an Australian one 2/5/2026. Picked because the two
// orders give two different real days, so a wrong answer cannot look right.
test("an already-scaled small percentage is never read as a fraction", () => {
  assert.equal(sharePct(0.8), "0.8%");
  assert.equal(sharePct(1), "1%");
  assert.equal(pct(0.008), "1%"); // Fraction helper retains its existing rounding.
  assert.equal(sharePct(0.4), "0.4%"); // The scale is proven at the call site, never guessed.
  for (const value of [null, undefined, NaN]) assert.equal(sharePct(value), "—");
});

test("count-backed percentages preserve none, some and all", () => {
  assert.equal(countShare(0, 2040), "0%");
  assert.equal(countShare(1, 2040), "Under 1%");
  assert.equal(countShare(2039, 2040), "Over 99%");
  assert.equal(countShare(2040, 2040), "100%");
  assert.equal(countShare(1, 100), "1%");
  assert.equal(countShare(99, 100), "99%");
  assert.equal(countShare(50, 100), "50%");
  for (const [part, whole] of [[null, 10], [1, 0], [NaN, 10], [1, Infinity]]) assert.equal(countShare(part, whole), "—");
});

const { fmtTime, fmtDayTime, fmtDateTime, fmtStamp } = eventTimeFormatters("UTC");

const DAY = "2026-05-02";
const INSTANT = "2026-05-02T14:32:07Z";

test("the machine's own locale is not English (United Kingdom)", () => {
  // If this ever stops being true the tests below stop proving anything: they
  // would pass whether or not the helpers pin a locale. `npm test` sets it.
  assert.notEqual(new Intl.DateTimeFormat().resolvedOptions().locale, DISPLAY_LOCALE);
});

test("a day is spelled, day first", () => {
  assert.equal(fmtDate(DAY), "2 May 2026");
  assert.equal(fmtDate(INSTANT), "2 May 2026");
});

test("a day without its year still reads day first", () => {
  assert.equal(fmtDayShort(DAY), "2 May");
});

test("a month is the month and the year", () => {
  assert.equal(fmtMonth(DAY), "May 2026");
});

test("a bare month stays that month everywhere", () => {
  // The cost endpoints send "2026-05". Read as an instant it is UTC midnight
  // on the 1st, which is 30 April in Los Angeles — so the April figures would
  // have been labelled April on one machine and May on another.
  assert.equal(fmtMonth("2026-05"), "May 2026");
  assert.equal(fmtMonth("2026-01"), "Jan 2026");
});

test("time is on a 24-hour clock", () => {
  // 14:32, never "02:32 PM" — an afternoon figure that reads as a morning one
  // on half the machines is the same bug in a different unit.
  assert.equal(fmtTime(INSTANT), "14:32 UTC");
});

test("a date and time is the spelled day then the 24-hour time", () => {
  assert.equal(fmtDateTime(INSTANT), "2 May 2026, 14:32 UTC");
});

test("a recent moment drops the year but keeps the order", () => {
  assert.equal(fmtDayTime(INSTANT), "2 May, 14:32 UTC");
});

test("a stamp keeps its seconds, so two runs a minute apart are not identical", () => {
  assert.equal(fmtStamp(INSTANT), "2 May 2026, 14:32:07 UTC");
});

test("a date-only value stays the same calendar day west of UTC", () => {
  // Parsed as an ISO instant it would land on UTC midnight and show as 1 May
  // in Los Angeles. The backfill page read "back to 20 August" for history starting
  // on the 21st exactly this way.
  assert.equal(fmtDate("2026-08-21"), "21 Aug 2026");
});

test("nothing in, a dash out", () => {
  for (const f of [fmtDate, fmtDayShort, fmtMonth, fmtTime, fmtDayTime, fmtDateTime, fmtStamp]) {
    assert.equal(f(null), "—");
    assert.equal(f(undefined), "—");
    assert.equal(f(""), "—");
  }
});


for (const instant of ["2026-10-20T00:00:00Z", "2026-10-20T23:00:00Z"]) {
  test(`${instant} renders its UTC day, not the browser day`, () => {
    assert.equal(fmtDate(instant), "20 Oct 2026");
    assert.equal(fmtDayShort(instant), "20 Oct");
    assert.equal(fmtMonth(instant), "Oct 2026");
  });
}

test("DST transitions cannot move a displayed UTC clock", () => {
  // US spring-forward and Sydney spring-forward, either side of the jump.
  for (const [instant, expected] of [
    ["2026-03-08T09:59:00Z", "8 Mar 2026, 09:59 UTC"],
    ["2026-03-08T10:01:00Z", "8 Mar 2026, 10:01 UTC"],
    ["2026-10-03T15:59:00Z", "3 Oct 2026, 15:59 UTC"],
    ["2026-10-03T16:01:00Z", "3 Oct 2026, 16:01 UTC"],
  ]) assert.equal(fmtDateTime(instant), expected);
});

test("offset-free API timestamps are UTC, not the viewer's wall clock", () => {
  assert.equal(fmtDateTime("2026-10-20T00:00:00"), "20 Oct 2026, 00:00 UTC");
});

test("an explicit offset is converted to the UTC day and clock", () => {
  assert.equal(fmtDate("2026-10-20T00:30:00+11:00"), "19 Oct 2026");
  assert.equal(fmtDateTime("2026-10-20T00:30:00+11:00"), "19 Oct 2026, 13:30 UTC");
});


test("long dates share the same UTC day rule", () => {
  assert.equal(fmtDateLong("2026-10-20T00:00:00Z"), "20 October 2026");
});

test("missing and invalid values keep the established fallback", () => {
  for (const f of [fmtDate, fmtDateLong, fmtDayShort, fmtMonth, fmtTime, fmtDayTime, fmtDateTime, fmtStamp]) {
    assert.equal(f(null), "—");
    assert.equal(f(""), "—");
  }
  for (const f of [fmtDate, fmtDayShort, fmtMonth]) assert.equal(f("not a date"), "not a date");
  for (const f of [fmtDateLong, fmtTime, fmtDayTime, fmtDateTime, fmtStamp]) assert.equal(f("not a date"), "—");
});

test("build metadata labels recorded UTC and does not invent a missing zone", () => {
  assert.equal(fmtBuildStamp(null, null), "development build");
  assert.equal(fmtBuildStamp("2026-10-20", null), "built 20 Oct 2026");
  assert.equal(fmtBuildStamp("2026-10-20", "23:00 UTC"), "built 20 Oct 2026, 23:00 UTC");
  assert.equal(fmtBuildStamp("2026-10-20", "23:00"), "built 20 Oct 2026 at 23:00 (time zone not recorded)");
});


test("space-separated offset-free timestamps are explicitly UTC too", () => {
  assert.equal(fmtDateTime("2026-10-20 00:00:00"), "20 Oct 2026, 00:00 UTC");
});

test("impossible dates and ambiguous non-ISO input are not normalised into other days", () => {
  for (const value of ["2026-02-30", "2026-13-01", "20 October 2026", "10/20/2026"]) {
    assert.equal(fmtDate(value), value);
    assert.equal(fmtDateTime(value), "—");
  }
  assert.equal(fmtBuildStamp("2026-02-30", "23:00 UTC"), "built —");
});


test("the saved zone moves only event clocks across midnight, in both directions", () => {
  const east = eventTimeFormatters("Australia/Sydney");
  const west = eventTimeFormatters("America/New_York");
  assert.equal(east.fmtDateTime("2026-10-20T13:00:00Z"), "21 Oct 2026, 00:00 GMT+11");
  assert.equal(west.fmtDateTime("2026-10-20T02:00:00Z"), "19 Oct 2026, 22:00 GMT-4");
  assert.equal(fmtDate("2026-10-20T02:00:00Z"), "20 Oct 2026");
  assert.equal(fmtDate("2026-10-20"), "20 Oct 2026");
  assert.equal(fmtMonth("2026-10"), "Oct 2026");
  assert.equal(east.fmtDateTime("2026-10-20"), "—");
});

test("event clocks use the offset on either side of daylight saving", () => {
  const sydney = eventTimeFormatters("Australia/Sydney");
  assert.equal(sydney.fmtDayTime("2026-10-03T15:59:00Z"), "4 Oct, 01:59 GMT+10");
  assert.equal(sydney.fmtDayTime("2026-10-03T16:01:00Z"), "4 Oct, 03:01 GMT+11");
  assert.equal(sydney.fmtTime("2026-04-04T15:30:00Z"), "02:30 GMT+11");
  assert.equal(sydney.fmtTime("2026-04-04T16:30:00Z"), "02:30 GMT+10");
});

test("explicit offsets and offset-free UTC values identify the same instant", () => {
  const kolkata = eventTimeFormatters("Asia/Kolkata");
  for (const value of ["2026-10-03T13:30:07Z", "2026-10-03T13:30:07", "2026-10-04T00:30:07+11:00"]) {
    assert.equal(kolkata.fmtStamp(value), "3 Oct 2026, 19:00:07 GMT+5:30");
  }
});

test("an absent or unsupported zone uses UTC, not the browser's zone", () => {
  for (const zone of [undefined, null, "", "Not/AZone"]) {
    assert.equal(eventTimeFormatters(zone).fmtDateTime(INSTANT), "2 May 2026, 14:32 UTC");
  }
});
