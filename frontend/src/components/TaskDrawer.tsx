import { useEffect, useState } from "react";
import { createPortal } from "react-dom";
import { api } from "../api/client";
import type { TaskAnalysisDetail, TaskAuditDetail, TaskDetail, TaskKind, TaskMessage } from "../api/types";
import {
  FUNCTION_LABEL,
  LEVERS,
  LeverBar,
  PromptCaption,
  PromptFlags,
  SOURCE_LABEL,
  ScoreTag,
  SentimentTag,
  TASK_TYPE_LABEL,
  label,
  scoreBand,
} from "../lib/analysis";
import { useEventTime } from "../auth/AuthContext";
import { fmtCreditsMoney } from "../lib/format";
import {
  LEGACY_NOTES_WITHHELD,
  NOTES_UNVERIFIED_WITHHELD,
  notesProvenance,
  UNAVAILABLE,
} from "../lib/promptsOnly";
import { useCreditPrice } from "../lib/useCreditPrice";
import { KIND_LABEL } from "../lib/kinds";
import { promptEvidenceQuotes, promptMessages } from "../lib/promptPrivacy";
import RestrictedText from "./RestrictedText";
import SourceNote from "./SourceNote";
import { promptTextUnavailable } from "../lib/contentAvailability";

const LONG = 600;

function MessageText({ text }: { text: string }) {
  const [open, setOpen] = useState(text.length <= LONG);
  const shown = open ? text : `${text.slice(0, LONG).trimEnd()}…`;
  return (
    <div>
      <div className="break-words text-sm leading-relaxed text-slate-700 dark:text-slate-200">
        <div className="whitespace-pre-wrap">{shown}</div>
      </div>
      {text.length > LONG && (
        <button
          type="button"
          onClick={() => setOpen((v) => !v)}
          className="mt-2 text-xs font-medium text-brand-600 hover:underline dark:text-brand-400"
        >
          {open ? "Show less" : `Show all ${text.length.toLocaleString()} characters`}
        </button>
      )}
    </div>
  );
}

function groupTools(audit: TaskAuditDetail) {
  const groups = new Map<string, string[]>();
  for (const t of audit.tools) {
    const list = groups.get(t.group) ?? [];
    list.push(t.uses > 1 ? `${t.label} ×${t.uses}` : t.label);
    groups.set(t.group, list);
  }
  return [...groups.entries()];
}

/** Approval outcome as words, never colour alone. */
function approvalOutcome(a: TaskAuditDetail["approvals"][number]): string {
  const parts: string[] = [];
  if (a.requested) parts.push(`asked ${a.requested}×`);
  if (a.granted_always) parts.push("● allowed always");
  if (a.granted_once) parts.push("● allowed once");
  if (a.reused_grant) parts.push(`◐ covered by an earlier grant${a.reused_grant > 1 ? ` ×${a.reused_grant}` : ""}`);
  if (a.preempted) parts.push("○ superseded");
  if (a.denied) parts.push("○ declined");
  return parts.join(" · ") || "—";
}

