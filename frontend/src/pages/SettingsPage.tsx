import { useEffect, useState, type FormEvent } from "react";
import AccessCard from "../components/AccessCard";
import BrandingCard from "../components/BrandingCard";
import CostSettingsCard from "../components/CostSettingsCard";
import { Link } from "react-router-dom";
import { api, ApiError } from "../api/client";
import { useAuth } from "../auth/AuthContext";
import SetupWizard from "../components/SetupWizard";
import DemoDataCard from "../components/DemoDataCard";
import NextScheduledRefresh from "../components/NextScheduledRefresh";
import { END_HOURS, START_HOURS, fmtHour } from "../lib/workingHours";
import type {
  AppConfig,
  AnalysisProgress,
  CopilotSku,
  IngestRunResult,
  StatusResult,
  TestAoaiResult,
  TestConnectionResult,
} from "../api/types";

const DEFAULT_DEPLOYMENT = "gpt-5.4-mini";

const SCHEDULE_OPTIONS = [
  { hours: 24, label: "Once a day" },
  { hours: 12, label: "Every 12 hours" },
  { hours: 6, label: "Every 6 hours" },
  { hours: 3, label: "Every 3 hours" },
  { hours: 1, label: "Every hour" },
];

interface Banner {
  kind: "ok" | "error" | "info";
  text: string;
}

function bannerClass(kind: Banner["kind"]): string {
  return {
    ok: "bg-green-50 text-green-700 dark:bg-green-900/20 dark:text-green-400",
    error: "bg-red-50 text-red-700 dark:bg-red-900/20 dark:text-red-400",
    info: "bg-brand-50 text-brand-700 dark:bg-brand-900/20 dark:text-brand-400",
  }[kind];
}

