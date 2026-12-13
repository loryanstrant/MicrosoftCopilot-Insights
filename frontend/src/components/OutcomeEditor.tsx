import { useState } from "react";
import { api, ApiError } from "../api/client";

import { reviseCash, reviseMeasurement, type Cash, type Measurement } from "./outcomeEvidence";

type Target = {
  metric: string; scope: string; unit: string; direction: string; goal: string;
  due: string; active: boolean; baseline: Measurement | null; follow_ups: Measurement[];
  interventions: { on: string; action: string; owner: string }[];
};
export type Draft = { id: string; revision: number; target: Target };

export const newDraft: Draft = {
  id: "", revision: 0, target: {
    metric: "", scope: "", unit: "", direction: "higher", goal: "", due: "", active: true,
    baseline: null, follow_ups: [], interventions: [],
  },
};
const blank: Measurement = {
  start: "", end: "", value: "", source_type: "operations", source: "",
  validation: "pending", validated_on: null, validation_reference: null, cash: null,
};
const emptyCash: Cash = {
  benefit: "", actual_cost: "", currency: "", benefit_source: "", cost_source: "",
  benefit_verified: false, cost_verified: false,
};
const grid = "grid gap-3 sm:grid-cols-2 xl:grid-cols-3";
const group = "min-w-0 space-y-3 border-t border-slate-200 pt-3 dark:border-slate-700";

function Field({ label, value, change, type = "text", choices, locked, money }: {
  label: string; value: string | null; change: (v: string) => void; type?: string;
  choices?: string[]; locked?: boolean; money?: boolean;
}) {
  const attrs = { className: "input mt-1 min-w-0 dark:[color-scheme:dark]", required: true,
    value: value ?? "", disabled: locked };
  return <label className="block min-w-0 text-xs font-medium">{label}
    {choices ? <select {...attrs} onChange={e => change(e.target.value)}>
      {!value && <option value="">Choose…</option>}
      {choices.map(v => <option key={v} value={v}>{v.charAt(0).toUpperCase() + v.slice(1)}</option>)}
    </select> : <input {...attrs} type={type} maxLength={100} min={money ? 0 : undefined}
      step={type === "number" ? (money ? "0.01" : "0.0001") : undefined}
      onChange={e => change(e.target.value)} />}
  </label>;
}

function Period({ title, item, change, remove, follow }: {
  title: string; item: Measurement; change: (next: Measurement) => void;
  remove: () => void; follow?: boolean;
}) {
  const cash = item.cash;
  function update(patch: Partial<Measurement>) {
    change({ ...item, ...patch });
  }
  function revise(patch: Partial<Measurement>) {
    change(reviseMeasurement(item, patch));
  }
  function finance(patch: Partial<Cash>) {
    if (cash) update({ cash: reviseCash(cash, patch) });
  }
  return <fieldset className={group}>
    <legend className="pr-2 font-semibold">{title}</legend>
    <div className={grid}>
      <Field label="Period start" type="date" value={item.start} change={start => revise({ start })} />
      <Field label="Period end" type="date" value={item.end} change={end => revise({ end })} />
      <Field label="Measured value" type="number" value={item.value} change={value => revise({ value })} />
      <Field label="Independent source" choices={["operations", "finance", "survey", "audit"]}
        value={item.source_type} change={source_type => revise({ source_type })} />
      <Field label="Source record (private)" value={item.source} change={source => revise({ source })} />
      <Field label="Independent review" choices={["pending", "validated", "rejected"]}
        value={item.validation} change={validation => update({ validation, validated_on: null, validation_reference: null })} />
      {item.validation !== "pending" && <>
        <Field label="Review date" type="date" value={item.validated_on} change={validated_on => update({ validated_on })} />
        <Field label="Review reference (private)" value={item.validation_reference}
          change={validation_reference => update({ validation_reference })} />
      </>}
    </div>
    {follow && <label className="block"><input type="checkbox" checked={!!cash}
      onChange={e => update({ cash: e.target.checked ? emptyCash : null })} /> Record cash evidence for this period and scope</label>}
    {cash && <>
      <div className={grid}>
        <Field label="Currency for both amounts" choices={["AUD","CAD","CHF","EUR","GBP","INR","NZD","SGD","USD","ZAR"]}
          value={cash.currency} change={currency => finance({ currency })} />
        <Field label="Realised cash benefit" type="number" money value={cash.benefit} change={benefit => finance({ benefit })} />
        <Field label="Total actual cost" type="number" money value={cash.actual_cost} change={actual_cost => finance({ actual_cost })} />
        <Field label="Benefit record (private)" value={cash.benefit_source} change={benefit_source => finance({ benefit_source })} />
        <Field label="Cost record (private)" value={cash.cost_source} change={cost_source => finance({ cost_source })} />
      </div>
      <label className="block"><input type="checkbox" checked={cash.benefit_verified}
        onChange={e => update({ cash: { ...cash, benefit_verified: e.target.checked } })} /> Independent records confirm cash realised, not time saved or projected value.</label>
      <label className="block"><input type="checkbox" checked={cash.cost_verified}
        onChange={e => update({ cash: { ...cash, cost_verified: e.target.checked } })} /> Independent records confirm all actual costs for the same scope, period and currency.</label>
    </>}
    <button type="button" className="btn-secondary" onClick={remove}>Remove {title.toLowerCase()}</button>
  </fieldset>;
}

