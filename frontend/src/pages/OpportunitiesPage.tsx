import { copilotAppName } from "../lib/copilotApps";
// Use cases several people do separately, and how each could be delivered once.
import { useEffect, useState } from "react";
import { api, ApiError } from "../api/client";
import type { Decision, OpportunitiesReport, Route } from "../api/types";
import { useAuth } from "../auth/AuthContext";
import KpiCard from "../components/KpiCard";
import SourceNote from "../components/SourceNote";
import {
  DECISION,
  LEVEL_LABEL,
  ROUTE,
  RouteTag,
  SOURCE_LABEL,
  TrendTag,
  label,
} from "../lib/analysis";
import { fmtCreditsMoney, fmtDate } from "../lib/format";
import { useCreditPrice } from "../lib/useCreditPrice";
import { unavailableNote } from "../lib/promptsOnly";
import { useReportState } from "../filters/FiltersContext";
import { ReportNavigation } from "../filters/ReportNavigation";

type Item = OpportunitiesReport["items"][number];

const ROUTE_ORDER: Route[] = [
  "cowork_skill",
  "copilot_studio_agent",
  "power_automate",
  "existing_feature",
  "foundry_agent",
  "leave_as_is",
];

function Evidence({ item }: { item: Item }) {
  const price = useCreditPrice();
  const parts = [
    `${item.people} people`,
    item.departments.length ? `${item.departments.length} department${item.departments.length === 1 ? "" : "s"}` : null,
    (item.apps ?? []).length ? `in ${(item.apps ?? []).map(copilotAppName).join(", ")}` : null,
    item.typed ? `${item.typed} typed task${item.typed === 1 ? "" : "s"}` : null,
    // Whether anybody hands this work over, said in words: it is what the
    // suggested route on the right rests on. Nobody delegating it means a
    // shared Cowork skill would answer a question nobody asked.
    (item.cowork_tasks ?? 0) > 0
      ? `${item.cowork_tasks.toLocaleString()} handed over to Cowork`
      : "○ nobody hands it over",
    item.scheduled_runs
      ? `${item.scheduled_runs.toLocaleString()} scheduled run${item.scheduled_runs === 1 ? "" : "s"}`
      : null,
    item.sources.length ? `looks in ${item.sources.map((s) => label(SOURCE_LABEL, s)).join(", ")}` : null,
    item.credits_per_month != null ? `≈ ${fmtCreditsMoney(item.credits_per_month, price)} a month` : null,
  ].filter(Boolean);
  return <p className="text-xs text-slate-500 dark:text-slate-400">{parts.join(" · ")}</p>;
}

function DecisionControl({ item, onSaved }: { item: Item; onSaved: () => void }) {
  const current = item.opportunity?.decision ?? "open";
  const [decision, setDecision] = useState<Decision>(current);
  const [note, setNote] = useState(item.opportunity?.decision_note ?? "");
  const [busy, setBusy] = useState(false);
  const [result, setResult] = useState<string | null>(null);
  async function save() {
    setBusy(true);
    setResult(null);
    try {
      await api(`/admin/opportunities/${encodeURIComponent(item.use_case_id)}/decision`, {
        method: "PUT",
        body: JSON.stringify({ decision, note }),
      });
      setResult("● Saved.");
      onSaved();
    } catch (err) {
      setResult(`○ Not saved — ${err instanceof ApiError ? err.message : "try again."}`);
    } finally {
      setBusy(false);
    }
  }
  return (
    <div className="flex flex-wrap items-center gap-2 border-t border-slate-100 pt-3 dark:border-slate-700">
      <label className="text-xs font-medium muted" htmlFor={`d-${item.use_case_id}`}>
        Decision
      </label>
      <select
        id={`d-${item.use_case_id}`}
        className="input w-40 py-1 text-sm"
        value={decision}
        onChange={(e) => setDecision(e.target.value as Decision)}
      >
        {(Object.keys(DECISION) as Decision[]).map((d) => (
          <option key={d} value={d}>
            {DECISION[d].word}
          </option>
        ))}
      </select>
      <input
        className="input min-w-[12rem] flex-1 py-1 text-sm"
        placeholder="Note (optional) — owner, next step, why not"
        value={note}
        onChange={(e) => setNote(e.target.value)}
        aria-label="Decision note"
      />
      <button type="button" className="btn-secondary py-1" onClick={save} disabled={busy}>
        {busy ? "◐ Saving…" : "Save"}
      </button>
      {result && <span role="status" className="text-xs muted">{result}</span>}
    </div>
  );
}

