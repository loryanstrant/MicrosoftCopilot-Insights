// Format a 0..1 fraction as a rounded percentage.
export function pct(value: number | null | undefined): string {
  if (value === null || value === undefined || Number.isNaN(value)) return "—";
  return `${Math.round(value * 100)}%`;
}

/** A percentage the backend already scaled to 0..100 (`api/metrics.py::_pct`).
 *
 *  Use this for anything that comes back from a `_pct` call. There is
 *  deliberately no helper that infers the scale from the value: one existed,
 *  and because it read anything at or below 1 as a fraction it showed an app
 *  with 0.8% of the traffic as 80%. On a tenant using a dozen Copilot apps, or
 *  an office with a handful of people in it, there is always a share that
 *  small. One decimal below 10% so a genuinely small share is not rounded away
 *  to "0%". */
export function sharePct(value: number | null | undefined): string {
  if (value === null || value === undefined || Number.isNaN(value)) return "—";
  return `${value < 10 ? Math.round(value * 10) / 10 : Math.round(value)}%`;
}

/** A count-backed share. Preserve none/some/all even when SQL or display
 * rounding would erase a very small numerator or remainder. */
export function countShare(part: number | null | undefined, whole: number | null | undefined): string {
  if (part == null || whole == null || !Number.isFinite(part) || !Number.isFinite(whole) || whole <= 0) return "—";
  const value = 100 * part / whole;
  if (value > 0 && value < 1) return "Under 1%";
  if (value > 99 && value < 100) return "Over 99%";
  return sharePct(value);
}

// Format a 1..10 score with one decimal and a "/10" suffix.
export function score10(value: number | null | undefined): string {
  if (value === null || value === undefined || Number.isNaN(value)) return "—";
  return `${value.toFixed(1)}/10`;
}

export function num1(value: number | null | undefined): string {
  if (value === null || value === undefined || Number.isNaN(value)) return "—";
  return value.toFixed(1);
}

/** One locale for both UTC report days and organisation-local event clocks. */
export const DISPLAY_LOCALE = "en-GB";
const UTC = "UTC";
const DATE_ONLY = /^\d{4}-\d{2}-\d{2}$/;
const MONTH_ONLY = /^\d{4}-\d{2}$/;
const OFFSET_FREE = /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?$/;

/** API days and offset-free timestamps describe UTC; explicit offsets keep
 *  their instant. Never construct a viewer-local midnight for a UTC day. */
export function parseDay(value: string | null | undefined): Date | null {
  if (!value) return null;
  const normal = value.replace(" ", "T");
  const iso = MONTH_ONLY.test(normal) ? `${normal}-01T00:00:00Z`
    : DATE_ONLY.test(normal) ? `${normal}T00:00:00Z`
    : OFFSET_FREE.test(normal) ? `${normal}Z` : normal;
  // Accept ISO only: Date.parse's fallback can silently use the viewer's zone.
  const parts = iso.match(/^(\d{4})-(\d{2})-(\d{2})T\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?(?:Z|[+-]\d{2}:\d{2})$/);
  if (!parts) return null;
  const [, y, m, day] = parts.map(Number);
  const calendar = new Date(Date.UTC(y, m - 1, day));
  if (calendar.getUTCFullYear() !== y || calendar.getUTCMonth() !== m - 1 || calendar.getUTCDate() !== day) return null;
  const t = Date.parse(iso);
  return Number.isNaN(t) ? null : new Date(t);
}

/** Calendar labels match the date pickers and SQL bounds, not a local clock. */
function formatUtc(
  value: string | null | undefined,
  options: Intl.DateTimeFormatOptions,
  invalid = "—",
): string {
  if (!value) return "—";
  const d = parseDay(value);
  if (!d) return invalid;
  return d.toLocaleString(DISPLAY_LOCALE, { ...options, timeZone: UTC });
}

// A UTC day, e.g. "13 Oct 2026". Invalid date labels keep their source text.
export function fmtDate(value: string | null | undefined): string {
  return formatUtc(value, { day: "numeric", month: "short", year: "numeric" }, value ?? "—");
}

// The long-month day used by the briefing's server-written sentences.
export function fmtDateLong(value: string | null | undefined): string {
  return formatUtc(value, { day: "numeric", month: "long", year: "numeric" });
}

export function fmtDayShort(value: string | null | undefined): string {
  return formatUtc(value, { day: "numeric", month: "short" }, value ?? "—");
}

export function fmtMonth(value: string | null | undefined): string {
  return formatUtc(value, { month: "short", year: "numeric" }, value ?? "—");
}

const CLOCK = { hour: "2-digit", minute: "2-digit", hourCycle: "h23" } as const;
const DAY = { day: "numeric", month: "short" } as const;
const FULL_DAY = { ...DAY, year: "numeric" } as const;

export type EventTimeFormatter = (value: string | null | undefined) => string;

