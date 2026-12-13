import { useEffect, useState } from "react";
import { api } from "../api/client";
import { useReportState } from "../filters/FiltersContext";
import { ReportLink } from "../filters/ReportNavigation";
import { currencies, emptyScenario, modelScenario, type Scenario } from "../lib/valueScenario";

const scopes = ["All Copilot apps", "Cowork only"];
const fields = [
  ["days", "Period (days)"],
  ["people", "Active people"],
  ["licence", "Licence allocation"],
  ["metered", "Extra metered spend"],
  ["hourly", "Value per hour"],
  ["minutes", "Usable minutes per person"],
] as const;
const muted = "text-sm text-slate-600 dark:text-slate-300";
const line = "flex items-center justify-between gap-3 border-b border-slate-200 py-2 dark:border-slate-600";
const number = (n: number) => n.toLocaleString("en-GB", { maximumSignificantDigits: 6 });

const examples: Scenario[] = [
  { currency: "AUD", days: "28", people: "17", licence: "990", metered: "30", hourly: "80", minutes: "60" },
  { currency: "AUD", days: "28", people: "10", licence: "450", metered: "30", hourly: "80", minutes: "30" },
];

export default function ValueScenario() {
  const [demo, setDemo] = useState<boolean>();
  const [failed, setFailed] = useState(false);
  useEffect(() => {
    const controller = new AbortController();
    api<{ demo: boolean }>("/metrics/outcomes?mode_only=true", { signal: controller.signal })
      .then(data => { if (!controller.signal.aborted) setDemo(data.demo); })
      .catch(() => { if (!controller.signal.aborted) setFailed(true); });
    return () => controller.abort();
  }, []);
  if (failed) return <p role="alert">Could not load scenario settings. Refresh to try again.</p>;
  if (demo === undefined) return <p role="status">Loading scenario…</p>;
  return <ScenarioReport demo={demo} />;
}