function UsedPanel({ audit }: { audit: TaskAuditDetail | null }) {
  if (!audit) {
    return (
      <div className="rounded-xl border border-dashed border-slate-300 p-4 text-sm text-slate-500 dark:border-slate-600 dark:text-slate-400">
        <span aria-hidden>○ </span>
        Not yet matched to the audit log. Tools, model, files and approvals appear
        once Purview has recorded this task — usually within a day.
      </div>
    );
  }
  const created = audit.files.filter((f) => f.direction === "created");
  const read = audit.files.filter((f) => f.direction !== "created");
  return (
    <div className="space-y-4 rounded-xl border border-slate-200 p-4 dark:border-slate-700">
      <div className="text-xs font-semibold uppercase tracking-wide text-slate-400">
        What Cowork used
      </div>
      <div className="flex flex-wrap gap-2">
        {audit.models.map((m) => (
          <Chip key={m.key} label="Model" value={m.label} />
        ))}
        <Chip label="Tool calls" value={String(audit.tool_calls)} />
        {audit.used_skills && <Chip label="Skills" value="Used" />}
        {audit.used_subagents && <Chip label="Sub-agents" value="Used" />}
        {audit.set_up_schedule && <Chip label="Schedule" value="Set up here" />}
      </div>
      {audit.tools.length > 0 && (
        <dl className="grid gap-x-6 gap-y-2 text-sm sm:grid-cols-[10rem_1fr]">
          {groupTools(audit).map(([group, labels]) => (
            <div key={group} className="contents">
              <dt className="font-medium text-slate-600 dark:text-slate-300">{group}</dt>
              <dd className="text-slate-600 dark:text-slate-300">{labels.join(" · ")}</dd>
            </div>
          ))}
        </dl>
      )}
      {(created.length > 0 || read.length > 0) && (
        <div className="space-y-1 text-sm">
          {created.length > 0 && (
            <div className="text-slate-600 dark:text-slate-300">
              <span className="font-medium">Created:</span>{" "}
              {created.map((f) => f.name.replace(/^output\//i, "")).join(" · ")}
            </div>
          )}
          {read.length > 0 && (
            <div className="text-slate-600 dark:text-slate-300">
              <span className="font-medium">Read or given:</span>{" "}
              {read.map((f) => f.name.replace(/^input\//i, "")).join(" · ")}
            </div>
          )}
        </div>
      )}
      {audit.approvals.length > 0 && (
        <div className="space-y-1 text-sm">
          <div className="font-medium text-slate-600 dark:text-slate-300">Approvals</div>
          <ul className="space-y-1">
            {audit.approvals.map((a) => (
              <li key={a.action} className="text-slate-600 dark:text-slate-300">
                {a.label} <span className="text-slate-400">— {approvalOutcome(a)}</span>
              </li>
            ))}
          </ul>
        </div>
      )}
    </div>
  );
}

function Chip({ label, value }: { label: string; value: string }) {
  return (
    <span className="inline-flex items-center gap-1.5 rounded-full bg-slate-100 px-3 py-1 text-xs text-slate-600 dark:bg-slate-700 dark:text-slate-300">
      <span className="font-medium text-slate-400 dark:text-slate-400">{label}</span>
      {/* A figure nothing can measure any more is kept in its place and dimmed,
          never bold: the chip has to read as a gap rather than as a value. */}
      <span className={value === UNAVAILABLE ? "text-slate-400 dark:text-slate-500" : "font-semibold"}>
        {value}
      </span>
    </span>
  );
}

function AnalysisPanel({ analysis, kind }: { analysis: TaskAnalysisDetail | null; kind: TaskKind | null }) {
  if (!analysis) {
    return (
      <div className="rounded-xl border border-dashed border-slate-300 p-4 text-sm text-slate-500 dark:border-slate-600 dark:text-slate-400">
        <span aria-hidden>○ </span>
        Not analysed yet. Each collection sends new and changed tasks to your Azure
        OpenAI deployment for a brief score and a coaching tip.
      </div>
    );
  }
  if (analysis.status === "failed") {
    return (
      <div className="rounded-xl border border-dashed border-slate-300 p-4 text-sm text-slate-500 dark:border-slate-600 dark:text-slate-400">
        <span aria-hidden>○ </span>
        The last attempt to analyse this task failed; the next run tries again.
        {analysis.error && <span className="mt-1 block text-xs text-slate-400">{analysis.error}</span>}
      </div>
    );
  }
  // A half circle and not a cross: nothing went wrong here and there is no
  // fault to go hunting for, which is the same reason Run history marks a
  // throttled run ◐ rather than ✕ (standards/ux.md — shapes and words).
  if (analysis.status === "language_not_validated") {
    return (
      <div className="rounded-xl border border-dashed border-slate-300 p-4 text-sm text-slate-500 dark:border-slate-600 dark:text-slate-400">
        <span aria-hidden>◐ </span>
        {analysis.language_name
          ? `Not scored: this brief is in ${analysis.language_name}, and the Brief score has only been checked in English.`
          : "Not scored: the characters show this brief wasn't written in English, and the Brief score has only been checked in English."}
        <span className="mt-1 block text-xs text-slate-400">
          {analysis.language_basis === "locale"
            ? "Read from the language the person's Copilot was set to, not from the wording."
            : "Read from the characters in the brief itself."}{" "}
          Scoring it anyway would be a guess, so nothing was sent to the model.
        </span>
      </div>
    );
  }
  const a = analysis;
  // What the model read, as the row actually states it. The prose is shown
  // ONLY on a row that proves the prompt was all the model had: a row that
  // names Copilot's answer, and equally a row that says nothing at all, holds
  // its notes back (`lib/promptsOnly.ts`). The ratings stay either way — they
  // rate the brief the person typed, which is what this build keeps.
  const provenance = notesProvenance(a);
  // The explanation only stands in for notes that exist: on a row the model
  // never wrote prose for, "the written notes are not shown" invents notes
  // that never existed.
  const hasNotes = Boolean(a.notes_withheld || a.summary || a.insight || a.coaching_tip || a.better_prompt);
  const withheldNotes = provenance !== "prompt_only" && hasNotes;
  // Two different statements, never interchanged. One says the answer was read,
  // because the row records that; the other says only that this build cannot
  // confirm the prompt was all there was.
  const withheldReason =
    provenance === "response_visible" ? LEGACY_NOTES_WITHHELD : NOTES_UNVERIFIED_WITHHELD;
  return (
    <div className="space-y-4 rounded-xl border border-slate-200 p-4 dark:border-slate-700">
      <div className="flex flex-wrap items-baseline justify-between gap-2">
        <div className="text-xs font-semibold uppercase tracking-wide text-slate-400">
          How it went
        </div>
        {a.from_schedule && (
          <div className="text-xs text-slate-400">From another run of this schedule</div>
        )}
      </div>
      {withheldNotes ? (
        <p className="rounded-lg border border-dashed border-slate-300 p-3 text-sm text-slate-500 dark:border-slate-600 dark:text-slate-400">
          <span aria-hidden>◐ </span>
          {withheldReason}
        </p>
      ) : (
        a.summary && <p className="text-sm text-slate-700 dark:text-slate-200">{a.summary}</p>
      )}
      <div className="text-sm">
        <span className="font-medium text-slate-600 dark:text-slate-300">How they sounded: </span>
        <SentimentTag sentiment={a.sentiment} />
      </div>
      <div className="flex flex-wrap gap-2">
        {a.use_case && <Chip label="Use case" value={a.use_case} />}
        <Chip label="Type" value={label(TASK_TYPE_LABEL, a.task_type)} />
        <Chip label="Function" value={label(FUNCTION_LABEL, a.business_function)} />
        <Chip label="Complexity" value={a.complexity ? a.complexity[0].toUpperCase() + a.complexity.slice(1) : "Not recorded"} />
        {a.data_sources.length > 0 && (
          <Chip label="Looked in" value={a.data_sources.map((s) => label(SOURCE_LABEL, s)).join(", ")} />
        )}
        {a.destinations.length > 0 && (
          <Chip label="Delivered to" value={a.destinations.map((s) => label(SOURCE_LABEL, s)).join(", ")} />
        )}
      </div>
      {/* The model used to judge how the task turned out, and say why, from
          Cowork's final answer. The answer is not kept, so the row stays where
          it was and says it cannot be measured — not "Unclear", which would
          read as a verdict somebody reached (`lib/promptsOnly.ts`). */}
      {!a.from_schedule && (
        <div className="text-sm">
          <span className="font-medium text-slate-600 dark:text-slate-300">Outcome: </span>
          <span className="text-slate-400 dark:text-slate-500">{UNAVAILABLE}</span>
          <span className="text-slate-500 dark:text-slate-400">
            {" "}
            — this report uses user prompts only, so how this task turned out is no
            longer reported.
          </span>
        </div>
      )}
      {!withheldNotes && a.insight && (
        <div className="rounded-lg border border-slate-200 bg-slate-50 p-3 text-sm text-slate-700 dark:border-slate-700 dark:bg-slate-900/40 dark:text-slate-200">
          <div className="mb-1 text-xs font-semibold uppercase tracking-wide text-slate-400">
            What this says about adoption
          </div>
          {a.insight}
        </div>
      )}

      {a.scored ? (
        <div className="space-y-3 border-t border-slate-100 pt-4 dark:border-slate-700">
          <div className="flex items-baseline gap-3">
            <span className="text-sm font-medium text-slate-600 dark:text-slate-300">Brief score</span>
            <span className="text-lg">
              <ScoreTag score={a.score} />
            </span>
            <span className={`text-sm ${scoreBand(a.score).cls}`}>{scoreBand(a.score).word}</span>
          </div>
          <div className="space-y-1.5">
            {LEVERS.map((lever) => (
              <LeverBar key={lever} lever={lever} value={a.levers[lever]} weakest={lever === a.weakest_lever} />
            ))}
          </div>
          {!withheldNotes && a.coaching_tip && (
            <div className="rounded-lg bg-brand-50 p-3 text-sm text-slate-700 dark:bg-brand-900/20 dark:text-slate-200">
              <span className="font-semibold text-brand-700 dark:text-brand-300">Tip: </span>
              {a.coaching_tip}
            </div>
          )}
          {!withheldNotes && a.better_prompt && (
            <details className="text-sm">
              <summary className="cursor-pointer font-medium text-brand-600 dark:text-brand-400">
                A stronger way to brief it
              </summary>
              <div className="mt-2 whitespace-pre-wrap rounded-lg border border-slate-200 p-3 text-slate-700 dark:border-slate-700 dark:text-slate-200">
                {a.better_prompt}
              </div>
            </details>
          )}
          {a.sensitive_info && (
            <div className="text-xs text-amber-700 dark:text-amber-400">
              <span aria-hidden>◐ </span>
              The brief included personal or confidential details.
            </div>
          )}
        </div>
      ) : (
        <p className="text-xs text-slate-400 dark:text-slate-500">
          {kind === "scheduled" || kind === "likely_scheduled"
            ? "Not scored: Cowork wrote this run's brief when the schedule was set up. The brief you typed is scored on the task that set it up."
            : "Not scored: Cowork wrote this brief."}
        </p>
      )}
      <p className="text-xs text-slate-400 dark:text-slate-500">
        {/* What the model actually read, which is not the same sentence on
            every row: this build sends the prompts and the audit details, and a
            row recorded before the correction was sent Copilot's answer as
            well. Saying "from the user prompts" over a legacy row would be
            false about how its ratings were reached — and so would saying it
            over a row that never recorded what it was judged from, which is
            why that one claims neither. */}
        {a.model === "demo"
          ? "A sample analysis from the demo data — no model was called."
          : provenance === "response_visible"
            ? `Judged by ${a.model ?? "Azure OpenAI"} under the earlier method, which allowed Copilot answers as context.`
            : provenance === "prompt_only"
              ? `Judged by ${a.model ?? "Azure OpenAI"} from the user prompts and available audit details.`
              : `Judged by ${a.model ?? "Azure OpenAI"}; what this analysis was judged from is not recorded.`}{" "}
        Levers marked &ldquo;Not applicable&rdquo; didn&rsquo;t apply to this task and
        don&rsquo;t count towards the score.
      </p>
    </div>
  );
}

/**
 * What the prompts contained, for a viewer who may not read the prompts.
 *
 * A governance flag is three integers and an enum: it says a prompt looked
 * like it named somebody, and never who. That is why `api/redact.py` leaves
 * the judgement alone for an organisation viewer without the prompt reader
 * role while blanking the wording — so the locked panel is FOLLOWED by the
 * judgements rather than standing in for them. Hiding these here would have
 * withheld the one thing a governance reviewer is meant to see.
 *
 * Numbered by position among the prompts, not among the judged ones, so
 * "Prompt 3" means the third thing the person typed. A prompt with nothing
 * flagged shows no badge, and a prompt that was never judged — a brief Cowork
 * wrote itself — gets no row at all, which is not the same as a clean one.
 */
function FrictionCaption({ finding, hidden = false }: { finding: TaskMessage["friction"]; hidden?: boolean }) {
  if (!finding) return null;
  const word = (value: string) => value === "present" ? "▲ Detected" : value === "absent" ? "○ Not detected" : "◐ Not assessable";
  const quotes = hidden ? [] : promptEvidenceQuotes(finding.evidence);
  return <div className="mt-2 space-y-1 text-xs text-slate-600 dark:text-slate-300">
    <p>Frustration: {word(finding.frustration)} · Corrective instruction: {word(finding.correction)}</p>
    <p className="muted">Model assessment, separate from your Brief score. Not a performance rating or proof that Copilot failed.</p>
    {quotes.length > 0 && <details><summary className="cursor-pointer text-brand-600 dark:text-brand-400">Evidence from user prompts</summary>
      <ul className="mt-2 space-y-1">{[...new Set(quotes)].map((quote, i) => <li key={i} className="whitespace-pre-wrap border-l-2 border-slate-300 pl-2 dark:border-slate-600">{quote}</li>)}</ul>
    </details>}
  </div>;
}

function HiddenJudgements({ messages }: { messages: TaskMessage[] }) {
  const prompts = messages.filter((m) => m.kind === "prompt");
  if (!prompts.some((m) => m.judgement || m.friction)) return null;
  return (
    <div className="space-y-3 rounded-xl border border-slate-200 p-4 dark:border-slate-700">
      <div>
        <div className="text-xs font-semibold uppercase tracking-wide text-slate-400">
          What the prompts contained
        </div>
        <p className="mt-1 text-xs text-slate-400 dark:text-slate-500">
          The wording is hidden; what the model found in it names nobody.
        </p>
      </div>
      <ol className="space-y-2">
        {prompts.map((m, i) =>
          m.judgement || m.friction ? (
            <li
              key={m.message_id}
              className="flex flex-wrap items-center gap-x-3 gap-y-1 border-t border-slate-100 pt-2 first:border-0 first:pt-0 dark:border-slate-700"
            >
              <span className="text-xs font-semibold uppercase tracking-wide text-brand-700 dark:text-brand-300">
                Prompt {i + 1}
              </span>
              {m.judgement && <><PromptCaption judgement={m.judgement} /><PromptFlags judgement={m.judgement} /></>}
              <FrictionCaption finding={m.friction} hidden />
            </li>
          ) : null,
        )}
      </ol>
    </div>
  );
}

/**
 * One conversation as a slide-over panel: user prompts and follow-ups only.
 */
export default function TaskDrawer({
  taskId,
  onClose,
  personal = false,
}: {
  taskId: string;
  onClose: () => void;
  // Read through the personal endpoint, which confirms the task belongs to the
  // signed-in person. The organisation endpoint is gated, so someone without
  // org access could not open their own task through it.
  personal?: boolean;
}) {
  const { fmtDateTime } = useEventTime();
  const [detail, setDetail] = useState<TaskDetail | null>(null);
  const [error, setError] = useState(false);
  const price = useCreditPrice();

  useEffect(() => {
    let cancelled = false;
    setDetail(null);
    setError(false);
    (async () => {
      try {
        const base = personal ? "/metrics/me/tasks" : "/metrics/tasks";
        const d = await api<TaskDetail>(`${base}/${encodeURIComponent(taskId)}`);
        if (!cancelled) setDetail(d);
      } catch {
        if (!cancelled) setError(true);
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [taskId, personal]);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && onClose();
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);

  const task = detail?.task;
  const prompts = detail ? promptMessages(detail.messages) : [];
  // Wording withheld from an organisation viewer without the prompt reader
  // role. The messages still arrive, with no text in them, so the locked panel
  // stands where they would have been rather than a column of empty bubbles
  // (issue #19, docs/specs/access-model.md).
  const hidden = detail?.text_hidden ?? false;
  const textUnavailable = !!task && promptTextUnavailable(task);

  // Portalled to <body>: rendered in place, the panel inherits whatever spacing
  // its page applies to children (space-y-* adds a top margin) and shifts down.
  return createPortal(
    <div className="fixed inset-0 z-40 flex justify-end" role="dialog" aria-modal="true" aria-label="Task detail">
      <button
        type="button"
        aria-label="Close task detail"
        className="absolute inset-0 bg-slate-900/40"
        onClick={onClose}
      />
      <div className="relative flex h-full w-full max-w-3xl flex-col bg-white shadow-xl dark:bg-slate-800">
        <div className="flex items-start justify-between gap-4 border-b border-slate-200 px-6 py-5 dark:border-slate-700">
          <div className="min-w-0">
            <div className="text-xs font-semibold uppercase tracking-wide text-slate-400">
              {task?.is_cowork === false ? "Conversation" : "Cowork task"}
            </div>
            <h2 className="mt-1 line-clamp-2 text-lg font-semibold text-slate-900 dark:text-slate-100">
              {textUnavailable ? "Prompt text not available" : hidden && !task?.title ? (
                <RestrictedText
                  variant="inline"
                  prompts={task?.prompt_count}
                  words={task?.word_count}
                />
              ) : (
                task?.title || "Task detail"
              )}
            </h2>
            {task?.user_name && (
              <div className="mt-0.5 text-sm text-slate-500 dark:text-slate-400">
                {task.user_name}
                {task.department ? ` · ${task.department}` : ""}
              </div>
            )}
          </div>
          <button type="button" onClick={onClose} className="btn-secondary shrink-0">
            Close
          </button>
        </div>

        <div className="flex-1 space-y-5 overflow-y-auto px-6 py-5">
          {!detail && !error && <div className="muted text-sm">Loading task…</div>}
          {error && (
            <div className="muted text-sm">
              This task couldn&rsquo;t be loaded. It may have been removed, or it
              isn&rsquo;t one you can see.
            </div>
          )}

          {task && (
            <div className="flex flex-wrap gap-2">
              {task.kind && <Chip
                label="Type"
                value={`${KIND_LABEL[task.kind]}${task.schedule_label ? ` · ${task.schedule_label}` : ""}`}
              />}
              <Chip label="Started" value={fmtDateTime(task.started_at)} />
              {/* Three chips used to follow Started: how long Cowork worked,
                  how long it waited, and whether the run found anything. All
                  three came from the timing and the wording of Copilot's
                  replies. Working time keeps its chip so the row does not
                  quietly shrink; the other two have no honest value at all,
                  and the note further down says so. */}
              <Chip label="Active" value={UNAVAILABLE} />
              {task.off_hours && <Chip label="When" value="Outside working hours" />}
              {task.excluded && <Chip label="Excluded" value="Test activity" />}
              <Chip label="Prompts" value={String(task.prompt_count)} />
              {/* Every per-task credit figure is an estimate, so the chip is
                  always labelled "Est. credits" and never plainly "Credits".
                  There is no per-task measurement to be had: Microsoft reports
                  credits per billing session, and the only figures it measures
                  are the organisation's funding and balance on the Cost page.

                  Which kind of estimate is said in words beside the chip. An
                  equal share is this person's credits for that one day divided
                  between their tasks dated that day; an older estimate is an
                  amount stored before the prompts-only correction, shown
                  exactly as it was recorded. The two are never shown as the
                  same thing (8c.1, 8c.2). A null figure means the day's
                  billing was not collected — unknown, never nought — so the
                  chip is absent rather than showing a zero. */}
              {task.credits != null && (
                <>
                  <Chip
                    label="Est. credits"
                    value={fmtCreditsMoney(task.credits, price).replace(/ credits?/, "")}
                  />
                  {/* The two historical bases arrive under their own names and
                      read the same to a person: both shared a day out using
                      Copilot's reply times, so both are history. A basis this
                      build has never heard of says nothing at all rather than
                      guessing which of the two it resembles. */}
                  {task.credits_basis === "apportioned_equally" ? (
                    <span className="self-center text-xs text-slate-400 dark:text-slate-500">
                      an equal share of that day&rsquo;s credits
                    </span>
                  ) : task.credits_basis === "matched_by_time" ||
                    task.credits_basis === "apportioned_by_working_time" ? (
                    <span className="self-center text-xs text-slate-400 dark:text-slate-500">
                      an older estimate, shown as it was recorded
                    </span>
                  ) : null}
                </>
              )}
            </div>
          )}

          {task?.credits_note && (
            <p className="text-xs text-slate-400 dark:text-slate-500">{task.credits_note}</p>
          )}

          {textUnavailable && <SourceNote>Prompt text not available. Metadata-only prompts are not scored or sent for analysis.</SourceNote>}

          {detail && task && !textUnavailable && <AnalysisPanel analysis={detail.analysis ?? null} kind={task.kind} />}

          {detail && (!textUnavailable || detail.audit) && <UsedPanel audit={detail.audit} />}

          {task && !textUnavailable && (
            <p className="text-xs text-slate-400 dark:text-slate-500">
              This report uses user prompts only. How long Cowork worked and how the task
              turned out were both read from Copilot&rsquo;s answer, so neither is reported
              any more; the gaps between prompts do not stand in for them.
            </p>
          )}

          {hidden ? (
            <>
              <RestrictedText
                prompts={task?.prompt_count}
                words={task?.word_count}
              />
              {detail && <HiddenJudgements messages={detail.messages} />}
              {detail?.messages.some((m) => promptTextUnavailable(m)) && <SourceNote>Some prompts have no collected wording: Prompt text not available.</SourceNote>}
            </>
          ) : (
            <ol className="space-y-3">
              {prompts.map((m) => (
                <li key={m.message_id} className="rounded-xl border border-brand-200 bg-brand-50 p-4 dark:border-brand-900/50 dark:bg-brand-900/20">
                  <div className="mb-2 flex items-center justify-between gap-3 text-xs">
                    <span className="font-semibold uppercase tracking-wide text-brand-700 dark:text-brand-300">Prompt</span>
                    <span className="text-slate-400 dark:text-slate-500">{fmtDateTime(m.created_at)}</span>
                  </div>
                  {(m.source_status || m.app_name || m.app_status || m.time_basis) && (
                    <p className="mb-2 text-xs muted">{[m.source_status, m.app_name, m.app_status, m.time_basis].filter(Boolean).join(" · ")}</p>
                  )}
                  {promptTextUnavailable(m) ? (
                    <p className="text-sm text-slate-500 dark:text-slate-400">Prompt text not available</p>
                  ) : <MessageText text={m.text ?? ""} />}
                  {m.attachment_count > 0 && <div className="mt-2 text-xs text-slate-400 dark:text-slate-500">{m.attachment_count} attachment{m.attachment_count === 1 ? "" : "s"}</div>}
                  <FrictionCaption finding={m.friction} />
                  {m.judgement && <div className="mt-2 space-y-1.5"><PromptFlags judgement={m.judgement} /><PromptCaption judgement={m.judgement} /></div>}
                </li>
              ))}
            </ol>
          )}
        </div>
      </div>
    </div>,
    document.body,
  );
}
