import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { api } from "../api/client";
import FrustrationStatusCard from "../components/FrustrationStatusCard";
import CreditPermissionsCard from "../components/CreditPermissionsCard";
import KpiCard from "../components/KpiCard";
import { buildStamp } from "../lib/buildStamp";
import { useEventTime } from "../auth/AuthContext";
import { countShare, fmtDate } from "../lib/format";
import { runState } from "../lib/runState";

interface JobStatus {
  key: string;
  label: string;
  status: string | null;
  started_at: string | null;
  finished_at: string | null;
}

interface AdminOverview {
  version: string;
  build_date: string | null;
  build_time: string | null;
  setup: {
    microsoft_365: boolean;
    azure_openai: boolean;
    azure_cost: boolean;
    admin_group: boolean;
    org_view_group: boolean;
    exec_view_group: boolean;
    prompt_reader_group?: boolean;
    report_access_group: boolean;
    /** A name saved by an older version: set, but it admits nobody. */
    report_access_needs_id?: boolean;
    demo_data: boolean;
    schedule_interval_hours: number | null;
  };
  data: {
    conversations: number;
    cowork_tasks: number;
    people_with_conversations: number;
    licensed_users: number;
    directory_users: number;
    tasks_analysed: number;
    tasks_awaiting_analysis: number;
    conversations_enriched: number;
    earliest_conversation: string | null;
    latest_conversation: string | null;
  };
  jobs: JobStatus[];
  failures_last_7_days: number;
}

function Check({ ok, label, detail, optional, problem }: { ok: boolean; label: string; detail: string; optional?: boolean; problem?: string }) {
  return (
    <li className="flex items-start gap-3 border-b border-slate-100 py-2.5 last:border-0 dark:border-slate-700">
      <span
        aria-hidden
        className={`mt-0.5 ${ok ? "text-emerald-600 dark:text-emerald-400" : optional ? "text-slate-400" : "text-amber-600 dark:text-amber-400"}`}
      >
        {ok ? "●" : "○"}
      </span>
      <div className="min-w-0">
        <div className="text-sm font-medium text-slate-800 dark:text-slate-100">
          {label}
          <span className="sr-only">{problem ? ` — ${problem}` : ok ? " — done" : optional ? " — optional, not set" : " — not set"}</span>
        </div>
        <div className="text-xs text-slate-500 dark:text-slate-400">{detail}</div>
      </div>
    </li>
  );
}

