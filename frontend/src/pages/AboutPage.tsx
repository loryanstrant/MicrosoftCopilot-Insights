import { useEffect, useState } from "react";
import { Link, useLocation } from "react-router-dom";
import { api } from "../api/client";
import type { Freshness } from "../api/types";
import KpiCard from "../components/KpiCard";
import SuiteBlock from "../components/SuiteBlock";
import { buildStamp } from "../lib/buildStamp";
import { useAuth, useEventTime } from "../auth/AuthContext";
import { fmtDate } from "../lib/format";
import { runState } from "../lib/runState";
import { CURRENT_SOLUTION_ID, SUITE } from "../lib/suite";
import { useReferences } from "../lib/useReferences";

// This product's own repository address, read from the suite list rather than written
// out again here. Issue #37 renamed the repository and the two copies of the address
// had to be changed in step; one source means the next rename is one edit.
const OWN_REPO_URL =
  SUITE.find((s) => s.id === CURRENT_SOLUTION_ID)?.repo ?? "https://github.com/loryanstrant";

interface AboutMeta {
  version: string;
  build_date: string | null;
  build_time: string | null;
}

// The anchor the "How the score is worked out" links on Prompt quality point
// at. Named here because the page has to scroll to it itself (see below).
const METHODOLOGY_ID = "methodology";

/** Shape plus word, never colour alone — one line, from the shared map. */
function lastRunStatus(status: string | null | undefined): string {
  const st = runState(status);
  return st ? `${st.mark} ${st.word}` : "—";
}

