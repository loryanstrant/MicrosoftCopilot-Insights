import { useState } from "react";
import { api, ApiError } from "../api/client";

interface Result {
  status: string;
  detail: string;
}

/**
 * Explicit demo-data controls. Nothing is ever seeded on deploy or wiped when
 * configuration is saved — loading and clearing are both deliberate actions, so
 * a mistyped credential can never leave someone staring at an empty dashboard.
 */
export default function DemoDataCard() {
  const [busy, setBusy] = useState<"seed" | "clear" | null>(null);
  const [result, setResult] = useState<Result | null>(null);
  const [error, setError] = useState<string | null>(null);

  async function call(kind: "seed" | "clear") {
    const path = kind === "seed" ? "/admin/seed-demo" : "/admin/clear-demo";
    const confirmText =
      kind === "seed"
        ? "Load demo data? This adds fictional Copilot activity and people (replacing any earlier demo data). Real data is left alone."
        : "Clear demo data? This removes the fictional conversations and people. Real data is left alone.";
    if (!window.confirm(confirmText)) return;

    setBusy(kind);
    setError(null);
    setResult(null);
    try {
      setResult(await api<Result>(path, { method: "POST" }));
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Request failed");
    } finally {
      setBusy(null);
    }
  }

  return (
    <div className="card p-6">
      <h3 className="mb-2 text-sm font-semibold text-slate-700 dark:text-slate-200">
        Demo data
      </h3>
      <p className="mb-4 text-sm text-slate-600 dark:text-slate-300">
        Load plausible fictional Copilot activity &mdash; Cowork tasks, Copilot Chat
        and the Copilot panes inside the Office apps &mdash; to explore the dashboards
        before connecting a tenant. Clear it before relying on the numbers, so demo figures
        can&rsquo;t be mistaken for real ones. Demo rows are marked as demo: clearing
        removes only them, and neither action touches your credentials, sign-in
        accounts or real data. The administrator account you sign in with keeps its
        access to the organisation-wide pages after the demo data goes.
      </p>

      <div className="flex flex-wrap gap-3">
        <button
          type="button"
          onClick={() => call("seed")}
          disabled={busy !== null}
          className="btn-secondary"
        >
          {busy === "seed" ? "Loading…" : "Load demo data"}
        </button>
        <button
          type="button"
          onClick={() => call("clear")}
          disabled={busy !== null}
          className="btn-secondary"
        >
          {busy === "clear" ? "Clearing…" : "Clear demo data"}
        </button>
      </div>

      {result && (
        <div className="mt-4 rounded-lg bg-emerald-50 px-3 py-2 text-sm text-emerald-800 dark:bg-emerald-950 dark:text-emerald-300">
          {result.detail}
        </div>
      )}
      {error && (
        <div className="mt-4 rounded-lg bg-red-50 px-3 py-2 text-sm text-red-700 dark:bg-red-950 dark:text-red-300">
          {error}
        </div>
      )}
    </div>
  );
}