export default function AdminOverviewPage() {
  const { fmtDayTime: fmtWhen } = useEventTime();
  const [data, setData] = useState<AdminOverview | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    (async () => {
      try {
        setData(await api<AdminOverview>("/admin/overview"));
      } catch (e) {
        setError(e instanceof Error ? e.message : "Couldn't load the overview");
      }
    })();
  }, []);

  const s = data?.setup;
  const d = data?.data;
  const pct = countShare;

  return (
    <div className="space-y-6">
      <div>
        <h1 className="text-2xl font-bold">Admin overview</h1>
        <p className="mt-1 text-sm text-slate-500 dark:text-slate-400">
          Whether Copilot Insights is set up and running. Administrators don&rsquo;t see anyone&rsquo;s
          Copilot activity: reporting is for the groups chosen in Settings.
        </p>
        <p className="mt-1 text-sm text-slate-500 dark:text-slate-400">
          Most pages now count every Copilot app: this one, <span className="font-medium">Usage</span>,{" "}
          <span className="font-medium">Conversations</span>, <span className="font-medium">Use cases</span>,{" "}
          <span className="font-medium">Opportunities</span> and <span className="font-medium">Patterns</span>. A
          prompt typed into any app is given a brief score.{" "}
          <span className="font-medium">Schedules</span>, <span className="font-medium">Wastage</span>,{" "}
          <span className="font-medium">Tools &amp; models</span>, the credit figures and the coaching pages
          count Cowork tasks only, because a schedule, a tool run and a credit only exist for
          work somebody handed over. Each of those pages says so above its figures.
        </p>
      </div>

      {error && (
        <div className="rounded-lg bg-red-50 px-3 py-2 text-sm text-red-700 dark:bg-red-950 dark:text-red-300">
          {error}
        </div>
      )}

      {data && s && d && (
        <>
          <div className="grid grid-cols-2 gap-4 lg:grid-cols-4">
            <KpiCard
              label="Conversations collected"
              value={d.conversations.toLocaleString()}
              hint={`${d.cowork_tasks.toLocaleString()} of them Cowork tasks`}
            />
            <KpiCard
              label="People using Copilot"
              value={d.people_with_conversations.toLocaleString()}
              hint={`${d.licensed_users.toLocaleString()} licensed`}
            />
            {/* Out of the analysed plus the waiting, not out of everything
                collected: a conversation nobody typed the opening prompt of is
                never analysed and never waiting, so counting it in the
                denominator would hold this permanently short of done. */}
            <KpiCard
              label="Conversations analysed"
              value={pct(d.tasks_analysed, d.tasks_analysed + d.tasks_awaiting_analysis)}
              hint={d.tasks_awaiting_analysis ? `${d.tasks_awaiting_analysis.toLocaleString()} waiting` : "Up to date"}
            />
            <KpiCard
              label="Failed runs, last 7 days"
              value={data.failures_last_7_days}
              hint={data.failures_last_7_days ? "See Run history" : "None"}
            />
          </div>

          <div className="grid gap-6 lg:grid-cols-2">
            <div className="card p-6">
              <h3 className="text-sm font-semibold text-slate-700 dark:text-slate-200">Latest runs</h3>
              <table className="mt-3 w-full text-sm">
                <thead>
                  <tr className="text-left text-xs text-slate-500 dark:text-slate-400">
                    <th className="pb-2 font-medium">Job</th>
                    <th className="pb-2 font-medium">Result</th>
                    <th className="pb-2 font-medium">Started</th>
                  </tr>
                </thead>
                <tbody>
                  {data.jobs.map((j) => {
                    // Null only when nothing in this family has run in 30 days.
                    // An outcome this bundle has never heard of still gets its
                    // own word: saying the run did not happen would be false.
                    const st = runState(j.status);
                    return (
                      <tr key={j.key} className="border-t border-slate-100 dark:border-slate-700">
                        <td className="py-2 text-slate-800 dark:text-slate-100">{j.label}</td>
                        <td className={`py-2 ${st ? st.tone : "text-slate-400"}`}>
                          {st ? (
                            <>
                              <span aria-hidden>{st.mark}</span> {st.word}
                            </>
                          ) : (
                            "Not in the last 30 days"
                          )}
                        </td>
                        <td className="py-2 tabular-nums text-slate-600 dark:text-slate-300">{fmtWhen(j.started_at)}</td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
              <Link to="/run-history" className="mt-3 inline-block text-sm text-brand-600 hover:underline dark:text-brand-400">
                Run history
              </Link>
            </div>

            <div className="card p-6">
              <h3 className="text-sm font-semibold text-slate-700 dark:text-slate-200">Setup</h3>
              <ul className="mt-2">
                <Check ok={s.microsoft_365} label="Microsoft 365 connected" detail="App registration saved in Settings" />
                <Check ok={s.azure_openai} label="Azure OpenAI connected" detail="Needed for scores, coaching and use cases" />
                <Check
                  ok={s.org_view_group}
                  label="Organisation-view group"
                  detail="Who sees the organisation pages. Not set means nobody does"
                />
                <Check
                  ok={s.exec_view_group}
                  optional
                  label="Executive-view group"
                  detail="Optional: senior leaders see totals and trends with nobody named"
                />
                <Check
                  ok={!!s.prompt_reader_group}
                  optional
                  label="Prompt-reader group"
                  detail="Optional: who may read the prompts people typed. Not set means nobody can"
                />
                <Check ok={s.admin_group} label="Administrators group" detail="Use dedicated admin accounts, not everyday ones" />
                <Check
                  ok={s.report_access_group && !s.report_access_needs_id}
                  optional={!s.report_access_needs_id}
                  problem={s.report_access_needs_id ? "needs an object ID" : undefined}
                  label="Report-access group"
                  detail={
                    s.report_access_needs_id
                      ? "Needs an object ID. What's saved isn't one, so nobody can sign in with Microsoft. Replace it in Settings"
                      : "Optional: limits who can sign in at all"
                  }
                />
                <Check ok={s.azure_cost} optional label="Azure cost" detail="Optional: Copilot spend billed through Azure" />
              </ul>
              {s.demo_data && (
                <p className="mt-3 rounded-lg bg-amber-50 px-3 py-2 text-xs text-amber-800 dark:bg-amber-900/30 dark:text-amber-200">
                  Demo data is loaded. While it is, the local admin account can see every page.
                </p>
              )}
            </div>
          </div>

          <div className="card p-6">
            <h3 className="text-sm font-semibold text-slate-700 dark:text-slate-200">Data held</h3>
            <dl className="mt-3 grid gap-x-8 gap-y-2 text-sm sm:grid-cols-2">
              {[
                ["Earliest conversation", fmtDate(d.earliest_conversation)],
                ["Most recent conversation", fmtDate(d.latest_conversation)],
                ["Conversations with audit detail", pct(d.conversations_enriched, d.conversations)],
                ["Directory users", d.directory_users.toLocaleString()],
                ["Collection", s.schedule_interval_hours ? `Every ${s.schedule_interval_hours === 24 ? "day" : `${s.schedule_interval_hours} hours`}` : "—"],
                ["Version", `${data.version} · ${buildStamp(data.build_date, data.build_time)}`],
              ].map(([k, v]) => (
                <div key={k} className="flex justify-between border-b border-slate-100 pb-2 dark:border-slate-700">
                  <dt className="text-slate-500 dark:text-slate-400">{k}</dt>
                  <dd className="font-medium tabular-nums text-slate-800 dark:text-slate-100">{v}</dd>
                </div>
              ))}
            </dl>
          </div>
        </>
      )}

      {/* Outside the overview's own guard: this card runs its own check, so the
          five permissions are still named by name when /admin/overview is the
          thing that failed. */}
      <FrustrationStatusCard />
      <CreditPermissionsCard />
    </div>
  );
}