export default function SettingsPage() {
  const { setSavedTimeZone } = useAuth();
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [testing, setTesting] = useState(false);
  const [testingAoai, setTestingAoai] = useState(false);
  // Shown beside the button, not in the page banner: the banner sits at the
  // top of a long page, so a result posted there was off-screen and the test
  // looked as if it had done nothing.
  const [aoaiResult, setAoaiResult] = useState<Banner | null>(null);
  const [ingesting, setIngesting] = useState(false);
  const [refreshingUsers, setRefreshingUsers] = useState(false);
  const [banner, setBanner] = useState<Banner | null>(null);
  const [test, setTest] = useState<TestConnectionResult | null>(null);
  const [status, setStatus] = useState<StatusResult | null>(null);

  // Microsoft Graph
  const [tenantId, setTenantId] = useState("");
  const [clientId, setClientId] = useState("");
  const [clientSecret, setClientSecret] = useState("");
  const [hasSecret, setHasSecret] = useState(false);
  const [skuIds, setSkuIds] = useState("");
  const [scheduleHours, setScheduleHours] = useState(24);
  const [scheduleRevision, setScheduleRevision] = useState(0);
  // Beside the Graph card's own Save, like the Azure OpenAI test: the page
  // banner is at the top of a very long page, so somebody who has just filled
  // in a tenant and client ID cannot see it from down here.
  const [graphNote, setGraphNote] = useState<Banner | null>(null);
  // The five access groups live on their own card now — see AccessCard.
  const [redirectUri, setRedirectUri] = useState("");

  // Azure OpenAI
  const [aoaiEndpoint, setAoaiEndpoint] = useState("");
  const [aoaiDeployment, setAoaiDeployment] = useState("");
  const [aoaiKey, setAoaiKey] = useState("");
  const [hasAoaiKey, setHasAoaiKey] = useState(false);
  const [analysisMode, setAnalysisMode] = useState<"merged" | "split">("merged");
  // How much gets sent to be judged. Collection is unaffected by all three.
  const [analysisScope, setAnalysisScope] = useState<"everything" | "sample">("everything");
  const [samplePerWeek, setSamplePerWeek] = useState(10);
  // Empty string, not 0: blank means "analyse every day that was collected",
  // which is a different answer from any number of days.
  const [analysisBackfillDays, setAnalysisBackfillDays] = useState("");
  // Not editable here — shown as the ceiling for the field above, because the
  // API clamps the analysis span to the collection span.
  const [backfillDays, setBackfillDays] = useState(30);

  // How the organisation works (schedule and wastage analysis)
  const [timeZone, setTimeZone] = useState("UTC");
  const [workStart, setWorkStart] = useState(8);
  const [workEnd, setWorkEnd] = useState(18);
  const [workDays, setWorkDays] = useState<number[]>([0, 1, 2, 3, 4]);
  const [waitMinutes, setWaitMinutes] = useState(10);
  const [exclusions, setExclusions] = useState("");
  const [minPeople, setMinPeople] = useState(3);
  const [execUseCaseMin, setExecUseCaseMin] = useState(5);
  // Beside the Save button that produced it, like the Azure OpenAI test.
  const [analysisNote, setAnalysisNote] = useState<Banner | null>(null);
  const [aoaiConfigured, setAoaiConfigured] = useState(false);
  const [analysing, setAnalysing] = useState(false);
  const [analysisRun, setAnalysisRun] = useState<Banner | null>(null);
  const [insightBusy, setInsightBusy] = useState(false);
  const [insightNote, setInsightNote] = useState<Banner | null>(null);

  function applyConfig(cfg: AppConfig) {
    setTenantId(cfg.tenant_id ?? "");
    setClientId(cfg.client_id ?? "");
    setHasSecret(cfg.has_client_secret);
    setSkuIds((cfg.copilot_sku_ids ?? []).join(", "));
    setScheduleHours(cfg.schedule_interval_hours ?? 24);
    setAoaiEndpoint(cfg.aoai_endpoint ?? "");
    setAoaiDeployment(cfg.aoai_deployment ?? "");
    setHasAoaiKey(cfg.has_aoai_key);
    setAoaiConfigured(cfg.aoai_configured);
    setAnalysisMode(cfg.analysis_mode ?? "merged");
    setAnalysisScope(cfg.analysis_scope ?? "everything");
    setSamplePerWeek(cfg.analysis_sample_per_week ?? 10);
    setAnalysisBackfillDays(
      cfg.analysis_backfill_days == null ? "" : String(cfg.analysis_backfill_days),
    );
    setBackfillDays(cfg.backfill_days ?? 30);
    setTimeZone(cfg.time_zone ?? "UTC");
    setWorkStart(cfg.work_start_hour ?? 8);
    setWorkEnd(cfg.work_end_hour ?? 18);
    setWorkDays(cfg.work_days ?? [0, 1, 2, 3, 4]);
    setWaitMinutes(cfg.waiting_threshold_minutes ?? 10);
    setExclusions((cfg.exclusion_phrases ?? []).join("\n"));
    setMinPeople(cfg.opportunity_min_people ?? 3);
    setExecUseCaseMin(cfg.exec_use_case_min_people ?? 5);
  }

  async function refreshStatus() {
    try {
      setStatus(await api<StatusResult>("/admin/status"));
    } catch {
      /* ignore transient status errors */
    }
  }

  useEffect(() => {
    (async () => {
      try {
        applyConfig(await api<AppConfig>("/admin/config"));
        await refreshStatus();
        try {
          const auth = await api<{ redirect_uri: string }>("/auth/config");
          setRedirectUri(auth.redirect_uri);
        } catch {
          /* non-fatal: the sign-in card just won't show a URI to copy */
        }
      } catch (err) {
        setBanner({
          kind: "error",
          text: err instanceof ApiError ? err.message : "Failed to load settings",
        });
      } finally {
        setLoading(false);
      }
    })();
  }, []);

  async function onSave(e: FormEvent) {
    e.preventDefault();
    setSaving(true);
    setBanner(null);
    try {
      const payload: Record<string, unknown> = {
        tenant_id: tenantId,
        client_id: clientId,
        copilot_sku_ids: skuIds.split(",").map((s) => s.trim()).filter(Boolean),
        schedule_interval_hours: scheduleHours,
        // The access groups and the minimum group size are saved by their own
        // card; leaving them out keeps this Save from writing back a stale copy.
        exec_use_case_min_people: execUseCaseMin,
        aoai_endpoint: aoaiEndpoint,
        aoai_deployment: aoaiDeployment,
        analysis_mode: analysisMode,
        analysis_scope: analysisScope,
        analysis_sample_per_week: samplePerWeek,
        // 0 is how the API is told "clear it — analyse everything collected".
        analysis_backfill_days: analysisBackfillDays.trim() === "" ? 0 : Number(analysisBackfillDays),
        time_zone: timeZone,
        work_start_hour: workStart,
        work_end_hour: workEnd,
        work_days: workDays,
        waiting_threshold_minutes: waitMinutes,
        exclusion_phrases: exclusions.split("\n").map((s) => s.trim()).filter(Boolean),
        opportunity_min_people: minPeople,
      };
      if (clientSecret) payload.client_secret = clientSecret;
      if (aoaiKey) payload.aoai_key = aoaiKey;
      const cfg = await api<AppConfig>("/admin/config", {
        method: "PUT",
        body: JSON.stringify(payload),
      });
      applyConfig(cfg);
      setSavedTimeZone(cfg.time_zone);
      setScheduleRevision((revision) => revision + 1);
      setClientSecret("");
      setAoaiKey("");
      setBanner({ kind: "ok", text: "Settings saved." });
      setGraphNote({
        kind: "ok",
        text: "● Saved. Test connection now uses what you just entered.",
      });
      setAnalysisNote({
        kind: "ok",
        text: "● Saved. If anything here changed, schedules and wastage are recalculated in the background — refresh those pages in a few seconds.",
      });
      await refreshStatus();
    } catch (err) {
      const text = err instanceof ApiError ? err.message : "Save failed";
      setBanner({ kind: "error", text });
      setGraphNote({ kind: "error", text: `○ Not saved — ${text}` });
      setAnalysisNote({ kind: "error", text: `○ Not saved — ${text}` });
    } finally {
      setSaving(false);
    }
  }

  async function onTest() {
    setTesting(true);
    setTest(null);
    setBanner(null);
    try {
      const result = await api<TestConnectionResult>("/admin/test-connection", {
        method: "POST",
      });
      setTest(result);
      setBanner(
        result.ok
          ? { kind: "ok", text: "Connection successful." }
          : { kind: "error", text: result.detail ?? "Connection failed." },
      );
    } catch (err) {
      setBanner({
        kind: "error",
        text: err instanceof ApiError ? err.message : "Test failed",
      });
    } finally {
      setTesting(false);
    }
  }

  async function onTestAoai() {
    setTestingAoai(true);
    setAoaiResult(null);
    try {
      const result = await api<TestAoaiResult>("/admin/test-aoai", { method: "POST" });
      setAoaiResult(
        result.ok
          ? { kind: "ok", text: `● Connected — ${result.detail ?? "Azure OpenAI reachable."}` }
          : { kind: "error", text: `○ Not connected — ${result.detail ?? "Azure OpenAI test failed."}` },
      );
    } catch (err) {
      setAoaiResult({
        kind: "error",
        text: `○ Not connected — ${err instanceof ApiError ? err.message : "the test could not run."}`,
      });
    } finally {
      setTestingAoai(false);
    }
  }

  async function onInsightAction(path: string) {
    setInsightBusy(true);
    setInsightNote({ kind: "info", text: "◐ Starting…" });
    try {
      const res = await api<IngestRunResult>(path, { method: "POST" });
      setInsightNote({
        kind: "info",
        text: `${res.status === "already_running" ? "◐" : "●"} ${res.detail}${
          res.status === "already_running" ? "" : " Run history shows the result."
        }`,
      });
    } catch (err) {
      setInsightNote({
        kind: "error",
        text: `○ Not started — ${err instanceof ApiError ? err.message : "try again."}`,
      });
    } finally {
      setInsightBusy(false);
    }
  }

  async function onRunAnalysis(force: boolean) {
    setAnalysing(true);
    setAnalysisRun({ kind: "info", text: "◐ Starting…" });
    try {
      const res = await api<IngestRunResult>(`/admin/analysis/run${force ? "?force=true" : ""}`, {
        method: "POST",
      });
      if (res.status === "already_running") {
        setAnalysisRun({ kind: "info", text: `◐ ${res.detail}` });
      }
      // Follow the run to its end so the result shows here, not only in Run history.
      const since = Date.now() - 5000;
      for (let i = 0; i < 600; i += 1) {
        await new Promise((r) => setTimeout(r, 2000));
        const p = await api<AnalysisProgress>("/admin/analysis/progress");
        const fresh = p.started_at != null && Date.parse(p.started_at) >= since;
        if (p.status === "running" || (!fresh && res.status !== "already_running" && i < 10)) {
          if (!fresh && p.status !== "running") continue;
          setAnalysisRun({
            kind: "info",
            text: `◐ Analysing… ${p.done + p.failed} of ${p.total}${p.skipped ? ` · ${p.skipped} unchanged` : ""}`,
          });
          continue;
        }
        const skipped = p.skipped ? ` · ${p.skipped} unchanged, skipped` : "";
        setAnalysisRun(
          p.status === "failed"
            ? { kind: "error", text: `○ Analysis failed — ${p.detail ?? "see Run history."}` }
            : p.failed
              ? { kind: "info", text: `◐ Analysed ${p.done} tasks; ${p.failed} failed and will be retried${skipped}.` }
              : { kind: "ok", text: `● Analysed ${p.done} task${p.done === 1 ? "" : "s"}${skipped}.` },
        );
        break;
      }
      await refreshStatus();
    } catch (err) {
      setAnalysisRun({
        kind: "error",
        text: `○ Not started — ${err instanceof ApiError ? err.message : "the analysis could not start."}`,
      });
    } finally {
      setAnalysing(false);
    }
  }

  async function onRunIngest() {
    setIngesting(true);
    setBanner(null);
    try {
      const res = await api<IngestRunResult>("/admin/ingest/run", { method: "POST" });
      setBanner({ kind: "info", text: res.detail });
      pollStatus();
    } catch (err) {
      setBanner({
        kind: "error",
        text: err instanceof ApiError ? err.message : "The collection failed to start",
      });
    } finally {
      setIngesting(false);
    }
  }

  async function onRefreshUsers() {
    setRefreshingUsers(true);
    setBanner(null);
    try {
      const res = await api<IngestRunResult>("/admin/users/refresh", {
        method: "POST",
      });
      // "already_running" is a real answer, not a failure: one refresh at a
      // time is the guard working, so it reads as information either way.
      setBanner({
        kind: "info",
        text: `${res.status === "already_running" ? "◐" : "●"} ${res.detail}`,
      });
      pollStatus();
    } catch (err) {
      setBanner({
        kind: "error",
        text: err instanceof ApiError ? err.message : "User refresh failed to start",
      });
    } finally {
      setRefreshingUsers(false);
    }
  }

  function pollStatus() {
    let ticks = 0;
    const timer = setInterval(async () => {
      ticks += 1;
      await refreshStatus();
      if (ticks >= 20) clearInterval(timer);
    }, 3000);
  }

  if (loading) return <div className="text-slate-500">Loading settings…</div>;

  // "Subscriptions found" is every licence the tenant holds, which on a real
  // tenant is dozens of rows about things that have nothing to do with
  // Copilot. The ones that grant Copilot are the answer to the question that
  // was asked, so they stay in view; the rest are kept — "is it definitely not
  // in there" is a fair question — but folded away and in alphabetical order,
  // so a name can be found by eye rather than by scrolling.
  const allSkus = test?.copilot_skus ?? [];
  const copilotSkus = allSkus.filter((s) => s.grants_copilot);
  const otherSkus = allSkus
    .filter((s) => !s.grants_copilot)
    .sort((a, b) => a.name.localeCompare(b.name, undefined, { sensitivity: "base" }));

  return (
    <div className="space-y-8">
      <div>
        <h1 className="text-2xl font-bold">Settings</h1>
        <p className="mt-1 text-sm text-slate-500 dark:text-slate-400">
          Connect Microsoft Graph and Azure OpenAI. Secrets are stored encrypted and
          never shown again.
        </p>
      </div>

      {banner && (
        <div className={`rounded-lg px-4 py-3 text-sm ${bannerClass(banner.kind)}`}>
          {banner.text}
        </div>
      )}

      <DemoDataCard />

      <div className="card p-6">
        <h3 className="mb-1 text-sm font-semibold text-slate-700 dark:text-slate-200">
          Setup guide
        </h3>
        <p className="mb-4 text-xs text-slate-400 dark:text-slate-500">
          App registration, Graph permissions and the Azure OpenAI deployment — plus what
          to check when something looks wrong.
        </p>
        <Link
          to="/help"
          className="inline-flex items-center gap-1 rounded-lg border border-brand-300 bg-brand-50 px-4 py-2 text-sm font-semibold text-brand-700 hover:bg-brand-100 dark:border-brand-700 dark:bg-brand-900/20 dark:text-brand-400"
        >
          Open setup guide →
        </Link>
      </div>

      <SetupWizard defaultOpen={!status?.configured} />

      <form onSubmit={onSave} className="space-y-8">
        <div className="grid gap-8 lg:grid-cols-3">
          <div className="card space-y-5 p-6 lg:col-span-2">
            <h2 className="text-lg font-semibold">Microsoft Graph</h2>

            <Field label="Tenant ID">
              <input
                value={tenantId}
                onChange={(e) => setTenantId(e.target.value)}
                placeholder="00000000-0000-0000-0000-000000000000"
                className="input"
              />
            </Field>

            <Field label="Client ID (application ID)">
              <input
                value={clientId}
                onChange={(e) => setClientId(e.target.value)}
                placeholder="00000000-0000-0000-0000-000000000000"
                className="input"
              />
            </Field>

            <Field
              label="Client secret"
              hint={
                hasSecret
                  ? "A secret is stored. Leave blank to keep it, or enter a new value to replace."
                  : "Enter the client secret value from your app registration."
              }
            >
              <input
                type="password"
                value={clientSecret}
                onChange={(e) => setClientSecret(e.target.value)}
                placeholder={hasSecret ? "•••••••• (unchanged)" : "Enter secret value"}
                className="input"
              />
            </Field>

            <details className="rounded-lg border border-slate-200 p-3 dark:border-slate-700">
              <summary className="cursor-pointer text-sm font-medium text-slate-700 dark:text-slate-300">
                Override which licences count
              </summary>
              <p className="mt-2 text-xs text-slate-500 dark:text-slate-400">
                Normally you don't need this. Copilot licences are detected from
                your tenant's own subscriptions — anything that includes
                "Microsoft Copilot with Graph-grounded chat" counts, which covers
                Microsoft 365 Copilot, Microsoft 365 E7, Copilot for Sales and any
                new Copilot subscription without a change here. Enter SKU IDs only
                if you need to force the answer.
              </p>
              <input
                value={skuIds}
                onChange={(e) => setSkuIds(e.target.value)}
                placeholder="Leave blank to detect automatically"
                className="input mt-2"
              />
            </details>

            <div>
              <Field
                label="Refresh frequency"
                hint="How often the report pulls new usage. After the first pull it stays up to date automatically."
              >
                <select
                  value={scheduleHours}
                  onChange={(e) => setScheduleHours(Number(e.target.value))}
                  className="input w-full sm:w-64"
                >
                  {SCHEDULE_OPTIONS.map((o) => (
                    <option key={o.hours} value={o.hours}>
                      {o.label}
                    </option>
                  ))}
                </select>
              </Field>
              <NextScheduledRefresh key={scheduleRevision} />
            </div>

            <div className="border-t border-slate-200 pt-5 dark:border-slate-700">
              <h2 className="text-lg font-semibold">Sign in with Microsoft (optional)</h2>
              <p className="mt-1 text-sm text-slate-500 dark:text-slate-400">
                Lets colleagues sign in with their work account. It reuses the app
                registration above, so there is nothing extra to create — you only need
                to register the redirect URI below. Everyone sees their own coaching;
                the groups on <span className="font-semibold">Who can see what</span>,
                further down this page, add organisation reporting or administration.
                Being an administrator grants no reporting data, so use dedicated admin
                accounts for administration. Anyone who can manage these groups in Entra
                can add themselves to them. The local admin password keeps working either
                way, as the break-glass account.
              </p>
            </div>

            <Field label="Redirect URI — add this to your app registration under Authentication → Web">
              <input
                value={redirectUri}
                readOnly
                onFocus={(e) => e.currentTarget.select()}
                className="input font-mono text-xs"
              />
            </Field>

            <Field
              label="Executive pages: fewest people behind a use case"
              hint="The executive pages name a use case only when at least this many people do it, so a niche use case can't point at the one or two people behind it. Between 2 and 50."
            >
              <input
                type="number"
                min={2}
                max={50}
                value={execUseCaseMin}
                onChange={(e) => setExecUseCaseMin(Math.min(50, Math.max(2, Number(e.target.value) || 5)))}
                className="input w-28"
              />
            </Field>

            <div className="flex flex-wrap gap-3 pt-2">
              {/* First, because it has to happen first: Test connection signs in
                  with the stored tenant, client ID and secret, so a freshly
                  typed one is not tested until it has been saved. Same handler
                  and same single save as every other Save on this page. */}
              <button type="submit" disabled={saving} className="btn-primary">
                {saving ? "◐ Saving…" : "Save"}
              </button>
              <button type="button" onClick={onTest} disabled={testing} className="btn-secondary">
                {testing ? "Testing…" : "Test connection"}
              </button>
              <button
                type="button"
                onClick={onRunIngest}
                disabled={ingesting}
                className="rounded-lg border border-brand-300 bg-brand-50 px-4 py-2 text-sm font-semibold text-brand-700 hover:bg-brand-100 disabled:opacity-60 dark:border-brand-700 dark:bg-brand-900/20 dark:text-brand-400"
              >
                {ingesting ? "Starting…" : "Run now"}
              </button>
              <button
                type="button"
                onClick={onRefreshUsers}
                disabled={refreshingUsers}
                className="btn-secondary"
              >
                {refreshingUsers ? "Starting…" : "Run user refresh"}
              </button>
            </div>
            {graphNote && (
              <div
                role="status"
                className={`rounded-lg px-4 py-3 text-sm ${bannerClass(graphNote.kind)}`}
              >
                {graphNote.text}
              </div>
            )}
            <p className="text-xs text-slate-400 dark:text-slate-500">
              <span className="font-semibold">Run user refresh</span> re-reads the
              directory and who holds a Copilot licence, and stops there — nobody&rsquo;s
              Copilot history is fetched, so it is the cheap way to fix a Tenant users
              page that is missing people.{" "}
              <span className="font-semibold">Run now</span> does that, collects the
              last day from every Copilot app (or everything since the last run), then searches
              the audit log for their tools, models, files and approvals — that last step
              takes a few minutes, and Run history shows it.
            </p>
          </div>

          <div className="space-y-6">
            {test && (
              <div className="card p-6">
                <h3 className="mb-3 text-sm font-semibold text-slate-700 dark:text-slate-200">
                  Connection test
                </h3>
                <ul className="space-y-2 text-sm">
                  <CheckRow ok={test.token_acquired} label="Token acquired" />
                  <CheckRow ok={test.subscribed_skus} label="Read subscribed SKUs" />
                  <CheckRow ok={test.directory_read} label="Directory read" />
                  <CheckRow ok={Boolean(test.audit_read)} label="Audit log read (tools, models, files)" />
                </ul>
                {test.audit_detail && (
                  <div className="mt-3 rounded bg-amber-50 p-2 text-xs text-amber-800 dark:bg-amber-900/20 dark:text-amber-300">
                    {test.audit_detail}
                  </div>
                )}
                {allSkus.length > 0 && (
                  <div className="mt-4">
                    <h4 className="mb-2 text-xs font-semibold uppercase tracking-wide text-slate-400">
                      Subscriptions found
                    </h4>
                    {copilotSkus.length > 0 ? (
                      <ul className="space-y-1.5 text-sm">
                        {copilotSkus.map((sku) => (
                          <SkuRow key={sku.sku_id} sku={sku} />
                        ))}
                      </ul>
                    ) : (
                      <p className="text-sm text-slate-500 dark:text-slate-400">
                        ○ None of your subscriptions includes Copilot.
                      </p>
                    )}
                    {otherSkus.length > 0 && (
                      <details className="mt-3 rounded-lg border border-slate-200 p-3 dark:border-slate-700">
                        <summary className="cursor-pointer text-sm font-medium text-slate-700 dark:text-slate-300">
                          Other licences in your tenant ({otherSkus.length}) — these do
                          not include Copilot
                        </summary>
                        <ul className="mt-2 space-y-1.5 text-sm">
                          {otherSkus.map((sku) => (
                            <SkuRow key={sku.sku_id} sku={sku} />
                          ))}
                        </ul>
                      </details>
                    )}
                  </div>
                )}
                {test.copilot_licensed_users != null && (
                  <div className="mt-3 text-sm text-slate-600 dark:text-slate-300">
                    Copilot-licensed users:{" "}
                    <span className="font-semibold">{test.copilot_licensed_users}</span>
                  </div>
                )}
                {test.detail && (
                  <div className="mt-3 rounded bg-slate-50 p-2 text-xs text-slate-500 dark:bg-slate-900">
                    {test.detail}
                  </div>
                )}
              </div>
            )}

            <div className="card p-6">
              <h3 className="mb-3 text-sm font-semibold text-slate-700 dark:text-slate-200">
                Data status
              </h3>
              <dl className="space-y-2 text-sm">
                <StatRow label="Configured" value={status?.configured ? "Yes" : "No"} />
                <StatRow label="Azure OpenAI" value={aoaiConfigured ? "Ready" : "Not set"} />
                {/* Every Copilot app, like Admin overview: this counts what
                    collection holds, not what the reporting pages show. */}
                <StatRow label="Conversations collected" value={status?.conversations ?? 0} />
                <StatRow label="Prompts" value={status?.prompts ?? 0} />
                {/* Counted against every conversation collected, not the Cowork
                    subset: audit enrichment keys on the thread and covers every
                    app, so the percentage is honest across the whole total. */}
                <StatRow
                  label="Conversations matched to the audit log"
                  value={
                    status && status.conversations > 0
                      ? `${status.conversations_enriched} (${Math.round((100 * status.conversations_enriched) / status.conversations)}%)`
                      : 0
                  }
                />
                <StatRow label="Licensed users" value={status?.licensed_users ?? 0} />
                <StatRow label="Tasks analysed" value={status?.tasks_analysed ?? 0} />
                <StatRow label="Directory users" value={status?.entra_users ?? 0} />
              </dl>
              {status?.last_run && (
                <div className="mt-4 border-t border-slate-100 pt-3 text-xs text-slate-500 dark:border-slate-700">
                  Last run: <span className="font-medium">{status.last_run.job_name}</span>{" "}
                  — {status.last_run.status}
                </div>
              )}
            </div>

            <div className="card p-6">
              <h3 className="mb-1 text-sm font-semibold text-slate-700 dark:text-slate-200">
                Historical backfill
              </h3>
              <p className="mb-4 text-xs text-slate-400 dark:text-slate-500">
                Load older history in one intelligent, resumable pass.
              </p>
              <Link
                to="/backfill"
                className="inline-flex items-center gap-1 rounded-lg border border-brand-300 bg-brand-50 px-4 py-2 text-sm font-semibold text-brand-700 hover:bg-brand-100 dark:border-brand-700 dark:bg-brand-900/20 dark:text-brand-400"
              >
                Open historical backfill →
              </Link>
            </div>
          </div>
        </div>

        {/* How the organisation works */}
        <div className="card space-y-5 p-6">
          <div>
            <h2 className="text-lg font-semibold">How your organisation works</h2>
            <p className="mt-1 text-sm text-slate-500 dark:text-slate-400">
              Used to read run times as local times, spot schedules running outside working
              hours, and leave test activity out of the figures.
            </p>
          </div>
          <div className="grid gap-5 md:grid-cols-2">
            <div>
              <label htmlFor="tz" className="mb-1 block text-sm font-medium text-slate-700 dark:text-slate-300">
                Time zone
              </label>
              <input
                id="tz"
                list="tz-options"
                value={timeZone}
                onChange={(e) => setTimeZone(e.target.value)}
                className="input"
              />
              <datalist id="tz-options">
                {COMMON_ZONES.map((z) => (
                  <option key={z} value={z} />
                ))}
              </datalist>
              <p className="mt-1 text-xs text-slate-400 dark:text-slate-500">
                One zone for the whole organisation, e.g. Australia/Sydney or Europe/London.
                Event times use this zone. Report dates and date filters stay in UTC.
              </p>
            </div>
            <div>
              <span className="mb-1 block text-sm font-medium text-slate-700 dark:text-slate-300">
                Working hours
              </span>
              <div className="flex items-center gap-2">
                <select
                  aria-label="Working hours start"
                  value={workStart}
                  onChange={(e) => setWorkStart(Number(e.target.value))}
                  className="input w-28"
                >
                  {START_HOURS.map((h) => (
                    <option key={h} value={h}>{fmtHour(h)}</option>
                  ))}
                </select>
                <span className="text-sm text-slate-500">to</span>
                <select
                  aria-label="Working hours end"
                  value={workEnd}
                  onChange={(e) => setWorkEnd(Number(e.target.value))}
                  className="input w-28"
                >
                  {END_HOURS.map((h) => (
                    <option key={h} value={h}>{fmtHour(h)}</option>
                  ))}
                </select>
              </div>
              <p className="mt-1 text-xs text-slate-400 dark:text-slate-500">
                Half hours are offered, so a day that starts at 8:30am can say so.
              </p>
            </div>
            <div>
              <span className="mb-1 block text-sm font-medium text-slate-700 dark:text-slate-300">
                Working days
              </span>
              <div className="flex flex-wrap gap-2">
                {DAY_NAMES.map((name, d) => (
                  <label key={name} className="flex cursor-pointer items-center gap-1.5 rounded-lg border border-slate-200 px-2.5 py-1.5 text-sm dark:border-slate-600">
                    <input
                      type="checkbox"
                      checked={workDays.includes(d)}
                      onChange={(e) =>
                        setWorkDays((cur) =>
                          e.target.checked ? [...cur, d].sort() : cur.filter((x) => x !== d),
                        )
                      }
                      className="rounded border-slate-300 dark:border-slate-600"
                    />
                    {name}
                  </label>
                ))}
              </div>
            </div>
            <div>
              <label htmlFor="wait" className="mb-1 block text-sm font-medium text-slate-700 dark:text-slate-300">
                Count a gap as waiting after (minutes)
              </label>
              <input
                id="wait"
                type="number"
                min={1}
                max={240}
                value={waitMinutes}
                onChange={(e) => setWaitMinutes(Number(e.target.value) || 10)}
                className="input w-28"
              />
              <p className="mt-1 text-xs text-slate-400 dark:text-slate-500">
                Applied to the gap between the prompts people typed, which is all that is
                kept. It no longer separates working time from waiting: Copilot&rsquo;s answer
                and the notes Cowork posted while it ran are not collected by this build, so
                how long Cowork worked is not measured at all.
              </p>
            </div>
            <div>
              <label htmlFor="minpeople" className="mb-1 block text-sm font-medium text-slate-700 dark:text-slate-300">
                Suggest centralising when this many people do the same work
              </label>
              <input
                id="minpeople"
                type="number"
                min={2}
                max={50}
                value={minPeople}
                onChange={(e) => setMinPeople(Math.max(2, Number(e.target.value) || 3))}
                className="input w-28"
              />
              <p className="mt-1 text-xs text-slate-400 dark:text-slate-500">
                A use case done separately by at least this many people appears on
                Opportunities. Lower it for a small pilot.
              </p>
            </div>
            <div className="md:col-span-2">
              <label htmlFor="excl" className="mb-1 block text-sm font-medium text-slate-700 dark:text-slate-300">
                Leave out test activity
              </label>
              <textarea
                id="excl"
                rows={3}
                value={exclusions}
                onChange={(e) => setExclusions(e.target.value)}
                placeholder={"One phrase per line, e.g.\nsimulate usage\ngenerate usage"}
                className="input"
              />
              <p className="mt-1 text-xs text-slate-400 dark:text-slate-500">
                Tasks whose opening prompt contains any of these are left out of every figure.
                Report pages always leave this activity out; the stored records are not deleted.
              </p>
            </div>
          </div>
          <div className="flex flex-wrap items-center gap-3">
            <button type="submit" disabled={saving} className="btn-primary">
              {saving ? "Saving…" : "Save"}
            </button>
          </div>
          {analysisNote && (
            <div role="status" className={`rounded-lg px-4 py-3 text-sm ${bannerClass(analysisNote.kind)}`}>
              {analysisNote.text}
            </div>
          )}
        </div>

        {/* Azure OpenAI analysis engine */}
        <div className="card space-y-5 p-6">
          <div>
            <h2 className="text-lg font-semibold">Azure OpenAI (analysis engine)</h2>
            <p className="mt-1 text-sm text-slate-500 dark:text-slate-400">
              Scores how each task was briefed and labels the kind of
              work. Each collection sends only new and changed tasks; test activity and all but
              one run of each schedule are left out. Without it, collection and the schedule and
              wastage reports still work.
            </p>
          </div>

          <div className="grid gap-5 md:grid-cols-2">
            <Field
              label="Endpoint"
              hint="e.g. https://my-resource.openai.azure.com — the /openai/v1 path is added for you. An allow-listed gateway keeps the path you type, so include /v1 if that is what it serves"
            >
              <input
                value={aoaiEndpoint}
                onChange={(e) => setAoaiEndpoint(e.target.value)}
                placeholder="https://my-resource.openai.azure.com"
                className="input"
              />
            </Field>

            <Field label="Deployment">
              <input
                value={aoaiDeployment}
                onChange={(e) => setAoaiDeployment(e.target.value)}
                placeholder={DEFAULT_DEPLOYMENT}
                className="input"
              />
            </Field>

            <Field
              label="API key"
              hint={
                hasAoaiKey
                  ? "A key is stored. Leave blank to keep it, or enter a new value to replace."
                  : "Enter the Azure OpenAI key."
              }
            >
              <input
                type="password"
                value={aoaiKey}
                onChange={(e) => setAoaiKey(e.target.value)}
                placeholder={hasAoaiKey ? "•••••••• (unchanged)" : "Enter API key"}
                className="input"
              />
            </Field>

            <div className="md:col-span-2">
              <span className="mb-1 block text-sm font-medium text-slate-700 dark:text-slate-300">
                Governance checks
              </span>
              <div className="space-y-2">
                <label className="flex cursor-pointer items-start gap-2 rounded-lg border border-slate-200 p-3 dark:border-slate-700">
                  <input
                    type="radio"
                    name="analysis_mode"
                    checked={analysisMode === "merged"}
                    onChange={() => setAnalysisMode("merged")}
                    className="mt-0.5"
                  />
                  <span>
                    <span className="block text-sm font-medium text-slate-700 dark:text-slate-300">
                      One call per task{" "}
                      <span className="font-normal text-slate-400 dark:text-slate-500">(recommended)</span>
                    </span>
                    <span className="block text-xs text-slate-400 dark:text-slate-500">
                      Cheaper; the governance checks come back with the rest of the analysis.
                    </span>
                  </span>
                </label>
                <label className="flex cursor-pointer items-start gap-2 rounded-lg border border-slate-200 p-3 dark:border-slate-700">
                  <input
                    type="radio"
                    name="analysis_mode"
                    checked={analysisMode === "split"}
                    onChange={() => setAnalysisMode("split")}
                    className="mt-0.5"
                  />
                  <span>
                    <span className="block text-sm font-medium text-slate-700 dark:text-slate-300">
                      A separate governance call
                    </span>
                    <span className="block text-xs text-slate-400 dark:text-slate-500">
                      Analyses prompts for names, sensitive information and profanity in a second
                      call, so it can use a different model. Costs about twice as much.
                    </span>
                  </span>
                </label>
              </div>
            </div>

            {/* What gets analysed. Deliberately next to the governance radios
                and not on its own card: both answer "how much does this cost",
                and an admin who narrows one usually wants the other in view.
                There is no spend ceiling in the app — rate limits and an
                exhausted quota are back-pressure, which builds a backlog the
                next run drains (docs/consolidation.md). */}
            <div className="md:col-span-2 border-t border-slate-100 pt-5 dark:border-slate-700">
              <span className="mb-1 block text-sm font-medium text-slate-700 dark:text-slate-300">
                What gets analysed
              </span>
              <p className="mb-2 text-xs text-slate-400 dark:text-slate-500">
                Collection still counts every conversation either way — this
                decides only how many are sent to Azure OpenAI to be judged,
                which is the part that costs money. Cowork tasks are always
                analysed; the sample applies to chat prompts. Only typed prompts
                are sent — a prompt someone clicked rather than wrote has nothing
                to score.
              </p>
              <div className="space-y-2">
                <label className="flex cursor-pointer items-start gap-2 rounded-lg border border-slate-200 p-3 dark:border-slate-700">
                  <input
                    type="radio"
                    name="analysis_scope"
                    checked={analysisScope === "everything"}
                    onChange={() => setAnalysisScope("everything")}
                    className="mt-0.5"
                  />
                  <span>
                    <span className="block text-sm font-medium text-slate-700 dark:text-slate-300">
                      Everything{" "}
                      <span className="font-normal text-slate-400 dark:text-slate-500">(recommended)</span>
                    </span>
                    <span className="block text-xs text-slate-400 dark:text-slate-500">
                      Every collected conversation is judged, so the scores on the
                      reports are the whole organisation.
                    </span>
                  </span>
                </label>
                <label className="flex cursor-pointer items-start gap-2 rounded-lg border border-slate-200 p-3 dark:border-slate-700">
                  <input
                    type="radio"
                    name="analysis_scope"
                    checked={analysisScope === "sample"}
                    onChange={() => setAnalysisScope("sample")}
                    className="mt-0.5"
                  />
                  <span>
                    <span className="block text-sm font-medium text-slate-700 dark:text-slate-300">
                      A sample from each person
                    </span>
                    <span className="block text-xs text-slate-400 dark:text-slate-500">
                      The newest few each week per person. Cheaper, and the reports
                      say so wherever a score rests on a sample rather than on
                      everything.
                    </span>
                  </span>
                </label>
              </div>
              {analysisScope === "sample" && (
                <div className="mt-3">
                  <label
                    htmlFor="sampleperweek"
                    className="mb-1 block text-sm font-medium text-slate-700 dark:text-slate-300"
                  >
                    Conversations per person each week
                  </label>
                  <input
                    id="sampleperweek"
                    type="number"
                    min={1}
                    max={200}
                    value={samplePerWeek}
                    onChange={(e) =>
                      setSamplePerWeek(Math.min(200, Math.max(1, Number(e.target.value) || 10)))
                    }
                    className="input w-28"
                  />
                  <p className="mt-1 text-xs text-slate-400 dark:text-slate-500">
                    Newest first. Somebody who had a quiet week has all of it
                    judged; somebody who had a busy one has this many.
                  </p>
                </div>
              )}
              <div className="mt-4">
                <label
                  htmlFor="analysisdays"
                  className="mb-1 block text-sm font-medium text-slate-700 dark:text-slate-300"
                >
                  When a backfill runs, analyse the most recent (days)
                </label>
                <input
                  id="analysisdays"
                  type="number"
                  min={0}
                  max={backfillDays}
                  value={analysisBackfillDays}
                  onChange={(e) => setAnalysisBackfillDays(e.target.value)}
                  placeholder="all of it"
                  className="input w-28"
                />
                <p className="mt-1 text-xs text-slate-400 dark:text-slate-500">
                  Leave blank to analyse every day a backfill collects. A number
                  here means older history is still collected and counted, just
                  not scored — useful when you want years of adoption figures but
                  only months of coaching. A backfill collects {backfillDays} days
                  by default, and that is the most this can be. The Historical
                  backfill page can override it for one run.
                </p>
              </div>
            </div>

          </div>

          <div className="flex flex-wrap gap-3 pt-2">
            <button type="submit" disabled={saving} className="btn-primary">
              {saving ? "Saving…" : "Save"}
            </button>
            <button
              type="button"
              onClick={onTestAoai}
              disabled={testingAoai}
              className="btn-secondary"
            >
              {testingAoai ? "◐ Testing…" : "Test Azure OpenAI"}
            </button>
            <button
              type="button"
              onClick={() => onRunAnalysis(false)}
              disabled={analysing || !aoaiConfigured}
              className="btn-secondary"
              title={aoaiConfigured ? undefined : "Save your Azure OpenAI details first"}
            >
              {analysing ? "◐ Analysing…" : "Run analysis"}
            </button>
            <button
              type="button"
              onClick={() => onRunAnalysis(true)}
              disabled={analysing || !aoaiConfigured}
              className="btn-secondary"
              title="Send every task again — e.g. after changing the deployment"
            >
              Re-analyse everything
            </button>
          </div>
          {aoaiResult && (
            <div
              role="status"
              className={`rounded-lg px-4 py-3 text-sm ${bannerClass(aoaiResult.kind)}`}
            >
              {aoaiResult.text}
            </div>
          )}
          {analysisRun && (
            <div
              role="status"
              className={`rounded-lg px-4 py-3 text-sm ${bannerClass(analysisRun.kind)}`}
            >
              {analysisRun.text}
            </div>
          )}
          <p className="text-xs text-slate-400 dark:text-slate-500">
            Save first — the test and analysis use the stored settings, not what is typed above.
            {status && status.conversations > 0 && (
              <> {status.tasks_analysed.toLocaleString()} tasks analysed so far.</>
            )}
          </p>

          <div className="space-y-3 border-t border-slate-100 pt-5 dark:border-slate-700">
            <div>
              <h3 className="text-sm font-semibold text-slate-700 dark:text-slate-200">Use cases and opportunities</h3>
              <p className="text-xs text-slate-400 dark:text-slate-500">
                After each analysis, new use-case labels are placed in the catalogue and opportunities
                are reassessed where their evidence changed. Rebuilding regroups every label from scratch;
                merges made on the Use cases page are replaced, and decisions are kept where a name survives.
              </p>
            </div>
            <div className="flex flex-wrap gap-3">
              <button
                type="button"
                className="btn-secondary"
                disabled={!aoaiConfigured || insightBusy}
                onClick={() => onInsightAction("/admin/catalogue/rebuild")}
              >
                Rebuild catalogue
              </button>
              <button
                type="button"
                className="btn-secondary"
                disabled={!aoaiConfigured || insightBusy}
                onClick={() => onInsightAction("/admin/opportunities/run?force=true")}
              >
                Reassess opportunities
              </button>
            </div>
            {insightNote && (
              <div role="status" className={`rounded-lg px-4 py-3 text-sm ${bannerClass(insightNote.kind)}`}>
                {insightNote.text}
              </div>
            )}
          </div>
        </div>
      </form>

      {/* Who can see what: the five access groups and the smallest group we
          report on. Its own card, with its own Save, directly below the
          sign-in settings that send people to it. */}
      <AccessCard />

      <CostSettingsCard />

      {/* Branding last: the connection and schedule settings are what an
          admin must do, this is what they want to do. */}
      <BrandingCard />
    </div>
  );
}