function OpportunityCard({ item, isAdmin, onSaved }: { item: Item; isAdmin: boolean; onSaved: () => void }) {
  const o = item.opportunity;
  const assessed = o?.status === "ok" && o.route;
  return (
    <li className="card space-y-3 break-words p-4 sm:p-5">
      <div className="flex flex-wrap items-start justify-between gap-3">
        <div className="min-w-0">
          <div className="text-xs font-semibold uppercase tracking-wide text-slate-400">{item.name}</div>
          <h3 className="mt-0.5 text-base font-semibold text-slate-900 dark:text-slate-100">
            {assessed ? o.headline || item.name : item.name}
          </h3>
          <Evidence item={item} />
        </div>
        <div className="flex shrink-0 flex-col items-end gap-1 text-xs">
          {assessed && <RouteTag route={o.route} />}
          <TrendTag trend={item.trend} />
          {o && o.decision !== "open" && (
            <span className="text-slate-600 dark:text-slate-300">
              {DECISION[o.decision].mark} {DECISION[o.decision].word}
            </span>
          )}
        </div>
      </div>

      {!assessed && (
        <p className="text-sm text-slate-500 dark:text-slate-400">
          <span aria-hidden>◐ </span>
          {o?.status === "failed"
            ? "The last assessment failed; the next run tries again."
            : "Not assessed yet — a recommendation follows the next collection, or use Reassess in Settings."}
        </p>
      )}

      {assessed && (
        <div className="space-y-3 text-sm text-slate-700 dark:text-slate-200">
          <p>{o.proposal}</p>
          <div className="grid gap-3 md:grid-cols-2">
            <div className="rounded-lg bg-slate-50 p-3 dark:bg-slate-900/40">
              <div className="text-xs font-semibold text-slate-500">Why this route</div>
              <p className="mt-1">{o.route_reason}</p>
              {o.existing_feature && (
                <p className="mt-1">
                  <span className="font-medium">Feature:</span> {o.existing_feature}
                </p>
              )}
            </div>
            <div className="rounded-lg bg-slate-50 p-3 dark:bg-slate-900/40">
              <div className="text-xs font-semibold text-slate-500">Built once · stays personal</div>
              <p className="mt-1">{o.shared_part}</p>
              {o.personal_part && o.personal_part.toLowerCase() !== "none" && (
                <p className="mt-1 text-slate-500 dark:text-slate-400">Per person: {o.personal_part}</p>
              )}
            </div>
          </div>
          {o.benefit && (
            <p>
              <span className="font-medium">Benefit:</span> {o.benefit}
            </p>
          )}
          <p className="text-xs text-slate-500 dark:text-slate-400">
            Effort {o.effort ? LEVEL_LABEL[o.effort].toLowerCase() : "not assessed"} · confidence{" "}
            {o.confidence ? LEVEL_LABEL[o.confidence].toLowerCase() : "not assessed"}
            {o.alternative_route && (
              <>
                {" "}· next best: {ROUTE[o.alternative_route].label}
                {o.alternative_reason ? ` — ${o.alternative_reason}` : ""}
              </>
            )}
          </p>
          {o.decision_note && (
            <p className="text-xs text-slate-500 dark:text-slate-400">
              Note: {o.decision_note}
              {o.decided_by ? ` — ${o.decided_by}, ${fmtDate(o.decided_at)}` : ""}
            </p>
          )}
          {item.below_threshold && (
            <p className="text-xs text-slate-400">
              Below today&rsquo;s threshold, kept because a decision was recorded.
            </p>
          )}
        </div>
      )}

      {isAdmin && <DecisionControl item={item} onSaved={onSaved} />}
    </li>
  );
}