function ScenarioReport({ demo }: { demo: boolean }) {
  const [scope, setScope] = useReportState("scenarioScope", 0);
  const [editingManual, setEditing] = useReportState("editingScenario", true);
  const [manual, setInputs] = useReportState("scenarioInputs", [emptyScenario, emptyScenario]);
  const inputs = demo ? examples : manual;
  const editing = !demo && editingManual;
  const input = inputs[scope];
  const change = (patch: Partial<Scenario>) =>
    setInputs(old => old.map((s, i) => i === scope ? { ...s, ...patch } : s));
  const result = modelScenario(input);
  const money = (n: number) => n.toLocaleString("en-GB", {
    style: "currency", currency: input.currency, minimumFractionDigits: 0,
    maximumFractionDigits: Math.abs(n) < 0.01 ? 8 : 3,
  });
  const peak = Math.max(0, ...result?.rows.map(row => Math.abs(row.net)) ?? []);
  const period = result ? `${input.days}-day` : "Period";
  const stats = [
    [`${period} cost`, result && money(result.cost)],
    ["Time to break even", result && `${number(result.threshold)} min / person`],
    ["Modelled benefit", result && money(result.benefit)],
    ["Modelled ROI", result && (result.roi === null ? "No cost base" :
      `${result.roi > 0 ? "+" : ""}${result.roi && Math.abs(result.roi) < 0.1 ? number(result.roi) : result.roi.toFixed(1)}%`)],
  ];

  return (
    <section className="space-y-5 text-sm tabular-nums [overflow-wrap:anywhere]" aria-labelledby="value-title">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h1 id="value-title" className="text-2xl font-bold">Value &amp; ROI</h1>
        <ReportLink to="/outcomes">View realised ROI and evidence →</ReportLink>
      </div>
      {demo && <p className="card p-4">Demo mode · Read-only fictional assumptions for Strant Heavy Industries, not measured usage or billing.</p>}
      <p role="status" className="text-base text-slate-700 dark:text-slate-300">
        {result ? `At ${input.minutes} usable minutes per active person over ${input.days} days, modelled capacity ${
          result.net === 0 ? "breaks even" : `${result.net > 0 ? "exceeds cost" : "falls short of cost"} by ${money(Math.abs(result.net))}`
        }.` : "Enter your assumptions to compare the value of usable time with cost."} Actual savings are unknown.
      </p>
      <div className="flex flex-wrap items-center gap-x-6 border-b border-slate-300 dark:border-slate-600" role="group" aria-label="Scenario scope">
        {scopes.map((label, i) => (
          <button key={label} aria-pressed={scope === i} onClick={() => {
            setScope(i);
            if (!demo) setEditing(!modelScenario(inputs[i]));
          }}
            className={`border-b-[3px] py-3 font-semibold ${scope === i ? "border-brand-600 text-brand-700 dark:border-brand-400 dark:text-brand-300" : "border-transparent"}`}>
            {label}
          </button>
        ))}
        <span className={`ml-auto py-2 ${muted}`}>Currency: {input.currency || "Not set"} · {result ? `${period} scenario` : "Manual scenario"}</span>
      </div>
      <div className="card p-5">
        <h2 className="mb-2 text-lg font-bold">Break-even analysis</h2>
        <p className={muted}>Scenario only · No time savings inferred from prompts or credit use.</p>
        <dl className="mt-5 grid gap-y-4 sm:grid-cols-2 xl:grid-cols-4">
          {stats.map(([label, value], i) => (
            <div key={label} className="border-slate-200 pr-3 dark:border-slate-600 sm:even:border-l sm:even:pl-5 xl:[&:nth-child(3)]:border-l xl:[&:nth-child(3)]:pl-5">
              <dt className={muted}>{label}</dt>
              <dd className={`mt-2 text-xl font-bold ${i === 3 && result && result.net > 0 ? "text-teal-700 dark:text-teal-300" : ""}`}>{value ?? "—"}</dd>
            </div>
          ))}
        </dl>
      </div>
      <div className="grid gap-5 xl:grid-cols-[3fr_2fr]">
        <div className="card flex min-w-0 flex-col gap-3 p-5">
          <h2 className="text-lg font-bold">What if the time estimate is wrong?</h2>
          <p className={muted}>Net value after costs {result && `· ${input.currency} per ${input.days} days`}</p>
          {result ? (
            <table className="my-auto w-full table-fixed">
              <caption className="sr-only">Sensitivity to usable minutes per person</caption>
              <thead><tr className={muted}>
                <th className="w-1/4 text-left">Time</th><th aria-label="Zero baseline">0</th><th className="w-1/3 text-right">Net value</th>
              </tr></thead>
              <tbody>
                {result.rows.map(row => (
                  <tr key={row.time} className={row.selected ? "bg-brand-100 font-bold dark:bg-brand-900" : ""}>
                    <th scope="row" className="rounded-l-lg py-4 pl-2 text-left font-medium">
                      {number(row.time)} min{row.selected && <span className="block text-xs">Selected</span>}
                    </th>
                    <td aria-hidden="true" className="relative">
                      <span className="absolute inset-y-0 left-1/2 border-l border-slate-500 dark:border-slate-300" />
                      <span style={{ width: `${peak ? Math.abs(row.net) / peak * 50 : 0}%` }}
                        className={`absolute top-1/2 h-4 -translate-y-1/2 rounded ${row.net < 0 ? "right-1/2 bg-amber-600 dark:bg-amber-400" : "left-1/2 bg-teal-600 dark:bg-teal-400"}`} />
                    </td>
                    <td className="rounded-r-lg pr-2 text-right">{row.net === 0 ? "Break even" : `${row.net > 0 ? "+" : ""}${money(row.net)}`}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          ) : <p className="my-auto py-6">Complete the scenario inputs to see the break-even point and compare shorter and longer time estimates.</p>}
          {result && result.threshold > +input.days * 1440 && <p>Break-even time exceeds the entire period.</p>}
          <div className="rounded-lg bg-brand-50 p-4 dark:bg-brand-900">
            <h3 className="mb-2 font-bold text-brand-800 dark:text-brand-200">Validate the assumption</h3>
            Compare time and rework on matched tasks before counting any financial benefit.
          </div>
        </div>
        <div className="card min-w-0 space-y-3 p-5">
          <h2 className="text-lg font-bold">Scenario inputs</h2>
          <p className={muted}>Use totals for the same group and period. Count each person once. All apps includes Cowork; don’t add the two scenarios.</p>
          <p className={muted}>Include only metered spend outside the licence allocation. Don’t add credit estimates to Azure charges. Enter 0 for known zero costs.</p>
          {editing || !result ? <div id="value-inputs">
            <label className={line}>Currency
              <select required className="input max-w-[45%]" value={input.currency}
                onChange={e => change({ currency: e.target.value })}>
                <option value="">Choose</option>
                {currencies.map(c => <option key={c}>{c}</option>)}
              </select>
            </label>
            {fields.map(([key, label]) => {
              const whole = key === "people" || key === "days";
              return (
                <label key={key} className={line}>{label}
                  <input type="number" required min={whole ? 1 : 0} step={whole ? 1 : "any"}
                    max={key === "minutes" && +input.days > 0 ? +input.days * 1440 : undefined}
                    className="input max-w-[45%] text-right invalid:focus:ring-amber-500"
                    value={input[key]} onChange={e => change({ [key]: e.target.value })} />
                </label>
              );
            })}
          </div> : (
            <dl id="value-inputs">
              {fields.map(([key, label]) => (
                <div key={key} className={line}>
                  <dt>{label}</dt>
                  <dd className="py-2 font-semibold text-brand-700 dark:text-brand-300">
                    {key === "days" || key === "people" || key === "minutes" ? input[key] : money(+input[key])}
                  </dd>
                </div>
              ))}
            </dl>
          )}
          {!result && Object.values(input).every(Boolean) && <p role="alert">Use positive whole days and people, a positive hourly value and non-negative decimal amounts. Minutes must fit the period.</p>}
          {result && <p className="font-bold">{input.people} × {input.minutes} min ÷ 60 × {money(+input.hourly)} ≈ {money(result.benefit)}</p>}
          <p className="font-semibold text-amber-800 dark:text-amber-300">Capacity value, not a cash saving.</p>
          {!demo && <>
          <p className={muted}>Edits apply immediately to this scenario only. No currency conversion or automatic billing inputs.</p>
          <button className="btn-primary w-full" disabled={!result} aria-controls="value-inputs" aria-expanded={editing}
            onClick={() => setEditing(!editing)}>{editing ? "Done editing" : "Edit assumptions"}</button>
          {editing && <button className="btn-secondary w-full" onClick={() => change(emptyScenario)}>Clear assumptions</button>}
          </>}
        </div>
      </div>
    </section>
  );
}