const DAY_NAMES = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];
const COMMON_ZONES = [
  "UTC", "Australia/Sydney", "Australia/Melbourne", "Australia/Brisbane", "Australia/Adelaide",
  "Australia/Perth", "Pacific/Auckland", "Asia/Singapore", "Asia/Tokyo", "Asia/Kolkata",
  "Europe/London", "Europe/Dublin", "Europe/Paris", "Europe/Berlin", "America/New_York",
  "America/Chicago", "America/Denver", "America/Los_Angeles",
];

/** One licence in "Subscriptions found", wherever it is shown.
 *
 *  Shared by the Copilot list and the folded-away rest so the two cannot drift
 *  apart. Each row says in words whether it includes Copilot: the shape is
 *  there to find a row by, never to carry the meaning on its own. */
function SkuRow({ sku }: { sku: CopilotSku }) {
  return (
    <li className="flex items-start justify-between gap-3 rounded-lg border border-slate-200 px-3 py-2 dark:border-slate-700">
      {/* break-words, not just min-w-0: a real tenant's licence names are single
          unbreakable tokens like DYN365_ENTERPRISE_CUSTOMER_SERVICE, which have
          no space to wrap at. The box shrank but the text ran straight through
          the "not counted" label on the right and the two overprinted. */}
      <span className="min-w-0 flex-1 break-words">
        <span className="mr-2" aria-hidden>
          {sku.grants_copilot ? "●" : "○"}
        </span>
        <span className="text-slate-700 dark:text-slate-200">{sku.name}</span>
        <span className="ml-6 block text-xs text-slate-400 dark:text-slate-500">
          {sku.grants_copilot ? "Includes Copilot" : "Does not include Copilot"}
        </span>
      </span>
      <span className="shrink-0 text-xs tabular-nums text-slate-400 dark:text-slate-500">
        {sku.grants_copilot ? `${sku.seats} seats` : "not counted"}
      </span>
    </li>
  );
}

