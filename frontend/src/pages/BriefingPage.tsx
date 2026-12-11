import { copilotAppName } from "../lib/copilotApps";
import { useEffect, useState, type ReactNode } from "react";
import {
  Bar,
  BarChart,
  CartesianGrid,
  Cell,
  ReferenceLine,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import { api } from "../api/client";
import type {
  BriefingCharts,
  BriefingFigure,
  BriefingMonth,
  BriefingPair,
  BriefingSection,
  BriefingSentence,
  ExecBriefing,
  Movement,
} from "../api/types";
import ChartLegend from "../components/ChartLegend";
import FilterBar from "../components/FilterBar";
import InfoTip from "../components/InfoTip";
import { filterDeps, metricsQuery, useFilters } from "../filters/FiltersContext";
import { CHART_COLORS } from "../lib/chartStyles";
import { fmtDateLong as longDay, fmtMonth } from "../lib/format";

/**
 * The executive briefing: one window against the window before it, as charts
 * with the finished sentences underneath them.
 *
 * Every sentence and every series on this page comes from the server exactly as
 * it was sent (`api/briefing.py`). The page does not assemble a word, round a
 * figure, total a series or decide which movement matters — if it did, there
 * would be two sets of wording and two sets of arithmetic to keep in step, and
 * only one of each would be tested.
 *
 * Every chart carries a named legend and every status carries a shape and a
 * word, so nothing on the page is readable only in colour
 * (`standards/ux.md`). Fills are solid: no hatching, no dot or line textures.
 */

/** This window and the one before it, in the two fills used everywhere on the
 *  page. Both are named in a legend wherever they appear — the darker bar is
 *  never the only thing that says which window it is. */
const NOW_FILL = CHART_COLORS[0];
const WAS_FILL = "#94a3b8";

const PERIOD_LEGEND = [
  { name: "This window", fill: NOW_FILL },
  { name: "The window before", fill: WAS_FILL },
];

const AXIS = { stroke: "#94a3b8", fontSize: 11 } as const;
/** One grey at a low opacity rather than a light grey: Recharts needs a literal
 *  colour, and a light one that reads as a hairline on white glares on the dark
 *  theme's near-black. */
const GRID = { strokeDasharray: "3 3", stroke: "#94a3b8", strokeOpacity: 0.3 } as const;

/** The movement as a shape and a word.
 *
 *  The server's ladder has five bands and three special cases, so eight words
 *  and six marks arrive here (`api/briefing.py` → `MOVES`). Rather than listing
 *  them, this reads the word: anything that starts "up" rises, anything that
 *  starts "down" falls. A word none of the branches recognise still renders —
 *  as an outlined chip showing whatever mark and word the server sent — so a
 *  ninth case added server-side appears as itself instead of vanishing. */
function Move({ m, large = false }: { m: Movement; large?: boolean }) {
  const size = large ? "h-8 gap-2 px-3 text-sm" : "h-6 gap-1.5 px-2.5 text-xs";
  const base = `inline-flex shrink-0 items-center rounded-full border font-medium ${size}`;
  const skin =
    m.direction === "not comparable"
      ? "border-dashed border-slate-300 bg-transparent text-slate-500 dark:border-slate-600 dark:text-slate-400"
      : m.direction === "about level"
        ? "border-dashed border-slate-400 bg-transparent text-slate-600 dark:border-slate-500 dark:text-slate-300"
        : m.direction.startsWith("up")
          ? "border-slate-800 bg-slate-800 text-white dark:border-slate-200 dark:bg-slate-200 dark:text-slate-900"
          : m.direction.startsWith("down")
            ? "border-slate-700 bg-transparent text-slate-700 dark:border-slate-300 dark:text-slate-200"
            : "border-slate-400 bg-transparent text-slate-600 dark:border-slate-500 dark:text-slate-300";
  return (
    <span className={`${base} ${skin}`} title={`${m.direction} on the window before`}>
      <span aria-hidden className="leading-none">
        {m.mark}
      </span>
      <span className="whitespace-nowrap uppercase tracking-wide">{m.direction}</span>
    </span>
  );
}

/** One of the four figures across the top. The figure is the server's, the unit
 *  is the server's, and the movement beside it is the server's word. */
function FigureTile({ f }: { f: BriefingFigure }) {
  return (
    <div className="rounded-lg border border-slate-200 px-4 py-3 dark:border-slate-700">
      <p className="text-xs font-medium uppercase tracking-wide text-slate-500 dark:text-slate-400">
        {f.label}
      </p>
      <p className="mt-1 text-2xl font-semibold tabular-nums text-slate-900 dark:text-slate-50">
        {f.value === null ? (
          <span className="text-base font-normal text-slate-400 dark:text-slate-500">
            not measured
          </span>
        ) : (
          <>
            {f.value.toLocaleString("en-GB")}
            {f.unit && <span className="text-base font-normal">{f.unit}</span>}
          </>
        )}
      </p>
      {f.value !== null && (
        <p className="mt-2">
          <Move m={f.movement} />
        </p>
      )}
    </div>
  );
}

function Tip({ children }: { children: ReactNode }) {
  return (
    <div className="rounded-lg border border-slate-200 bg-white px-3 py-2 text-xs shadow-lg dark:border-slate-700 dark:bg-slate-800">
      {children}
    </div>
  );
}

/** Which calendar month the current window opens in, and everything from it on.
 *  The server flags one month; the bars from there onwards belong to the window,
 *  so the index is found once and compared against. */
function boundaryIndex(rows: BriefingMonth[]): number {
  const i = rows.findIndex((r) => r.starts_window);
  return i === -1 ? rows.length : i;
}

/** A month-by-month column chart, with a labelled divider where the window
 *  opens. The two fills are named in the legend, so the divider and the words
 *  carry the meaning and the colour only reinforces it. */
function MonthColumns({
  rows,
  dataKey,
  noun,
  height = 190,
}: {
  rows: BriefingMonth[];
  dataKey: "conversations" | "people" | "credits";
  noun: string;
  height?: number;
}) {
  if (!rows.length) return <NoSeries />;
  const edge = boundaryIndex(rows);
  const divider = rows[edge]?.month;
  return (
    <>
      <ResponsiveContainer width="100%" height={height}>
        {/* Room above the plot for the divider's label, which sits over the
            tallest bar if it is drawn inside. */}
        <BarChart data={rows} margin={{ left: 0, right: 8, top: 18, bottom: 0 }}>
          <CartesianGrid {...GRID} vertical={false} />
          <XAxis
            dataKey="month"
            {...AXIS}
            interval={0}
            tickFormatter={(v: string) => fmtMonth(v)}
          />
          <YAxis allowDecimals={false} {...AXIS} width={44} />
          <Tooltip
            cursor={{ fill: "rgba(148,163,184,0.12)" }}
            content={({ active, payload, label }) =>
              active && payload?.length ? (
                <Tip>
                  <p className="font-medium">{fmtMonth(String(label))}</p>
                  <p className="mt-1 tabular-nums">
                    {Number(payload[0].value ?? 0).toLocaleString("en-GB")} {noun}
                  </p>
                </Tip>
              ) : null
            }
          />
          {divider && edge > 0 && (
            <ReferenceLine
              x={divider}
              stroke="#64748b"
              strokeDasharray="4 3"
              label={{ value: "window opens", position: "top", fontSize: 10, fill: "#64748b" }}
            />
          )}
          <Bar dataKey={dataKey} isAnimationActive={false} maxBarSize={48}>
            {rows.map((r, i) => (
              <Cell key={r.month} fill={i >= edge ? NOW_FILL : WAS_FILL} />
            ))}
          </Bar>
        </BarChart>
      </ResponsiveContainer>
      <ChartLegend items={PERIOD_LEGEND} />
    </>
  );
}

/** One row per name, this window beside the one before it. Horizontal because
 *  the names are words of very different lengths, and a column chart turns those
 *  into unreadable diagonal labels. */
function PairedBars({ rows, noun, note, formatLabel = String }: { rows: BriefingPair[]; noun: string; note?: string; formatLabel?: (value: string) => string }) {
  if (!rows.length) return <NoSeries />;
  // Only worth saying when a row is actually missing its earlier bar.
  const incomparable = note && rows.some((r) => r.was === null);
  return (
    <>
      <ResponsiveContainer width="100%" height={Math.max(130, rows.length * 34 + 24)}>
        <BarChart
          data={rows}
          layout="vertical"
          margin={{ left: 0, right: 16, top: 4, bottom: 0 }}
          barCategoryGap="22%"
        >
          <CartesianGrid {...GRID} horizontal={false} />
          <XAxis type="number" allowDecimals={false} {...AXIS} />
          <YAxis type="category" dataKey="name" width={formatLabel === String ? 108 : 144} tickFormatter={formatLabel} {...AXIS} />
          <Tooltip
            cursor={{ fill: "rgba(148,163,184,0.12)" }}
            content={({ active, payload, label }) =>
              active && payload?.length ? (
                <Tip>
                  <p className="font-medium">{formatLabel(String(label))}</p>
                  {payload.map((p) => (
                    <p key={String(p.name)} className="mt-1 tabular-nums">
                      {String(p.name)}:{" "}
                      {p.value === null || p.value === undefined
                        ? "not comparable"
                        : `${Number(p.value).toLocaleString("en-GB")} ${noun}`}
                    </p>
                  ))}
                </Tip>
              ) : null
            }
          />
          <Bar dataKey="now" name="This window" fill={NOW_FILL} isAnimationActive={false} />
          <Bar dataKey="was" name="The window before" fill={WAS_FILL} isAnimationActive={false} />
        </BarChart>
      </ResponsiveContainer>
      <ChartLegend items={PERIOD_LEGEND} />
      {incomparable && (
        <p className="pt-2 text-center text-xs text-slate-500 dark:text-slate-400">{note}</p>
      )}
    </>
  );
}

/** The seven parts of a good brief, each averaged out of three. The scale is
 *  fixed to the server's `levers_out_of` rather than the tallest bar, so a
 *  tenant briefing badly does not get a chart that looks full. */
function LeverBars({
  rows,
  outOf,
}: {
  rows: { name: string; average: number | null }[];
  outOf: number;
}) {
  const drawn = rows.filter((r) => r.average !== null);
  if (!drawn.length) return <NoSeries />;
  return (
    <ResponsiveContainer width="100%" height={Math.max(150, drawn.length * 26 + 24)}>
      <BarChart data={drawn} layout="vertical" margin={{ left: 0, right: 28, top: 4, bottom: 0 }}>
        <CartesianGrid {...GRID} horizontal={false} />
        <XAxis type="number" domain={[0, outOf]} ticks={[0, 1, 2, 3]} {...AXIS} />
        <YAxis type="category" dataKey="name" width={132} {...AXIS} />
        <Tooltip
          cursor={{ fill: "rgba(148,163,184,0.12)" }}
          content={({ active, payload, label }) =>
            active && payload?.length ? (
              <Tip>
                <p className="font-medium">{String(label)}</p>
                <p className="mt-1 tabular-nums">
                  {Number(payload[0].value ?? 0)} out of {outOf} on average
                </p>
              </Tip>
            ) : null
          }
        />
        <Bar dataKey="average" fill={CHART_COLORS[2]} isAnimationActive={false} />
      </BarChart>
    </ResponsiveContainer>
  );
}

/** The average brief score week by week, out of ten. */
function WeekColumns({
  rows,
  outOf,
}: {
  rows: { week: string; score: number | null }[];
  outOf: number;
}) {
  if (!rows.length) return <NoSeries />;
  return (
    <ResponsiveContainer width="100%" height={150}>
      <BarChart data={rows} margin={{ left: 0, right: 8, top: 4, bottom: 0 }}>
        <CartesianGrid {...GRID} vertical={false} />
        <XAxis dataKey="week" {...AXIS} tickFormatter={(v: string) => longDay(v).slice(0, 6)} />
        <YAxis domain={[0, outOf]} ticks={[0, 5, 10]} width={44} {...AXIS} />
        <Tooltip
          cursor={{ fill: "rgba(148,163,184,0.12)" }}
          content={({ active, payload, label }) =>
            active && payload?.length ? (
              <Tip>
                <p className="font-medium">Week of {longDay(String(label))}</p>
                <p className="mt-1 tabular-nums">
                  {Number(payload[0].value ?? 0)} out of {outOf} on average
                </p>
              </Tip>
            ) : null
          }
        />
        <Bar dataKey="score" fill={CHART_COLORS[0]} isAnimationActive={false} maxBarSize={36} />
      </BarChart>
    </ResponsiveContainer>
  );
}

/** A chart with nothing in it says so, rather than drawing empty axes that look
 *  like a figure of zero. */
function NoSeries() {
  return (
    <p className="py-8 text-center text-sm text-slate-400 dark:text-slate-500">
      <span aria-hidden className="mr-2">
        ○
      </span>
      Nothing measured to chart here.
    </p>
  );
}

/** The chart that belongs beside a section, or nothing when that section has no
 *  series. Keyed off the section's own key, which is what the server keys the
 *  charts by, so a section and its chart cannot drift apart. */
function SectionChart({ k, c }: { k: string; c: BriefingCharts }) {
  switch (k) {
    case "adoption":
      return <MonthColumns rows={c.adoption} dataKey="people" noun="people" />;
    case "volume":
      return <MonthColumns rows={c.volume} dataKey="conversations" noun="conversations" />;
    case "apps":
      return <PairedBars rows={c.apps} noun="conversations" formatLabel={copilotAppName} />;
    case "departments":
      return (
        <PairedBars rows={c.departments} noun="conversations" note={c.departments_note} />
      );
    case "cowork":
      return <PairedBars rows={c.cowork} noun="tasks" />;
    case "quality":
      return (
        <div className="space-y-4">
          <LeverBars rows={c.quality.levers} outOf={c.quality.levers_out_of} />
          <div>
            <p className="mb-1 text-xs font-medium uppercase tracking-wide text-slate-500 dark:text-slate-400">
              Brief score by week, out of {c.quality.weekly_out_of}
            </p>
            <WeekColumns rows={c.quality.weekly} outOf={c.quality.weekly_out_of} />
          </div>
        </div>
      );
    case "cost":
      return <MonthColumns rows={c.cost} dataKey="credits" noun="Copilot Credits" />;
    default:
      return null;
  }
}

function Line({ s }: { s: BriefingSentence }) {
  return (
    <li className="flex items-start gap-3 py-2.5">
      {s.movement ? (
        <Move m={s.movement} />
      ) : (
        <span className="inline-flex h-6 shrink-0 items-center text-xs italic text-slate-400 dark:text-slate-500">
          this window
        </span>
      )}
      <p className="text-sm leading-relaxed text-slate-700 dark:text-slate-200">{s.text}</p>
    </li>
  );
}

/** One card: the chart on top, the finished sentences underneath. The cost card
 *  runs the full width with the chart beside the words instead, because credits
 *  a month is the one series worth more room than half a page. */
function Card({
  s,
  charts,
  n,
  wide = false,
}: {
  s: BriefingSection;
  charts: BriefingCharts | null;
  n: number;
  wide?: boolean;
}) {
  const chart = charts && s.available ? <SectionChart k={s.key} c={charts} /> : null;
  const words = s.available ? (
    <ul className="divide-y divide-slate-100 dark:divide-slate-700">
      {s.sentences.map((line, i) => (
        <Line key={`${s.key}-${i}`} s={line} />
      ))}
    </ul>
  ) : (
    <p className="py-3 text-sm leading-relaxed text-slate-500 dark:text-slate-400">
      <span aria-hidden className="mr-2">
        ○
      </span>
      {s.note ?? "Nothing to report for this window."}
    </p>
  );
  return (
    <section className={`card p-5 ${wide ? "lg:col-span-2" : ""}`}>
      <h2 className="mb-4 flex items-baseline gap-2 text-sm font-semibold text-slate-700 dark:text-slate-200">
        <span className="tabular-nums text-slate-300 dark:text-slate-600">
          {String(n).padStart(2, "0")}
        </span>
        {s.title}
      </h2>
      {wide ? (
        <div className="grid gap-6 lg:grid-cols-2">
          <div>{chart}</div>
          <div>{words}</div>
        </div>
      ) : (
        <>
          {chart}
          <div className="mt-2">{words}</div>
        </>
      )}
    </section>
  );
}

export default function BriefingPage() {
  const filters = useFilters();
  const [r, setR] = useState<ExecBriefing | null>(null);
  const [loaded, setLoaded] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [showRules, setShowRules] = useState(false);

  useEffect(() => {
    let active = true;
    (async () => {
      try {
        const res = await api<ExecBriefing>(`/metrics/exec/briefing${metricsQuery(filters)}`);
        if (!active) return;
        setR(res);
        setError(null);
      } catch (e) {
        if (active) setError(e instanceof Error ? e.message : "Couldn't load the briefing");
      } finally {
        if (active) setLoaded(true);
      }
    })();
    return () => {
      active = false;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [filterDeps(filters)]);

  // Not named `window`: that is the browser's own, and shadowing it inside a
  // component is the kind of thing that works until someone adds a resize
  // listener three months from now.
  const win = r?.window ?? null;
  const prev = r?.previous ?? null;
  const charts = r?.charts ?? null;

  return (
    <div className="space-y-6">
      <div>
        <h1 className="text-2xl font-bold">Executive briefing</h1>
        <p className="mt-1 text-sm text-slate-500 dark:text-slate-400">
          How Copilot use has moved, in plain English. Every figure is measured and every sentence
          is built from fixed thresholds, so the same figures always produce the same words. Nobody
          is named, and departments with fewer than {r?.min_group ?? 5} people are never named at
          all.
        </p>
      </div>

      <FilterBar showPeople={false} />

      {error && (
        <div className="rounded-lg bg-red-50 px-3 py-2 text-sm text-red-700 dark:bg-red-950 dark:text-red-300">
          {error}
        </div>
      )}

      {loaded && !error && r && !r.has_data && (
        <div className="card p-6">
          <h2 className="text-lg font-semibold text-slate-800 dark:text-slate-100">
            Nothing to brief on yet
          </h2>
          <p className="mt-1 text-sm text-slate-500 dark:text-slate-400">
            The briefing needs Copilot use collected for this period and the period before it. Once
            a collection has run, this page fills itself in.
          </p>
        </div>
      )}

      {r && r.has_data && (
        <>
          <section className="card border-l-4 border-l-brand-500 p-6">
            {r.headline && (
              <div className="flex flex-wrap items-center gap-4">
                {r.headline.movement && <Move m={r.headline.movement} large />}
                <p className="text-lg font-medium leading-relaxed text-slate-800 dark:text-slate-100">
                  {r.headline.text}
                </p>
              </div>
            )}
            {win && prev && (
              <p className="mt-3 text-sm text-slate-500 dark:text-slate-400">
                {longDay(win.from)} to {longDay(win.to)}, against {longDay(prev.from)} to{" "}
                {longDay(prev.to)}.
                {r.collected_to ? ` Copilot use is collected up to ${longDay(r.collected_to)}.` : ""}
                <InfoTip>
                  Change the dates in the filter bar and both windows move together: the comparison
                  is always the same number of days immediately before the period you chose.
                  {charts ? ` ${charts.months_note}` : ""}
                </InfoTip>
              </p>
            )}
            {r.figures.length > 0 && (
              <div className="mt-5 grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
                {r.figures.map((f) => (
                  <FigureTile key={f.key} f={f} />
                ))}
              </div>
            )}
          </section>

          <div className="grid gap-6 lg:grid-cols-2">
            {r.sections.map((s, i) => (
              <Card key={s.key} s={s} charts={charts} n={i + 1} wide={s.key === "cost"} />
            ))}
          </div>

          <div className="card p-5">
            <button
              type="button"
              onClick={() => setShowRules((v) => !v)}
              aria-expanded={showRules}
              className="text-sm font-medium text-brand-600 hover:underline dark:text-brand-400"
            >
              {showRules ? "Hide" : "Show"} how these words are chosen
            </button>
            {showRules && (
              <div className="mt-3 space-y-3 text-sm text-slate-600 dark:text-slate-300">
                <p>
                  No model writes any of this. Each comparison takes the first band its change
                  reaches, so a figure on a boundary always gets the milder word.
                </p>
                <ul className="space-y-1">
                  {r.thresholds.moves.map((m) => (
                    <li key={m.word} className="flex items-center gap-3">
                      <span className="inline-flex w-36 items-center gap-1.5 text-slate-700 dark:text-slate-200">
                        <span aria-hidden>{m.mark}</span>
                        <span>{m.word}</span>
                      </span>
                      <span className="tabular-nums text-slate-500 dark:text-slate-400">
                        {m.at_least == null
                          ? "anything lower"
                          : `${m.at_least > 0 ? "+" : ""}${m.at_least}% or more`}
                      </span>
                    </li>
                  ))}
                </ul>
                <p>
                  A figure that went from nothing to something has no percentage behind it, so it is
                  called <span className="font-medium">up from none</span>; one that stopped
                  entirely is <span className="font-medium">down to none</span>; and a figure with
                  no earlier window to compare against is{" "}
                  <span className="font-medium">not comparable</span>.
                </p>
                <p>
                  A figure that is itself a percentage is compared in percentage points, not as a
                  percentage of a percentage. An app needs {r.thresholds.min_app_conversations}{" "}
                  conversations in one of the two windows before its movement is worth a sentence.
                </p>
              </div>
            )}
          </div>
        </>
      )}
    </div>
  );
}