/** Bind event clocks to the saved solution zone, never to the browser. */
export function eventTimeFormatters(savedZone: string | null = UTC) {
  function make(options: Intl.DateTimeFormatOptions): EventTimeFormatter {
    // Use the offset at the instant (rather than an ambiguous abbreviation or
    // today's offset), including on both sides of a daylight-saving change.
    const timeZone = savedZone || UTC;
    let formatter: Intl.DateTimeFormat;
    let labelUtc = false;
    try {
      formatter = new Intl.DateTimeFormat(DISPLAY_LOCALE, { ...options, timeZone, timeZoneName: "shortOffset" });
      labelUtc = formatter.resolvedOptions().timeZone === UTC;
    } catch (err) {
      if (!(err instanceof RangeError)) throw err;
      // A browser's zone database can lag the server's. Fall back explicitly.
      formatter = new Intl.DateTimeFormat(DISPLAY_LOCALE, { ...options, timeZone: UTC, timeZoneName: "shortOffset" });
      labelUtc = true;
    }
    return (value) => {
      if (!value || DATE_ONLY.test(value) || MONTH_ONLY.test(value)) return "—";
      const instant = parseDay(value);
      if (!instant) return "—";
      return formatter.formatToParts(instant).map((p) => labelUtc && p.type === "timeZoneName" ? UTC : p.value).join("");
    };
  }

  return {
    fmtTime: make(CLOCK),
    fmtDateTime: make({ ...FULL_DAY, ...CLOCK }),
    fmtDayTime: make({ ...DAY, ...CLOCK }),
    fmtStamp: make({ ...FULL_DAY, ...CLOCK, second: "2-digit" }),
  };
}

const utcEventTime = eventTimeFormatters(UTC);

/** New builders record UTC explicitly. An older unlabelled build clock has
 *  no recoverable zone: name the gap instead of converting a guessed instant. */
export function fmtBuildStamp(date: string | null, time: string | null): string {
  if (!date) return "development build";
  const clock = time?.match(/^(\d{2}:\d{2}) UTC$/);
  if (clock) return `built ${utcEventTime.fmtDateTime(`${date}T${clock[1]}:00Z`)}`;
  return `built ${fmtDate(date)}${time ? ` at ${time} (time zone not recorded)` : ""}`;
}

// A duration in seconds as "45s", "12m", "3h 20m" or "2d 4h".
export function fmtDuration(seconds: number | null | undefined): string {
  if (seconds === null || seconds === undefined || Number.isNaN(seconds)) return "—";
  if (seconds < 60) return `${Math.max(0, Math.round(seconds))}s`;
  const m = Math.round(seconds / 60);
  if (m < 60) return `${m}m`;
  const h = Math.floor(m / 60);
  if (h < 24) return m % 60 ? `${h}h ${m % 60}m` : `${h}h`;
  const d = Math.floor(h / 24);
  return h % 24 ? `${d}d ${h % 24}h` : `${d}d`;
}

// Minutes with one decimal, e.g. "6.5 min". Sub-minute reads as such rather
// than "0.0 min", which looks like a broken measure.
export function fmtMinutes(value: number | null | undefined): string {
  if (value === null || value === undefined || Number.isNaN(value)) return "—";
  if (value < 1) return "Under 1 min";
  return value < 10 ? `${value.toFixed(1)} min` : `${Math.round(value)} min`;
}

/** A list as a sentence reads it: "Japanese", "Japanese and Russian",
 *  "Japanese, Russian and Thai". Empty in, empty out, so a caller can drop the
 *  clause rather than printing a dangling "written in ." */
export function joinWords(words: string[]): string {
  if (words.length <= 1) return words[0] ?? "";
  return `${words.slice(0, -1).join(", ")} and ${words[words.length - 1]}`;
}

export function titleCase(value: string | null | undefined): string {
  if (!value) return "—";
  return value.charAt(0).toUpperCase() + value.slice(1);
}

// Copilot Credits: whole numbers from 100 up, one decimal below.
export function fmtCredits(value: number | null | undefined): string {
  if (value === null || value === undefined || Number.isNaN(value)) return "—";
  const v = Math.abs(value) >= 100 ? Math.round(value) : Math.round(value * 10) / 10;
  return v.toLocaleString(undefined, { maximumFractionDigits: 1 });
}

// Microsoft's unit string is an identifier, not a word anybody says, so a
// figure carrying it reads as "credits" on screen. Any other unit is printed
// exactly as Microsoft returned it: a figure in a unit we cannot name is not
// credits, and the collector marks that row partial for the same reason
// (docs/sources/copilot-credits.md -> Rule 2).
export const CREDIT_UNIT = "copilotCredit";

export function creditUnitWord(unit: string | null | undefined): string {
  return !unit || unit === CREDIT_UNIT ? "credits" : unit;
}

// Money in the tenant's currency, e.g. "A$12.40"; small amounts keep cents.
export function fmtMoney(value: number | null | undefined, currency: string | null | undefined): string {
  if (value === null || value === undefined || Number.isNaN(value)) return "—";
  const digits = Math.abs(value) >= 1000 ? 0 : 2;
  try {
    return value.toLocaleString(undefined, {
      style: "currency",
      currency: currency || "USD",
      minimumFractionDigits: digits,
      maximumFractionDigits: digits,
    });
  } catch {
    return `${currency ?? ""} ${value.toFixed(digits)}`.trim();
  }
}

// Credits with their money alongside when a price is known: "320 credits (≈ A$3.20)".
export function fmtCreditsMoney(
  credits: number | null | undefined,
  price: { price: number | null; currency: string | null } | null | undefined,
): string {
  if (credits === null || credits === undefined) return "—";
  const base = `${fmtCredits(credits)} credit${credits === 1 ? "" : "s"}`;
  return price?.price ? `${base} (≈ ${fmtMoney(credits * price.price, price.currency)})` : base;
}

// A price per credit, e.g. "$0.0150" — cents would round it to nothing.
export function fmtPrice(value: number | null | undefined, currency: string | null | undefined): string {
  if (value === null || value === undefined || Number.isNaN(value)) return "—";
  try {
    return value.toLocaleString(undefined, {
      style: "currency",
      currency: currency || "USD",
      minimumFractionDigits: 4,
      maximumFractionDigits: 4,
    });
  } catch {
    return `${currency ?? ""} ${value.toFixed(4)}`.trim();
  }
}
