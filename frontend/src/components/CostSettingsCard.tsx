// Settings → Azure cost and credits: which subscriptions hold the Copilot
// billing policies, what counts as Copilot spend, and what a credit costs.
import { useEffect, useState } from "react";
import { api, ApiError } from "../api/client";
import type { AppConfig, AzureCostTest, CostStatus, IngestRunResult } from "../api/types";
import { fmtDate, fmtPrice } from "../lib/format";

type Banner = { kind: "ok" | "info" | "error"; text: string };

function bannerClass(kind: Banner["kind"]): string {
  return kind === "ok"
    ? "bg-emerald-50 text-emerald-800 dark:bg-emerald-900/20 dark:text-emerald-300"
    : kind === "error"
      ? "bg-red-50 text-red-800 dark:bg-red-900/20 dark:text-red-300"
      : "bg-amber-50 text-amber-800 dark:bg-amber-900/20 dark:text-amber-300";
}

const lines = (v: string) => v.split(/[\n,]/).map((s) => s.trim()).filter(Boolean);

export default function CostSettingsCard() {
  const [subs, setSubs] = useState("");
  const [groups, setGroups] = useState("");
  const [meters, setMeters] = useState("copilot");
  const [windowDays, setWindowDays] = useState(10);
  const [price, setPrice] = useState("");
  const [currency, setCurrency] = useState("");
  const [status, setStatus] = useState<CostStatus | null>(null);
  const [busy, setBusy] = useState<"save" | "test" | "run" | null>(null);
  const [note, setNote] = useState<Banner | null>(null);
  const [test, setTest] = useState<AzureCostTest | null>(null);

  function apply(cfg: AppConfig) {
    setSubs((cfg.azure_subscription_ids ?? []).join(", "));
    setGroups((cfg.cost_resource_groups ?? []).join(", "));
    setMeters((cfg.cost_meter_keywords ?? ["copilot"]).join(", "));
    setWindowDays(cfg.cost_window_days ?? 10);
    setPrice(cfg.credit_price != null ? String(cfg.credit_price) : "");
    setCurrency(cfg.cost_currency ?? "");
  }

  async function refresh() {
    try {
      setStatus(await api<CostStatus>("/admin/costs/status"));
    } catch {
      /* status is a nicety */
    }
  }

  useEffect(() => {
    api<AppConfig>("/admin/config").then(apply).catch(() => undefined);
    refresh();
  }, []);

  async function save() {
    setBusy("save");
    setNote(null);
    try {
      const cfg = await api<AppConfig>("/admin/config", {
        method: "PUT",
        body: JSON.stringify({
          azure_subscription_ids: lines(subs),
          cost_resource_groups: lines(groups),
          cost_meter_keywords: lines(meters),
          cost_window_days: windowDays,
          credit_price: price.trim() === "" ? 0 : Number(price),
          cost_currency: currency,
        }),
      });
      apply(cfg);
      await refresh();
      setNote({ kind: "ok", text: "● Saved." });
    } catch (err) {
      setNote({ kind: "error", text: `○ Not saved — ${err instanceof ApiError ? err.message : "try again."}` });
    } finally {
      setBusy(null);
    }
  }

  async function runTest() {
    setBusy("test");
    setTest(null);
    setNote(null);
    try {
      const res = await api<AzureCostTest>("/admin/costs/azure/test", { method: "POST" });
      setTest(res);
      setNote(
        res.ok
          ? { kind: "ok", text: "● Connected — every subscription's cost can be read." }
          : { kind: "error", text: `○ Not connected — ${res.detail ?? "see below."}` },
      );
    } catch (err) {
      setNote({ kind: "error", text: `○ The test couldn't run — ${err instanceof ApiError ? err.message : "try again."}` });
    } finally {
      setBusy(null);
    }
  }

  async function runNow() {
    setBusy("run");
    setNote(null);
    try {
      const res = await api<IngestRunResult>("/admin/costs/azure/run", { method: "POST" });
      setNote({ kind: "info", text: `◐ ${res.detail}` });
    } catch (err) {
      setNote({ kind: "error", text: `○ Not started — ${err instanceof ApiError ? err.message : "try again."}` });
    } finally {
      setBusy(null);
    }
  }

  const p = status?.price;

  return (
    <div className="card space-y-5 p-6">
      <div>
        <h2 className="text-lg font-semibold">Azure cost and credits</h2>
        <p className="mt-1 text-sm text-slate-500 dark:text-slate-400">
          Copilot pay-as-you-go spend lands in the Azure subscription and resource group of each billing
          policy. Grant this app registration <strong>Cost Management Reader</strong> on those subscriptions
          and list them here; spend is then read with every collection. Copilot Credits are read from
          Microsoft directly and need nothing uploaded.
        </p>
      </div>

      <div className="grid gap-5 md:grid-cols-2">
        <label className="block">
          <span className="mb-1 block text-sm font-medium text-slate-700 dark:text-slate-300">Azure subscription IDs</span>
          <textarea
            className="input font-mono text-xs"
            rows={3}
            value={subs}
            onChange={(e) => setSubs(e.target.value)}
            placeholder="00000000-0000-0000-0000-000000000000, …"
          />
          <span className="mt-1 block text-xs text-slate-400">
            The subscriptions your Copilot billing policies charge to. Separate several with commas (or put
            each on its own line).
          </span>
        </label>
        <label className="block">
          <span className="mb-1 block text-sm font-medium text-slate-700 dark:text-slate-300">
            Only these resource groups (optional)
          </span>
          <textarea
            className="input font-mono text-xs"
            rows={3}
            value={groups}
            onChange={(e) => setGroups(e.target.value)}
            placeholder="Blank: every resource group"
          />
          <span className="mt-1 block text-xs text-slate-400">
            Names, separated by commas (or one per line); not case-sensitive. Set this when the subscription
            holds other workloads too.
          </span>
        </label>
        <label className="block">
          <span className="mb-1 block text-sm font-medium text-slate-700 dark:text-slate-300">
            Meter categories that count as Copilot
          </span>
          <input className="input" value={meters} onChange={(e) => setMeters(e.target.value)} />
          <span className="mt-1 block text-xs text-slate-400">
            Words to look for, separated by commas; not case-sensitive. <strong>Test</strong> lists the
            categories it finds.
          </span>
        </label>
        <label className="block">
          <span className="mb-1 block text-sm font-medium text-slate-700 dark:text-slate-300">Days re-read each time</span>
          <input
            type="number"
            min={1}
            max={90}
            className="input w-28"
            value={windowDays}
            onChange={(e) => setWindowDays(Math.max(1, Number(e.target.value) || 10))}
          />
          <span className="mt-1 block text-xs text-slate-400">
            Cost restates as charges settle, so the last few days are read again on every collection.
          </span>
        </label>
        <label className="block">
          <span className="mb-1 block text-sm font-medium text-slate-700 dark:text-slate-300">Price per credit (optional)</span>
          <input
            type="number"
            min={0}
            step="0.0001"
            className="input w-40"
            value={price}
            onChange={(e) => setPrice(e.target.value)}
            placeholder={p?.source === "implied" && p.price ? p.price.toFixed(4) : "e.g. 0.01"}
          />
          <span className="mt-1 block text-xs text-slate-400">
            Blank: worked out from Azure Copilot spend ÷ pay-as-you-go credits for months where both are
            loaded, otherwise Microsoft&rsquo;s pay-as-you-go list price of US$0.01.
          </span>
        </label>
        <label className="block">
          <span className="mb-1 block text-sm font-medium text-slate-700 dark:text-slate-300">Currency (optional)</span>
          <input
            className="input w-28 uppercase"
            maxLength={8}
            value={currency}
            onChange={(e) => setCurrency(e.target.value)}
            placeholder="e.g. AUD"
          />
          <span className="mt-1 block text-xs text-slate-400">Blank: Azure&rsquo;s billing currency.</span>
        </label>
      </div>

      <div className="flex flex-wrap gap-3">
        <button type="button" className="btn-primary" onClick={save} disabled={busy !== null}>
          {busy === "save" ? "Saving…" : "Save"}
        </button>
        <button type="button" className="btn-secondary" onClick={runTest} disabled={busy !== null}>
          {busy === "test" ? "◐ Testing…" : "Test Azure cost"}
        </button>
        <button type="button" className="btn-secondary" onClick={runNow} disabled={busy !== null}>
          {busy === "run" ? "◐ Starting…" : "Read Azure cost now"}
        </button>
      </div>

      {note && (
        <div role="status" className={`rounded-lg px-4 py-3 text-sm ${bannerClass(note.kind)}`}>
          {note.text}
        </div>
      )}

      {test && test.subscriptions.length > 0 && (
        <ul className="space-y-2 text-sm">
          {test.subscriptions.map((s) => (
            <li key={s.subscription_id} className="rounded-lg border border-slate-200 p-3 dark:border-slate-700">
              <div className="font-mono text-xs">{s.subscription_id}</div>
              {s.ok ? (
                <div className="mt-1 text-slate-600 dark:text-slate-300">
                  <span className="text-emerald-700 dark:text-emerald-400">● Readable</span> · {s.rows} rows in the
                  last two days, {s.copilot_rows} counted as Copilot
                  {s.meter_categories && s.meter_categories.length > 0 && (
                    <div className="mt-1 text-xs text-slate-500">Meter categories: {s.meter_categories.join(", ")}</div>
                  )}
                </div>
              ) : (
                <div className="mt-1 text-red-700 dark:text-red-400">○ {s.detail}</div>
              )}
            </li>
          ))}
        </ul>
      )}

      <p className="text-xs text-slate-400 dark:text-slate-500">
        Save first — the test uses the stored settings.{" "}
        {status && status.azure_rows > 0
          ? `Azure cost loaded from ${fmtDate(status.azure_from)} to ${fmtDate(status.azure_to)}.`
          : "No Azure cost loaded yet."}{" "}
        {p?.price
          ? `Money shown at ${fmtPrice(p.price, p.currency)} a credit (${
              p.source === "settings" ? "set here" : p.source === "implied" ? "implied from Azure" : "Microsoft's list price"
            }).`
          : "Credits are shown without money until there's a price."}
      </p>
    </div>
  );
}