function errorMessage(error: unknown) {
  if (error instanceof ApiError && error.status === 422) {
    try {
      const [issue] = JSON.parse(error.message);
      return `${issue.loc.slice(1).join(" · ") || "Target"}: ${issue.msg.replace(/^Value error, /, "")}`;
    } catch { return "Check all values and measurement periods."; }
  }
  return error instanceof ApiError ? error.message : "Could not save. Check your connection.";
}

export default function OutcomeEditor({ draft, cancel, saved }: {
  draft: Draft; cancel: () => void; saved: () => void;
}) {
  const [target, setTarget] = useState(draft.target);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const locked = !!draft.target.baseline;
  function update(change: Partial<Target>) { setTarget({ ...target, ...change }); }
  async function submit() {
    setBusy(true);
    setError("");
    try {
      const suffix = draft.id ? `/${draft.id}?revision=${draft.revision}` : "";
      await api(`/admin/outcomes${suffix}`, { method: draft.id ? "PUT" : "POST", body: JSON.stringify(target) });
      saved();
    } catch (e) {
      setBusy(false);
      setError(errorMessage(e));
    }
  }
  return <form className="card p-4" autoComplete="off" onSubmit={e => { e.preventDefault(); void submit(); }}>
    <fieldset disabled={busy} className="min-w-0 space-y-4">
      <legend className="font-semibold">{draft.id ? `Edit target · revision ${draft.revision}` : "New target"}</legend>
      <p>Use group-level business measures only. No names, prompts, usage data or estimates. Private references and owner teams are for administrators only. Earlier revisions are retained.</p>
      {locked && <p>Measure, scope, unit and direction are fixed after baseline. Create a new target to change them.</p>}
      <div className={grid}>
        <Field locked={locked} label="Business measure" value={target.metric} change={metric => update({ metric })} />
        <Field locked={locked} label="Scope or group" value={target.scope} change={scope => update({ scope })} />
        <Field locked={locked} label="Unit" value={target.unit} change={unit => update({ unit })} />
        <Field locked={locked} label="Better direction" choices={["higher", "lower"]} value={target.direction} change={direction => update({ direction })} />
        <Field label="Target value" type="number" value={target.goal} change={goal => update({ goal })} />
        <Field label="Due date" type="date" value={target.due} change={due => update({ due })} />
      </div>
      <label className="block"><input type="checkbox" checked={target.active} onChange={e => update({ active: e.target.checked })} /> Active target</label>
      {target.interventions.map((action, i) => {
        function revise(patch: Partial<typeof action>) {
          update({ interventions: target.interventions.map((v, j) => i === j ? { ...action, ...patch } : v) });
        }
        return <fieldset className={group} key={i}>
          <legend className="pr-2 font-semibold">Intervention {i + 1}</legend>
          <div className={grid}>
            <Field label="Action" value={action.action} change={action => revise({ action })} />
            <Field label="Start date" type="date" value={action.on} change={on => revise({ on })} />
            <Field label="Owner team (private)" value={action.owner} change={owner => revise({ owner })} />
          </div>
          <button type="button" className="btn-secondary" onClick={() => update({
            interventions: target.interventions.filter((_, j) => i !== j),
          })}>Remove intervention {i + 1}</button>
        </fieldset>;
      })}
      <button type="button" className="btn-secondary" onClick={() => update({
        interventions: [...target.interventions, { on: "", owner: "", action: "" }],
      })}>Add intervention</button>
      <p>Use comparable, non-overlapping periods. Baseline comes before interventions. Changes to measurements reset verification.</p>
      {target.baseline ? <>
        <Period title="Baseline" item={target.baseline} change={baseline => update({ baseline })}
          remove={() => target.follow_ups.length ? setError("Remove follow-ups before removing the baseline.") : update({ baseline: null })} />
        {target.follow_ups.map((item, i) => <Period key={i} title={`Follow-up ${i + 1}`} item={item} follow
          change={next => update({ follow_ups: target.follow_ups.map((v, j) => i === j ? next : v) })}
          remove={() => update({ follow_ups: target.follow_ups.filter((_, j) => i !== j) })} />)}
        <button type="button" className="btn-secondary" onClick={() => update({
          follow_ups: [...target.follow_ups, blank],
        })}>Add follow-up</button>
      </> : <button type="button" className="btn-secondary" onClick={() => update({ baseline: blank })}>Add baseline</button>}
      {error && <p role="alert" className="text-red-700 dark:text-red-300">{error}</p>}
      <div className="flex flex-wrap gap-2">
        <button className="btn-primary" type="submit">{busy ? "Saving…" : "Save target"}</button>
        <button className="btn-secondary" type="button" onClick={cancel}>Cancel</button>
      </div>
    </fieldset>
  </form>;
}
