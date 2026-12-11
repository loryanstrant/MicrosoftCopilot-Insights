// Admin overview → Credit permissions: the five Microsoft Graph permissions the
// credit figures are read with, each checked by using it
// (docs/specs/phase-8-cost-and-value.md → 8d.6).
//
// The five rows are listed from the constant below rather than from the
// response, so the page names all five whether or not anybody presses the
// button — which is what the spec's verification step reads. A result is matched
// onto its row by name.
import { useRef, useState } from "react";
import { api, ApiError } from "../api/client";
import type { PermissionCheckOut, PermissionRow, PermissionState } from "../api/types";

/** Microsoft's own spelling, which is what gets printed: four of the five carry
 *  a hyphen, and the dotted spellings are permissions that do not exist. Kept in
 *  the same order as `worker.permissions.PERMISSIONS` and the setup script. */
const PERMISSIONS: { name: string; purpose: string }[] = [
  { name: "CopilotCostManagement.Read.All", purpose: "The tenant credit balance" },
  {
    name: "CopilotCostManagement-Reports.Read.All",
    purpose: "The monthly funding report and the usage reports",
  },
  {
    name: "CopilotCostManagement-Policy.Read.All",
    purpose: "Spending policies and their caps",
  },
  {
    name: "CopilotCostManagement-Assignment.Read.All",
    purpose: "Which groups a spending policy applies to",
  },
  { name: "GroupMember.Read.All", purpose: "The members of those policy groups" },
];

/** Shape plus word, never colour alone — the reader is colour-blind
 *  (dev-standards standards/ux.md). The same marks the rest of the app uses. */
const STATE: Record<PermissionState, { mark: string; word: string; tone: string }> = {
  granted: { mark: "●", word: "Granted", tone: "text-emerald-700 dark:text-emerald-400" },
  missing: { mark: "○", word: "Not granted", tone: "text-red-700 dark:text-red-400" },
  unknown: { mark: "◐", word: "Could not check", tone: "text-amber-700 dark:text-amber-400" },
};

export default function CreditPermissionsCard() {
  const [checking, setChecking] = useState(false);
  const [result, setResult] = useState<PermissionCheckOut | null>(null);
  const [error, setError] = useState<string | null>(null);
  // Matched by name, because the row order on screen is this file's and not the
  // response's.
  const byName = useRef<Record<string, PermissionRow>>({});

  async function onCheck() {
    setChecking(true);
    setError(null);
    setResult(null);
    byName.current = {};
    try {
      const res = await api<PermissionCheckOut>("/admin/test-permissions", { method: "POST" });
      const map: Record<string, PermissionRow> = {};
      for (const row of res.permissions) map[row.name] = row;
      byName.current = map;
      setResult(res);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "the check couldn't run. Try again.");
    } finally {
      setChecking(false);
    }
  }

  return (
    <div className="card p-6">
      <h3 className="text-sm font-semibold text-slate-700 dark:text-slate-200">
        Credit permissions
      </h3>
      <p className="mt-2 text-sm text-slate-500 dark:text-slate-400">
        Copilot Credits are read from Microsoft, and these are the permissions that takes. The
        app can&rsquo;t read its own permissions back, so the check asks Microsoft for one thing
        per permission and reports what came back. A permission that answered is granted, even
        if there was nothing to find.
      </p>

      <ul className="mt-4">
        {PERMISSIONS.map((p) => {
          const row = result ? byName.current[p.name] : undefined;
          const st = row ? STATE[row.state] : null;
          return (
            <li
              key={p.name}
              className="flex items-start justify-between gap-6 border-b border-slate-100 py-2.5 last:border-0 dark:border-slate-700"
            >
              <div className="min-w-0">
                <div className="font-mono text-xs text-slate-800 dark:text-slate-100">
                  {p.name}
                </div>
                <div className="mt-0.5 text-xs text-slate-500 dark:text-slate-400">
                  {p.purpose}
                </div>
                {row?.detail && (
                  <div className="mt-1 text-xs text-slate-600 dark:text-slate-300">
                    {row.detail}
                  </div>
                )}
              </div>
              <div
                className={`shrink-0 whitespace-nowrap text-xs ${
                  st ? st.tone : "text-slate-400 dark:text-slate-500"
                }`}
              >
                {checking ? (
                  <>
                    <span aria-hidden>◐</span> Checking
                  </>
                ) : st ? (
                  <>
                    <span aria-hidden>{st.mark}</span> {st.word}
                  </>
                ) : (
                  "Not checked yet"
                )}
              </div>
            </li>
          );
        })}
      </ul>

      <div className="mt-4 flex items-center gap-3">
        <button type="button" onClick={onCheck} disabled={checking} className="btn-secondary">
          {checking ? "◐ Checking…" : "Check permissions"}
        </button>
      </div>

      {error && (
        <p className="mt-3 rounded-lg bg-red-50 px-3 py-2 text-sm text-red-800 dark:bg-red-900/20 dark:text-red-300">
          ○ The check couldn&rsquo;t run &mdash; {error}
        </p>
      )}

      {result && (
        <p
          role="status"
          className={`mt-3 rounded-lg px-3 py-2 text-sm ${
            result.ok
              ? "bg-emerald-50 text-emerald-800 dark:bg-emerald-900/20 dark:text-emerald-300"
              : "bg-amber-50 text-amber-800 dark:bg-amber-900/20 dark:text-amber-300"
          }`}
        >
          {result.ok
            ? "● All five permissions answered. Credit collection has what it needs."
            : `◐ ${result.detail ?? "Not all five answered — each row above says what came back."}`}
        </p>
      )}
    </div>
  );
}