export default function AboutPage() {
  const { user } = useAuth();
  const { fmtStamp } = useEventTime();
  const [fresh, setFresh] = useState<Freshness | null>(null);
  const [meta, setMeta] = useState<AboutMeta | null>(null);
  const refs = useReferences();
  // Tracked through the router rather than read once from window.location, so
  // following the link again from this page still scrolls.
  const { hash } = useLocation();

  useEffect(() => {
    (async () => {
      try {
        setFresh(await api<Freshness>("/metrics/freshness"));
      } catch {
        /* ignore */
      }
      try {
        setMeta(await api<AboutMeta>("/metrics/about"));
      } catch {
        /* ignore */
      }
    })();
  }, []);

  // The info tips on Prompt quality link to /about#methodology. The layout
  // resets the scrolling element to the top on every route change and knows
  // nothing about hashes, so the page scrolls itself — after the references
  // have arrived, since they are part of what the link is pointing at.
  useEffect(() => {
    if (hash !== `#${METHODOLOGY_ID}`) return;
    requestAnimationFrame(() =>
      document.getElementById(METHODOLOGY_ID)?.scrollIntoView({ behavior: "smooth", block: "start" }),
    );
  }, [hash, refs]);

  return (
    <div className="space-y-8">
      <div>
        <h1 className="text-2xl font-bold">About</h1>
        <p className="mt-1 text-sm text-slate-500 dark:text-slate-400">
          What this tool does, how fresh the data is, and how the figures are calculated.
        </p>
      </div>

      <div className="card p-6 text-sm leading-relaxed text-slate-600 dark:text-slate-300">
        <h3 className="mb-3 text-sm font-semibold text-slate-700 dark:text-slate-200">
          What this is
        </h3>
        {/* Collection widened to every Copilot app in issue #18 and the Usage
            page now reports on all of them (issue #13); the rest of the
            reporting is still Cowork only, on purpose, so this paragraph has to
            say both or it contradicts Methodology. */}
        <p>
          Microsoft Copilot Insights collects your tenant&rsquo;s Copilot interaction
          history from every Copilot app, and runs in your own environment — conversation
          prompts are assessed by your configured analysis deployment. <span className="font-medium">Usage</span> reports on
          all of those apps side by side. Adoption and conversation reports also cover
          multiple apps. Only user prompts are retained, not Copilot responses. Credit figures
          retain their stated scope; task outcomes and response-derived timing are unavailable.
          {/* Added by the reporting correction, not a rewrite of the sentences above: the
              collector stops keeping responses as soon as this build is deployed, but
              clearing what earlier collections already stored is a separate, separately
              approved operation. Without this line the paragraph reads as a claim that
              nothing is left anywhere, which is not true during that window. */}{" "}
          Responses collected before this change are cleared by a separate operation, so this
          describes what is collected and reported from now on.
        </p>
        {meta && (
          <p className="mt-4 text-sm text-slate-600 dark:text-slate-300">
            Version{" "}
            <span className="font-semibold text-slate-700 dark:text-slate-200">
              {meta.version}
            </span>{" "}
            · {buildStamp(meta.build_date, meta.build_time)}
          </p>
        )}
      </div>

      <div className="grid gap-5 sm:grid-cols-2 lg:grid-cols-3">
        <KpiCard label="Cowork tasks" value={fresh?.tasks.toLocaleString() ?? "—"} />
        <KpiCard label="Prompts" value={fresh?.prompts.toLocaleString() ?? "—"} />
        <KpiCard label="People" value={fresh?.users.toLocaleString() ?? "—"} />
      </div>

      <div className="card p-6">
        <h3 className="mb-3 text-sm font-semibold text-slate-700 dark:text-slate-200">
          Data freshness
        </h3>
        <dl className="grid gap-3 text-sm sm:grid-cols-2">
          <Row label="Earliest task" value={fmtDate(fresh?.earliest ?? null)} />
          <Row label="Most recent task" value={fmtDate(fresh?.latest ?? null)} />
          <Row label="Last run" value={fmtStamp(fresh?.last_run_at ?? null)} />
          <Row label="Last run status" value={lastRunStatus(fresh?.last_run_status)} />
        </dl>
      </div>

      <div
        id={METHODOLOGY_ID}
        // scroll-mt clears the sticky header when a link jumps here.
        className="card scroll-mt-20 p-6 text-sm leading-relaxed text-slate-600 dark:text-slate-300"
      >
        <h3 className="mb-3 text-sm font-semibold text-slate-700 dark:text-slate-200">
          Methodology
        </h3>
        <div className="mb-5 space-y-2 border-b border-slate-200 pb-5 dark:border-slate-700">
          <h4 className="text-sm font-semibold text-slate-700 dark:text-slate-200">Usage sources and prompt text</h4>
          <p>Usage and Where it&rsquo;s used use Interaction History until validated two-source reporting is activated. Source comparison identifies whether its figures are validation-only or active.</p>
          <p>Source comparison counts validated prompts found in History or Purview Audit, with exact overlaps counted once. Audit events and unresolved prompt candidates are separate measures, not extra prompts. App labels use exact matched audit hosts where available; missing or conflicting app evidence remains unconfirmed or uncertain.</p>
          <p>Available prompt text means original wording was collected, not that you have permission to read the wording. Metadata-only prompts have no invented text or quality score. Successful source reads do not guarantee all late records have arrived; later History can revise reporting dates.</p>
          {user?.can_view_org && <p><Link to="/source-comparison" className="font-medium text-brand-600 hover:underline dark:text-brand-500">Open Source comparison</Link> to see source overlap, content coverage and unread or refused accounts.</p>}
        </div>
        <ul className="list-inside list-disc space-y-2">
          <li>
            A <span className="font-medium">task</span> is one Cowork conversation: the
            interactions Microsoft Graph returns, grouped by their session, where the app
            Microsoft stamped on them is Cowork. Conversations from the other Copilot apps
            are collected too, and the <span className="font-medium">Usage</span> page
            counts every app with Cowork as one of them. Cowork-only sections are
            labelled separately; Source comparison shows the two-source validation population.
          </li>
          <li>
            <span className="font-medium">Prompts</span> are what the person (or a schedule
            acting for them) sent. Copilot responses and response quotations are not retained.
            Frustration and repeated/corrective requests are assessed from user prompts only;
            a corrective request is not proof that Copilot failed.
          </li>
          <li>
            Task outcomes, completion rates and response-derived timing are unavailable in this build.
            User prompts and the retained audit metadata are not used to invent these figures.
            Not available is not a zero or a successful result.
          </li>
          <li>
            A <span className="font-medium">follow-up</span> is a second prompt in the
            same task. <span className="font-medium">Adoption</span> is the share of
            Copilot-licensed people with at least one task in the period.
          </li>
          <li>
            <span className="font-medium">Tools, models, files and approvals</span>{" "}
            come from the Purview audit log (Copilot interaction records for Cowork),
            matched to tasks by conversation. The audit log can lag activity by up to a
            day, so recent tasks may show as &ldquo;not yet matched&rdquo;. Internal
            planning steps are counted but not charted, and the same model or tool under
            different spellings is counted once.
          </li>
          <li>
            A <span className="font-medium">schedule</span> is recognised from its runs: the
            same opening brief, from the same person, at a regular cadence and a consistent
            time (checked in the configured time zone and in UTC, so daylight saving changes
            don&rsquo;t break it). Labels are recalculated after every collection, so a
            schedule&rsquo;s first run is relabelled once its second arrives. The task in
            which a schedule was set up is found from the audit log.
          </li>
          <li>
            <span className="font-medium">Working time</span> is not available. Gaps between
            user prompts do not measure how long Copilot worked.
          </li>
          <li>
            Runs that found nothing and their credit cost are not available. Other wastage
            findings use retained prompt and audit metadata; missing answers do not establish
            an empty run, a failure or a successful result.
          </li>
          <li>
            Dates are UTC days. Collection re-reads the two hours before each
            watermark. This overlap can recover some late records, but does not
            guarantee that every delayed record is collected.
          </li>
          <li>
            The <span className="font-medium">brief score</span> comes from your Azure
            OpenAI deployment judging the person&rsquo;s own words against seven levers — goal,
            context, sources, expectation, deliverable, guardrails and done criteria. For each
            lever it answers three yes/no checks — is it there, is it specific, could someone act
            on it — and is never asked for a number; each lever is rated 0 to 3 from how many of
            those checks passed in order. Levers a task didn&rsquo;t need (a quick question needs
            no guardrails) are marked{" "}
            <span className="font-medium">not applicable</span>; the score out of 10 is calculated
            from the rest, with the goal counting double. Whether the guardrails lever applies is
            decided from the audit record of what the task actually did, not by the model.
            The Brief score judges user prompts, not Copilot responses.
          </li>
          <li>
            Briefs people typed and schedule setups are scored. A schedule&rsquo;s runs carry a
            brief Cowork wrote, so only the latest run of each is sent — classified, not scored —
            and test activity is never sent. A task is re-sent only when it changes.
          </li>
          <li>
            <span className="font-medium">Use cases</span> group each task&rsquo;s label into one
            catalogue, so the same work done by different people counts once; scheduled runs count
            towards their schedule&rsquo;s use case. <span className="font-medium">Trend</span>{" "}
            compares people using it in the last four weeks with the four before.
          </li>
          <li>
            An <span className="font-medium">opportunity</span> is a use case done separately by at
            least the number of people set in Settings, test activity excluded. Azure OpenAI
            recommends how it could be delivered once, from the evidence — starting with whose data
            the work reads, because an agent built once can&rsquo;t act on everyone&rsquo;s own
            mailbox. Recommendations are suggestions for a conversation, not a plan.
          </li>
          <li>
            <span className="font-medium">Credits</span> come from the admin-centre Copilot Credits export,
            per person per day. Below person level they&rsquo;re an estimate: each person&rsquo;s credits for
            a day are shared equally between the tasks they started that day. They used to be shared by how long Cowork worked
            on each task, which was read from Copilot&rsquo;s replies; those replies are no longer reported, so an older
            figure recorded that way is kept as it was recorded and labelled historical rather than
            presented as today&rsquo;s estimate. When a
            per-service export for the same period has a Cowork row, everyone&rsquo;s credits are scaled down
            to it, because the per-person figure can include other Copilot services.
          </li>
          <li>
            <span className="font-medium">Money</span> uses the price per credit in Settings or, if that&rsquo;s
            blank, the price implied by Copilot spend in Azure divided by pay-as-you-go credits for the same
            months, or else Microsoft&rsquo;s pay-as-you-go list price of US$0.01 a credit.{" "} <span className="font-medium">Azure spend</span> is daily actual cost per resource group and
            meter category; the last few days are re-read on every collection because cost restates as it settles.
          </li>
        </ul>

        {/* Inside Methodology on purpose: the About page has a fixed set of
            blocks (docs/ui-standard.md → About page), and where the scoring
            comes from is part of how it is worked out, not a subject of its
            own. Left out entirely when the list could not be read, rather than
            shown as an empty heading. */}
        {refs && refs.count > 0 && (
          <div className="mt-6 border-t border-slate-200 pt-5 dark:border-slate-700">
            <div className="flex flex-wrap items-baseline justify-between gap-2">
              <h4 className="text-sm font-semibold text-slate-700 dark:text-slate-200">
                Where this comes from
              </h4>
              <span className="text-xs text-slate-500 dark:text-slate-400">
                {refs.count} sources
                {refs.checked && ` · checked ${fmtDate(refs.checked)}`}
              </span>
            </div>
            <p className="mt-1">
              The brief score and the coaching follow published guidance and research, not
              house opinion. Every source is listed here so you can read what the scoring
              rests on and disagree with it.
            </p>
            {refs.groups
              .filter((g) => g.references.length > 0)
              .map((g) => (
                <div key={g.key}>
                  <h5 className="mt-4 text-xs font-semibold uppercase tracking-wide text-slate-500 dark:text-slate-400">
                    {g.label}{" "}
                    <span className="font-normal normal-case tracking-normal">
                      ({g.references.length})
                    </span>
                  </h5>
                  <ul className="mt-2 grid gap-x-8 gap-y-1.5 md:grid-cols-2">
                    {g.references.map((r) => (
                      <li key={r.id}>
                        <a
                          href={r.url}
                          target="_blank"
                          rel="noopener noreferrer"
                          className="text-brand-600 hover:underline dark:text-brand-500"
                        >
                          {r.title}
                        </a>{" "}
                        <span className="text-xs text-slate-500 dark:text-slate-400">
                          — {r.publisher}
                        </span>
                      </li>
                    ))}
                  </ul>
                </div>
              ))}
          </div>
        )}
      </div>

      <SuiteBlock />

      <div className="card flex items-center gap-4 p-6">
        <img
          src="/loryan-cyborg.png"
          alt="Loryan Strant"
          className="h-16 w-16 rounded-full object-cover"
        />
        <div>
          <div className="text-xs uppercase tracking-wide text-slate-400">
            Created by
          </div>
          <a
            href="https://www.loryanstrant.com"
            target="_blank"
            rel="noopener noreferrer"
            className="text-lg font-semibold text-brand-600 hover:underline dark:text-brand-500"
          >
            Loryan Strant
          </a>
          <div className="mt-1">
            <a
              href={OWN_REPO_URL}
              target="_blank"
              rel="noopener noreferrer"
              className="inline-flex items-center gap-1.5 text-sm text-slate-500 hover:text-brand-600 hover:underline dark:text-slate-400 dark:hover:text-brand-500"
            >
              <svg viewBox="0 0 16 16" aria-hidden="true" className="h-4 w-4 fill-current">
                <path d="M8 0C3.58 0 0 3.58 0 8c0 3.54 2.29 6.53 5.47 7.59.4.07.55-.17.55-.38 0-.19-.01-.82-.01-1.49-2.01.37-2.53-.49-2.69-.94-.09-.23-.48-.94-.82-1.13-.28-.15-.68-.52-.01-.53.63-.01 1.08.58 1.23.82.72 1.21 1.87.87 2.33.66.07-.52.28-.87.51-1.07-1.78-.2-3.64-.89-3.64-3.95 0-.87.31-1.59.82-2.15-.08-.2-.36-1.02.08-2.12 0 0 .67-.21 2.2.82.64-.18 1.32-.27 2-.27.68 0 1.36.09 2 .27 1.53-1.04 2.2-.82 2.2-.82.44 1.1.16 1.92.08 2.12.51.56.82 1.27.82 2.15 0 3.07-1.87 3.75-3.65 3.95.29.25.54.73.54 1.48 0 1.07-.01 1.93-.01 2.2 0 .21.15.46.55.38A8.01 8.01 0 0 0 16 8c0-4.42-3.58-8-8-8z" />
              </svg>
              View on GitHub
            </a>
          </div>
        </div>
      </div>

      <div className="text-xs text-slate-400 dark:text-slate-500">
        MIT-licensed. Community project — no Microsoft support agreement or SLA.
      </div>
    </div>
  );
}

function Row({ label, value }: { label: string; value: string }) {
  return (
    <div className="flex items-center justify-between border-b border-slate-100 pb-2 dark:border-slate-700">
      <dt className="text-slate-500 dark:text-slate-400">{label}</dt>
      <dd className="font-medium text-slate-800 dark:text-slate-100">{value}</dd>
    </div>
  );
}

