// You, your team and your organisation — the suite's "How you compare" pattern,
// plus a grouped chart of the seven levers and what each group uses Copilot for.
//
// Since phase 7c the groups are drawn from everybody who has used any Microsoft
// Copilot app, not only the people who have handed work over to Cowork, and the
// brief score and the levers are averaged over every app. Two of the three
// measures below are still about handed-over work alone and say so on their own
// labels: credits are charged to a Cowork task, so there is nothing to charge
// for a question somebody typed into Copilot Chat (``docs/parity.md`` row 83).
//
// There was a fourth measure, the share of Cowork tasks completed. Whether a
// task completed was judged from Cowork's answer, which is not kept, so the
// measure is gone and the card says so rather than comparing three groups on
// 0% (``lib/promptsOnly.ts``).
import { useEffect, useState } from "react";
import {
  Bar,
  BarChart,
  CartesianGrid,
  Legend,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import { api } from "../api/client";
import type { GroupFigures, Lever, PersonalComparison, SuggestedPrompt, UseCaseBoardRow } from "../api/types";
import { LEVERS, LEVER_LABEL } from "../lib/analysis";
import { fmtCredits, num1 } from "../lib/format";
import { unavailableNote } from "../lib/promptsOnly";
import ChartCard from "./ChartCard";
import ChartTooltip from "./ChartTooltip";
import ChartLegend from "./ChartLegend";
import { CHART_COLORS, seriesFill } from "./chartTheme";

const ORG_COLOUR = CHART_COLORS[3];

type Series = { key: "mine" | "team" | "organisation"; label: string; colour: string };

function seriesFor(c: PersonalComparison, self: boolean): Series[] {
  const out: Series[] = [{ key: "mine", label: self ? "You" : "This person", colour: CHART_COLORS[0] }];
  if (c.team_state === "shown" && c.team) {
    const label = c.team_label?.endsWith("'s team") ? c.team_label : `${self ? "Your" : "Their"} team · ${c.team_label}`;
    out.push({ key: "team", label, colour: CHART_COLORS[1] });
  }
  if (c.organisation_state === "shown" && c.organisation) {
    out.push({ key: "organisation", label: "Organisation", colour: ORG_COLOUR });
  }
  return out;
}

/** Why a group is missing, in the reader's terms — the suite's wording. */
function withheldNotes(c: PersonalComparison, self: boolean): string[] {
  const notes: string[] = [];
  const you = self ? "you" : "they";
  if (c.team_state === "too_small") {
    notes.push(
      `No team comparison — ${c.team_label ?? `${self ? "your" : "their"} team`} has ${c.team_peers} other ${
        c.team_peers === 1 ? "person" : "people"
      } using Copilot, and a team average is only shown from ${c.min_team_peers}. Below that, the average and ${
        self ? "your" : "their"
      } own figure together would give an individual's number away.`,
    );
  } else if (c.team_state === "unknown") {
    notes.push(
      `No team comparison — we don't know which team ${you} are in, because the directory record has no department or manager.`,
    );
  }
  if (c.organisation_state === "too_small") {
    notes.push(
      `No organisation comparison — only ${c.org_peers} other ${c.org_peers === 1 ? "person uses" : "people use"} Copilot, below the floor of ${c.min_team_peers}.`,
    );
  }
  return notes;
}

const MEASURES: { key: keyof GroupFigures; label: string; fmt: (v: number | null) => string; max?: number }[] = [
  { key: "average_score", label: "Brief score", fmt: (v) => (v == null ? "—" : `${num1(v)}/10`), max: 10 },
  { key: "tasks_per_person", label: "Cowork tasks", fmt: (v) => (v == null ? "—" : num1(v)) },
  { key: "credits_per_task", label: "Credits per Cowork task", fmt: (v) => fmtCredits(v) },
];

/** The overall comparison — one small bar group per measure, as in the siblings. */
export function HowYouCompare({
  c,
  self = true,
  id,
  size,
}: {
  c: PersonalComparison;
  self?: boolean;
  id?: string;
  size?: "small" | "section";
}) {
  const series = seriesFor(c, self);
  const notes = withheldNotes(c, self);
  return (
    <ChartCard
      id={id}
      size={size}
      title={self ? "How you compare" : "How they compare"}
      info={`Your figures beside your team's and the organisation's averages, over every Microsoft Copilot app. A group is shown only when at least ${c.min_team_peers} other ${
        c.min_team_peers === 1 ? "person in it uses" : "people in it use"
      } Copilot, so nobody's figures can be worked out. The brief score covers every app; the other two are about work handed over to Cowork, because only a Cowork task is charged credits.`}
      subtitle={`${series.map((s) => s.label).join(", ")} · averages, never another individual's figures`}
    >
      <div className="grid gap-6 md:grid-cols-2 xl:grid-cols-3">
        {MEASURES.map((m) => {
          const values = series.map((s) => {
            const g = s.key === "mine" ? c.mine : s.key === "team" ? c.team : c.organisation;
            const v = g ? (g[m.key] as number | null) : null;
            // "Tasks" is a count for you and a per-person average for a group.
            return { ...s, value: v };
          });
          const max = m.max ?? Math.max(1, ...values.map((v) => v.value ?? 0));
          return (
            <div key={m.key}>
              <div className="mb-3 text-xs font-semibold uppercase tracking-wide text-slate-400 dark:text-slate-500">
                {m.label}
                {m.key === "tasks_per_person" && <span className="normal-case"> (per person)</span>}
              </div>
              <div className="space-y-3">
                {values.map((v) => (
                  <div key={v.key}>
                    <div className="mb-1 flex items-center justify-between gap-2 text-xs">
                      <span className="truncate font-medium text-slate-700 dark:text-slate-200">{v.label}</span>
                      <span className="shrink-0 tabular-nums text-slate-500 dark:text-slate-400">{m.fmt(v.value)}</span>
                    </div>
                    <div className="h-3 w-full overflow-hidden rounded-full bg-slate-100 dark:bg-slate-700/60">
                      <div
                        className="h-3 rounded-full"
                        style={{
                          width: v.value == null ? "0%" : `${Math.max((v.value / max) * 100, 2)}%`,
                          backgroundColor: v.colour,
                        }}
                      />
                    </div>
                  </div>
                ))}
              </div>
            </div>
          );
        })}
      </div>
      {notes.map((n) => (
        <p key={n} className="mt-4 rounded-lg bg-slate-50 p-3 text-xs text-slate-500 dark:bg-slate-800/60 dark:text-slate-400">
          {n}
        </p>
      ))}
      <p className="mt-4 text-xs text-slate-400 dark:text-slate-500">
        Credits per task are estimates. Groups are compared over everything collected, and exclude{" "}
        {self ? "you" : "this person"}.
      </p>
      <p className="mt-2 text-xs text-slate-400 dark:text-slate-500">
        {unavailableNote("Completion rates")}
      </p>
    </ChartCard>
  );
}

/** The seven levers as a grouped bar chart — thick bars, a legend, values on hover. */
export function LeverComparisonChart({
  c,
  focus,
  self = true,
}: {
  c: PersonalComparison;
  focus: Lever | null;
  self?: boolean;
}) {
  const series = seriesFor(c, self);
  const data = LEVERS.map((lever) => {
    const row: Record<string, string | number | null> = {
      lever: `${LEVER_LABEL[lever]}${lever === focus ? " ◆" : ""}`,
    };
    for (const s of series) {
      const g = s.key === "mine" ? c.mine : s.key === "team" ? c.team : c.organisation;
      row[s.label] = g?.levers[lever] ?? null;
    }
    return row;
  });
  return (
    <div className="min-w-0">
      <ResponsiveContainer width="100%" height={300}>
        <BarChart data={data} margin={{ left: -16, right: 8, top: 8 }} barCategoryGap="22%" barGap={3}>
          <CartesianGrid strokeDasharray="3 3" vertical={false} stroke="#e2e8f0" />
          <XAxis dataKey="lever" stroke="#94a3b8" fontSize={11} interval={0} />
          <YAxis domain={[0, 3]} ticks={[0, 1, 2, 3]} stroke="#94a3b8" fontSize={11} />
          <Tooltip content={<ChartTooltip />} cursor={{ fill: "rgba(148,163,184,0.12)" }} />
          <Legend content={<ChartLegend items={series.map((s)=>({name:s.label,fill:seriesFill(CHART_COLORS.indexOf(s.colour),series.length)}))} />} />
          {series.map((s) => (
            <Bar key={s.key} dataKey={s.label} fill={seriesFill(CHART_COLORS.indexOf(s.colour),series.length)} radius={[4, 4, 0, 0]} maxBarSize={28} />
          ))}
        </BarChart>
      </ResponsiveContainer>
      <p className="text-xs text-slate-400 dark:text-slate-500">
        Each lever out of 3, averaged over the briefs that needed it — a quick question needs no guardrails, so it
        isn&rsquo;t marked down for having none.{focus ? " ◆ marks the lever to work on." : ""}
        {/* The chat-versus-Cowork lever split is said by the one page that draws this chart
            (``PersonalPage.tsx``, under the chart), so it is deliberately not repeated here. */}
      </p>
    </div>
  );
}

function Board({
  title,
  rows,
  empty,
  onPick,
}: {
  title: string;
  rows: UseCaseBoardRow[];
  empty: string;
  onPick: (r: UseCaseBoardRow) => void;
}) {
  const max = Math.max(1, ...rows.map((r) => r.people));
  return (
    <div>
      <h3 className="mb-3 text-sm font-semibold text-slate-700 dark:text-slate-200">{title}</h3>
      {rows.length === 0 ? (
        <p className="text-sm text-slate-500 dark:text-slate-400">{empty}</p>
      ) : (
        <ul className="space-y-2">
          {rows.map((r) => (
            <li key={r.use_case_id}>
              <button
                type="button"
                onClick={() => onPick(r)}
                title="Show a suggested prompt"
                className="grid w-full grid-cols-[1fr_7rem_4.5rem] items-center gap-3 rounded-md px-1 py-0.5 text-left text-sm hover:bg-brand-50 dark:hover:bg-brand-900/20"
              >
              <span className="truncate text-slate-700 dark:text-slate-200" title={r.name}>
                {r.you ? (
                  <span className="mr-1.5 font-semibold text-brand-700 dark:text-brand-300" title="You do this too">
                    ● 
                  </span>
                ) : (
                  <span className="mr-1.5 text-slate-300 dark:text-slate-600" title="You don't do this yet">
                    ○ 
                  </span>
                )}
                {r.name}
              </span>
              <span className="h-2 rounded-full bg-slate-100 dark:bg-slate-700">
                <span
                  className="block h-2 rounded-full"
                  style={{ width: `${(100 * r.people) / max}%`, backgroundColor: r.you ? CHART_COLORS[0] : ORG_COLOUR }}
                />
              </span>
              <span className="text-right text-xs tabular-nums text-slate-500 dark:text-slate-400">
                {r.people} {r.people === 1 ? "person" : "people"}
              </span>
              </button>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

/** A reusable brief for one use case, drawn from everyone's best briefs for it. */
function PromptDialog({ row, onClose }: { row: UseCaseBoardRow; onClose: () => void }) {
  const [data, setData] = useState<SuggestedPrompt | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [copied, setCopied] = useState(false);
  useEffect(() => {
    let cancelled = false;
    api<SuggestedPrompt>(`/metrics/me/use-cases/${encodeURIComponent(row.use_case_id)}/suggested-prompt`)
      .then((d) => !cancelled && setData(d))
      .catch((e: unknown) => !cancelled && setError(e instanceof Error ? e.message : "Couldn't suggest a prompt."));
    return () => {
      cancelled = true;
    };
  }, [row.use_case_id]);
  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/40 p-4" onClick={onClose}>
      <div
        role="dialog"
        aria-modal="true"
        aria-label={`Suggested prompt: ${row.name}`}
        className="card max-h-[85vh] w-full max-w-2xl overflow-y-auto p-6"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="mb-1 flex items-start justify-between gap-4">
          <h3 className="text-base font-semibold text-slate-800 dark:text-slate-100">{row.name}</h3>
          <button type="button" onClick={onClose} className="text-slate-400 hover:text-slate-600" aria-label="Close">
            ✕
          </button>
        </div>
        <p className="mb-4 text-xs text-slate-500 dark:text-slate-400">
          {row.you ? "● You do this too" : "○ You don't do this yet"} · {row.people}{" "}
          {row.people === 1 ? "person does" : "people do"} this. A suggested brief, combined from the strongest briefs
          people wrote for it in any Copilot app — with every name and detail taken out.
        </p>
        {!data && !error && <p className="text-sm text-slate-500">Writing a suggested prompt…</p>}
        {error && <p className="rounded-lg bg-amber-50 p-3 text-sm text-amber-800 dark:bg-amber-900/20 dark:text-amber-200">{error}</p>}
        {data && (
          <>
            <div className="whitespace-pre-wrap rounded-lg bg-slate-50 p-4 text-sm text-slate-800 dark:bg-slate-900/40 dark:text-slate-100">
              {data.prompt}
            </div>
            <div className="mt-3 flex items-center justify-between gap-3">
              <span className="text-xs text-slate-400">
                Based on {data.based_on} brief{data.based_on === 1 ? "" : "s"}. Fill in the [placeholders] before using it.
              </span>
              <button
                type="button"
                className="btn-primary"
                onClick={() => {
                  void navigator.clipboard.writeText(data.prompt).then(() => setCopied(true));
                }}
              >
                {copied ? "Copied ✓" : "Copy prompt"}
              </button>
            </div>
            {data.tips.length > 0 && (
              <ul className="mt-4 list-disc space-y-1 pl-5 text-sm text-slate-600 dark:text-slate-300">
                {data.tips.map((t) => (
                  <li key={t}>{t}</li>
                ))}
              </ul>
            )}
          </>
        )}
      </div>
    </div>
  );
}

/** What your team and your organisation use Copilot for, marking what you do too. */
export function UseCaseBoards({
  c,
  self = true,
  id,
  size,
  title,
  lead,
}: {
  c: PersonalComparison;
  self?: boolean;
  id?: string;
  size?: "small" | "section";
  /** Overrides the default heading. */
  title?: string;
  /** Shown above the two boards, e.g. the person's own use cases. */
  lead?: React.ReactNode;
}) {
  const [picked, setPicked] = useState<UseCaseBoardRow | null>(null);
  return (
    <ChartCard
      id={id}
      size={size}
      info="What you use Copilot for, then what your team and organisation use it for, ranked by how many people do each. Every Copilot app, not only work handed over to Cowork. Select one of theirs for a suggested prompt to try."
      title={title ?? (self ? "What others use Copilot for" : "What others use it for")}
      subtitle={`The most common use cases, by how many people do them. ● ${
        self ? "you do this too" : "this person does it too"
      } · ○ ${self ? "you don't yet" : "they don't yet"}.`}
    >
      {lead}
      <div className="grid gap-8 lg:grid-cols-2">
        <Board
          title={c.team_state === "shown" ? `${self ? "Your" : "Their"} team · ${c.team_label}` : "Your team"}
          rows={c.team_use_cases}
          empty={c.team_state === "shown" ? "No use cases yet." : "Not shown — see How you compare."}
          onPick={setPicked}
        />
        <Board
          title="Your organisation"
          rows={c.org_use_cases}
          empty={c.organisation_state === "shown" ? "No use cases yet." : "Not shown — the organisation is too small."}
          onPick={setPicked}
        />
      </div>
      <p className="mt-4 text-xs text-slate-400 dark:text-slate-500">Click a use case for a suggested prompt.</p>
      {picked && <PromptDialog key={picked.use_case_id} row={picked} onClose={() => setPicked(null)} />}
    </ChartCard>
  );
}