function Field({
  label,
  hint,
  children,
}: {
  label: string;
  hint?: string;
  children: React.ReactNode;
}) {
  return (
    <div>
      <label className="mb-1 block text-sm font-medium text-slate-700 dark:text-slate-300">
        {label}
      </label>
      {children}
      {hint && <p className="mt-1 text-xs text-slate-400 dark:text-slate-500">{hint}</p>}
    </div>
  );
}

function CheckRow({ ok, label }: { ok: boolean; label: string }) {
  return (
    <li className="flex items-center gap-2">
      <span className={ok ? "text-green-600" : "text-slate-300"}>{ok ? "✓" : "○"}</span>
      <span className="text-slate-600 dark:text-slate-300">{label}</span>
    </li>
  );
}

/** One figure in "Data status".
 *
 *  The value is held on one line and the label wraps instead. "Conversations
 *  matched to the audit log" is long enough to squeeze the value column, and
 *  its value is the only one with a space in it — 471 (96%) — so that row,
 *  and only that row, broke at the space and put the percentage underneath
 *  the number, out of line with every other figure in the card. */
function StatRow({ label, value }: { label: string; value: string | number }) {
  return (
    <div className="flex items-baseline justify-between gap-4">
      <dt className="min-w-0 text-slate-500 dark:text-slate-400">{label}</dt>
      <dd className="shrink-0 whitespace-nowrap font-semibold tabular-nums text-slate-800 dark:text-slate-100">
        {value}
      </dd>
    </div>
  );
}