export default function OpportunitiesPage() {
  const { user } = useAuth();
  const isAdmin = user?.role === "admin";
  const [result, setResult] = useState<{ dismissed: boolean; data: OpportunitiesReport | null }>();
  const [showDismissed, setShowDismissed] = useReportState("dismissed", false);
  const [reload, setReload] = useState(0);
  const report = result?.dismissed === showDismissed ? result.data : undefined;

  useEffect(() => {
    let active = true;
    (async () => {
      try {
        const r = await api<OpportunitiesReport>(
          `/metrics/opportunities${showDismissed ? "?include_dismissed=true" : ""}`,
        );
        if (active) setResult({ dismissed: showDismissed, data: r });
      } catch {
        if (active) setResult({ dismissed: showDismissed, data: null });
      }
    })();
    return () => {
      active = false;
    };
  }, [showDismissed, reload]);

  const items = report?.items ?? [];
  const assessed = items.filter((i) => i.opportunity?.status === "ok" && i.opportunity.route).length;
  // The preview note belongs beside a credit figure, and the only credit figure
  // on this page is the monthly estimate on a card's evidence line. A page of
  // opportunities with no credits matched to them yet has nothing to caveat.
  const showsCredits = items.some((i) => i.credits_per_month != null);
  // Likewise, the empty-run share shown in each card's evidence line used to
  // come from here, and only matters to caveat when some item has scheduled
  // runs to begin with.
  const showsScheduledRuns = items.some((i) => i.scheduled_runs > 0);

  return (
    <div className="space-y-8">
      <div>
        <h1 className="text-2xl font-bold">Opportunities</h1>
        <p className="mt-1 max-w-3xl text-sm text-slate-500 dark:text-slate-400">
          Work several people do separately in any Copilot app, and how it could be delivered once —
          a shared Cowork skill, a Copilot Studio agent, a Foundry agent, a Power Automate flow, or a
          feature you already have. Work nobody hands over to Cowork counts too, and says so on the
          card, because a shared brief is no answer for a question people only ever type. Across the
          whole organisation; the filters on other pages don&rsquo;t apply.
        </p>
      </div>

      <ReportNavigation />
      {report === undefined && <p role="status" className="muted text-sm">Loading opportunities…</p>}
      {report === null && <div role="alert" className="card flex flex-wrap items-center gap-3 p-4 text-sm">
        Opportunities could not be loaded.
        <button type="button" className="btn-secondary" onClick={() => { setResult(undefined); setReload(n => n + 1); }}>Try again</button>
      </div>}
      {report && items.length > 0 && (
        <div className="grid gap-5 sm:grid-cols-2 lg:grid-cols-4">
          <KpiCard
            label="Opportunities" info="Use cases done separately by at least the number of people set in Settings. Test activity is left out."
            value={items.length.toLocaleString()}
            hint={showDismissed ? "Includes dismissed decisions" : "Excludes dismissed decisions"}
          />
          <KpiCard
            label="Assessed" info="Opportunities Azure OpenAI has recommended a route for. New ones are assessed on the next run."
            value={assessed.toLocaleString()}
            hint={assessed < items.length ? `◐ ${items.length - assessed} waiting for the next run` : "Each has a recommended route"}
          />
          <KpiCard
            label="Planned or considering" info="Opportunities someone has marked as planned or under consideration."
            value={items
              .filter((i) => ["planned", "considering"].includes(i.opportunity?.decision ?? ""))
              .length.toLocaleString()}
            hint={report.dismissed ? `${report.dismissed} dismissed` : "Decisions recorded by administrators"}
          />
          <KpiCard
            label="Most suggested route" info="The way of delivering the work once that Azure OpenAI suggests most often: a shared skill, a Copilot Studio agent, a Foundry agent, a Power Automate flow or an existing feature."
            value={(() => {
              const top = ROUTE_ORDER.filter((r) => report.routes[r]).sort(
                (a, b) => (report.routes[b] ?? 0) - (report.routes[a] ?? 0),
              )[0];
              return top ? ROUTE[top].short : "—";
            })()}
            hint={
              ROUTE_ORDER.filter((r) => report.routes[r])
                .map((r) => `${ROUTE[r].short} ${report.routes[r]}`)
                .join(" · ") || "No recommendations yet"
            }
          />
        </div>
      )}

      <div className="flex flex-wrap items-center justify-between gap-3">
        <label className="flex items-center gap-2 text-sm text-slate-600 dark:text-slate-300">
          <input type="checkbox" checked={showDismissed} onChange={(e) => setShowDismissed(e.target.checked)} />
          Show dismissed
        </label>
        {report && (
          <span className="text-xs text-slate-400">
            The threshold ({report.min_people} people) is set in Settings → How your organisation works.
          </span>
        )}
      </div>

      {report && items.length === 0 && (
        <div className="card p-10 text-center">
          <h2 className="mb-2 text-lg font-semibold text-slate-800 dark:text-slate-100">No opportunities to show</h2>
          <p className="mx-auto max-w-lg text-sm text-slate-500 dark:text-slate-400">
            {!showDismissed && report.dismissed > 0
              ? `Select “Show dismissed” to review ${report.dismissed} dismissed decisions.`
              : `New opportunities need at least ${report.min_people} people doing the same kind of work. Check back after more use cases are assessed.`}
          </p>
        </div>
      )}

      {showsCredits && (
        <SourceNote tone="preview" className="max-w-3xl">
          Credit figures come from Microsoft&rsquo;s Copilot cost management API, which is a preview
          release. Microsoft can change it without notice, and what it reports can change with it.
        </SourceNote>
      )}

      {showsScheduledRuns && (
        <p className="max-w-3xl text-xs text-slate-500 dark:text-slate-400">{unavailableNote("Empty-run shares")}</p>
      )}

      <ul className="space-y-4">
        {items.map((item) => (
          <OpportunityCard key={item.use_case_id} item={item} isAdmin={isAdmin} onSaved={() => setReload((n) => n + 1)} />
        ))}
      </ul>
    </div>
  );
}
