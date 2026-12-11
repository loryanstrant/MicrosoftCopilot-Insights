"""Azure OpenAI analysis of what people wrote to Copilot, in every app.

One structured call per conversation, judging how well the person briefed
Copilot, what kind of work it was, and what each prompt they typed contains
(:mod:`shared.governance`). In ``split`` mode the governance half is a second,
separable call.

**The judge sees prompts and nothing else.** What Copilot replied is not stored
by this product (``docs/specs/prompts-only-retention.md``), so there is no final
answer in the payload, no clarifying question paired with a reply, and no
outcome: a brief is judged as it was written, which is what the Brief score was
always a measure of.

Two things are judged, by two prompts (:data:`MODES`):

* a **Cowork task** — the brief somebody delegated, the later prompts they
  typed, and the audit record of what Cowork did. Seven levers;
* a **chat conversation** — a prompt somebody typed to Copilot Chat or to a
  Copilot inside Word, Excel, Outlook or Teams. Four levers.

The deterministic analysis in :mod:`worker.derive` decides *which* Cowork tasks
are worth a call at all:

* typed tasks and schedule setups are analysed and **scored** — the brief is
  the person's own words;
* a schedule's runs all receive the same brief, rewritten by Cowork, so only
  its most recent run is analysed, and it is **classified but not scored**;
* tasks marked as test activity are skipped.

Each analysis records a hash of what the model saw. A conversation is sent again
only when that changes (a later prompt arrived, the audit log caught up), so
re-runs never pay twice for the same result.

A judgement made before this product stopped storing replies is marked
``legacy_basis = 'response_visible'`` **by the migration that deploys this
change**, not by the cleanup that comes later: the prompt versions move the
moment this code ships, so the marker has to be on every stored row before any
scheduled run can see them, or the first run after the deployment would judge
the tenant's whole history again and bill for it. An ordinary run leaves a
marked row alone: its score stands, and removing evidence is not a reason to pay
to judge the tenant again. :data:`shared.config.Settings.analysis_rejudge_legacy`
is the deliberate act that revisits those rows.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
from collections import defaultdict
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from typing import Any, Protocol

from sqlalchemy import delete, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from shared import governance as gov
from shared.chunks import in_chunks
from shared.config import settings
from shared.diagnostics import safe_error
from shared.language import NOT_VALIDATED_STATUS, is_validated, read_language
from shared.llm import DEFAULT_MODEL, RateLimited, looks_rate_limited, retry_after_seconds
from shared.models import (
    AppConfig,
    JobRun,
    Message,
    MessageAnalysis,
    Conversation,
    ConversationAnalysis,
    ConversationApproval,
    ConversationAudit,
    ConversationFile,
    ConversationInsight,
    ConversationTool,
)
from shared.tools import approval_label
from shared.upsert import bulk_upsert
from worker import brief_quality as bq
from worker.aoai import build_provider
from worker.brief_quality import LEVERS
from worker.ingest import SessionFactory
from worker.transforms import ORIGIN_SYSTEM

logger = logging.getLogger("worker.analysis")

#: The two things a judge can be asked to review, and the two judge prompts.
#:
#: ``cowork``
#:     A task somebody delegated: the brief, the later prompts they typed, and
#:     the Purview audit record of what Cowork did. Seven levers.
#: ``chat``
#:     A prompt somebody typed to Copilot Chat or to a Copilot inside Word,
#:     Excel, Outlook or Teams. Four levers
#:     (``docs/specs/phase-7-every-app.md``).
MODES = ("cowork", "chat")

#: The prompt-cache version, **per mode**: the hash that decides whether a
#: conversation is sent again is built from it, so one shared version would mean
#: that editing the chat prompt re-analysed — and re-billed — every Cowork task
#: in the tenant. Bump the one whose prompt or schema changed.
#:
#: Both moved when this product stopped storing replies: both prompts and both
#: payloads changed. On its own that would re-send every conversation in the
#: tenant, which is why the cleanup restamps the hash of every conversation
#: whose prompts it can prove unchanged (:mod:`worker.legacy_payload`) and marks
#: the rest with :data:`LEGACY_BASIS` instead of quietly re-billing them.
PROMPT_VERSIONS = {"cowork": "bq-3-prompts-only", "chat": "bq-chat-2-prompts-only"}

#: What ``conversation_analysis.legacy_basis`` holds on a judgement that was
#: made while Copilot's replies were still stored. Written by the migration that
#: adds the column, which marks every row that already exists — every one of
#: them was judged with a reply in front of the judge — and then by the cleanup
#: for anything it touches. Never by a run: a run either leaves the row alone or
#: clears the marker by genuinely judging it again on prompts alone.
LEGACY_BASIS = "response_visible"

#: The structured-output name each mode's call goes out under. Different per
#: mode because the shapes differ (chat has three fewer levers), and a shared
#: name would make the two indistinguishable in Azure OpenAI's own logs.
SCHEMA_NAMES = {"cowork": "cowork_task_analysis", "chat": "copilot_prompt_analysis"}

#: The two insight kinds whose brief was written by Cowork rather than by a
#: person: classified, never scored, and judged once per schedule on its newest
#: run. Named here because the administration page's "waiting to be analysed"
#: count has to make the same two distinctions this module does, in SQL
#: (``api/routers/admin.py``).
CLASSIFIED_KINDS = ("scheduled", "likely_scheduled")


def mode_for(is_cowork: bool) -> str:
    """Which judge reviews this conversation. Decided from the app, not the model."""
    return "cowork" if is_cowork else "chat"


# Shared by every prompt whose output other people read: organisation and
# executive pages show summaries, use cases and opportunities, not just the
# author. A model can still slip, so this reduces identifying detail rather
# than guaranteeing its absence.
NO_IDENTIFIERS = (
    "Others read what you write here, not only the person who gave the task. Never include the "
    "names of people, clients, customers, tenants, partners, companies or other organisations, "
    "projects, deals, funds, properties, sites or addresses, nor email addresses, account numbers "
    "or other identifiers. Describe them generically instead: \"a colleague\", \"a client\", "
    "\"a project\", \"a property\", \"a supplier\". Names of Microsoft products and features "
    "(Outlook, Teams, Copilot, Dynamics) are fine."
)
# The input hash demo data is seeded with; such rows are never re-sent.
DEMO_HASH = "demo"
#: Re-exported: the framework owns the levers, this module owns the call.

TASK_TYPES = [
    "research", "summarise", "draft_communication", "create_document", "create_presentation",
    "create_spreadsheet", "analyse_data", "triage_inbox", "monitor_and_alert", "meeting_prep",
    "plan_and_organise", "question_answer", "set_up_automation", "test_or_demo", "other",
]
FUNCTIONS = [
    "sales", "marketing", "finance", "people_hr", "legal", "operations", "it_technology",
    "customer_service", "executive", "personal_productivity", "other",
]
SOURCES = [
    "email", "calendar", "teams", "sharepoint_onedrive", "web", "provided_files",
    "line_of_business_system", "people_directory", "none",
]
DESTINATIONS = ["chat_reply", "email", "teams_message", "file", "calendar", "tasks", "none"]
COMPLEXITY = ["low", "medium", "high"]

# Kept within the model's context and the cost envelope. The prompts are the
# whole payload now, so the budget is theirs alone: there is no answer to show
# and no clarifying question to pair with a reply, because what Copilot said is
# not stored (``docs/specs/prompts-only-retention.md``).
MAX_PROMPT_CHARS = 6000

#: How many calls one conversation costs.
#:
#: ``merged`` judges the brief and the governance flags in one call. ``split``
#: asks for the flags in a second, governance-only call, which is how the
#: Prompt Analyser could point the sensitivity half at a cheaper model or an
#: external service (``docs/parity.md``). Merged is the default because two
#: calls cost roughly twice as much for the same answer — the Prompt Analyser's
#: own notes call its per-prompt sensitivity call "expensive", and our judge
#: already sees every prompt in one payload.
ANALYSIS_MODES = ("merged", "split")
DEFAULT_ANALYSIS_MODE = "merged"

#: How much of what was collected gets analysed.
#:
#: Collection gathers every conversation from every licensed user and counts it
#: whichever of these is chosen — the scope decides only how many of them cost
#: a model call (``docs/consolidation.md`` → *Collection and analysis volume*).
#:
#: ``everything``
#:     Every typed prompt. Cost grows with how busy people are.
#: ``sample``
#:     At most N conversations per person per week, newest first. Everybody
#:     still gets coaching, and cost grows with the number of people rather
#:     than with their activity.
#:
#: Cowork tasks are **always** analysed, whatever the scope says, because the
#: Cowork pages exist to account for every task. The sample therefore applies to
#: chat conversations, and a busy week of Cowork tasks cannot crowd them out
#: (:func:`sample_per_person_per_week`).
#:
#: ``everything`` now costs considerably more than it did when only Cowork was
#: analysed, because most tenants type far more into Copilot Chat than they
#: delegate to Cowork. The scope is the control for that, and choosing it is the
#: administrator's call.
ANALYSIS_SCOPES = ("everything", "sample")
DEFAULT_ANALYSIS_SCOPE = "everything"
DEFAULT_SAMPLE_PER_WEEK = 10

#: What every governance answer is asked for, in every prompt that asks for one,
#: so the one wording that defines "a name" is not written out three times and
#: allowed to drift. ``assistant`` is the only thing that varies: a chat prompt
#: is never told to look for Cowork.
def _governance_asks(assistant: str = "Cowork") -> str:
    return (
        "- name_confidence, sensitive_confidence, profanity_confidence: 1-10, how sure you are that the prompt's own "
        "wording contains (a) the name of a person, customer, client or company, (b) personal or confidential data — "
        "health details, financial account numbers, passwords, government ids, salaries — and not merely business "
        "content, (c) profanity or abusive language. 1 means certainly not, 10 means certainly yes. Judge what the "
        f"person typed, never what {assistant} answered."
    )


def system_prompt(mode: str = "cowork", *, governance: bool = True) -> str:
    """The judge prompt, for the thing being judged.

    ``mode`` is :data:`MODES`. It decides which levers can apply and what the
    prompt says the judge is looking at — a Cowork delegation or a prompt
    somebody typed to Copilot. A chat prompt is never shown the Cowork wording:
    scored against a prompt that talks about an audit log, it would be marked
    down for lacking things it was never meant to have.

    ``governance`` is false in ``split`` mode, where the flags are a second
    call: a prompt that asks for them anyway would get them, and the schema
    would then refuse the answer.

    **Built section by section, joined with blank lines, so the Cowork rendering
    is byte-for-byte what it has always been.** That is not tidiness: the judge
    prompt's version is part of every analysis's input hash, so a prompt that
    changed by one character would re-send every Cowork task in the tenant and
    pay again for answers already stored. A test pins the Cowork hash.
    """
    cowork = mode == "cowork"
    assistant = "Cowork" if cowork else "Copilot"
    # "task" reads naturally for work that was delegated; nothing is delegated
    # in chat, so there it is the conversation that is being reviewed.
    subject = "task" if cowork else "conversation"
    went_wrong = "failed" if cowork else "went nowhere"
    sections = []
    if cowork:
        sections.append(
            "You review tasks people delegated to Microsoft Copilot Cowork, an agent that works through"
            " multi-step tasks across Outlook, Teams, SharePoint/OneDrive, the web and files, then reports"
            " back. You coach people to delegate better and help an organisation understand what Cowork is"
            " used for."
        )
        sections.append(
            "You receive one task: the person's brief, any later prompts they typed, and what the audit"
            " log recorded (tools, files, approvals). Judge it and return JSON matching the schema."
        )
        sections.append(
            "Two things are decided before you see the task and are not yours to change: which levers can"
            " apply at all, and — when \"guardrails_needed\" is given — whether this task needed guardrails."
            " That one is read from the audit log, which records what the task actually did."
        )
    else:
        sections.append(
            "You review prompts people typed to Microsoft Copilot — the chat assistant, and the Copilots"
            " built into Word, Excel, PowerPoint, Outlook, Teams and the other Microsoft 365 apps. You coach"
            " people to write better prompts and help an organisation understand what Copilot is used for."
        )
        sections.append(
            "You receive one conversation: which app it happened in, the person's opening prompt (its"
            " \"brief\"), and any later prompts they typed. Judge it and return JSON matching the schema."
        )
        sections.append(
            "Which levers can apply at all is decided before you see the conversation and is not yours to"
            " change."
        )
    sections.append(
        "You are never asked for a score out of 10. It is calculated from your answers, so answer the"
        " checks honestly and let the arithmetic happen."
    )
    sections.append(
        f"WHAT {assistant.upper()} SAID IS NOT SHOWN TO YOU, and is not kept anywhere: you are reading"
        " what the person typed and nothing else. Never guess at the reply, never judge whether"
        f" {assistant} did well, and never treat a later prompt as proof that {assistant} got it wrong"
        " — people ask again for all sorts of reasons."
    )
    sections.append(
        "LATER PROMPTS — \"follow_ups\" lists each prompt the person typed after the brief, in order."
        " A later prompt counts against the brief only where its own wording supplies something the"
        " brief itself should have carried and did not — the source to use, the format, the length, the"
        " audience — and then only against that one lever. Typing again is not a fault in the brief by"
        " itself: a genuinely new requirement, a refinement, a change of mind, the next step of the job"
        " or an ordinary follow-up says nothing about how the brief was written. You cannot see what"
        f" {assistant} replied and are never told why the person typed again, so do not assume they had"
        " to. Judge the brief as it was written — a later prompt does not repair it — and quote the"
        " brief, never the later prompts."
    )
    sections.append(bq.judge_guide(mode))
    # No OUTCOME section, in either mode. An outcome was read from Cowork's own
    # final report, which is not kept; the audit record says what ran, never
    # whether it did what was asked. A model asked for one anyway would invent
    # it (``AGENTS.md``: measured, not invented).
    sections.append(
        "CLASSIFICATION\n"
        "- task_type, business_function, complexity: choose from the lists.\n"
        "- use_case: a short generic label of 2–5 words for the kind of work, written so the same work done"
        " by different people gets the same label — e.g. \"Weekly inbox review\", \"Contract renewal"
        " tracking\", \"Board paper drafting\", \"Competitor price research\". No identifying details.\n"
        "- data_sources and destinations: every one that applies.\n"
        f"- summary: one neutral sentence on what the {subject} was for. No identifying details.\n"
        "- sentiment: how the person sounded across their own prompts, taken together — positive · neutral"
        f" · negative. Judge their tone, not whether the {subject} went well: somebody can be perfectly"
        f" pleasant about a {subject} that {went_wrong}, and curt about one that worked.\n"
        "- insight: one sentence for whoever is responsible for Copilot adoption, saying what this"
        f" {subject} shows about how {assistant} is being used here — a habit worth spreading, a gap worth"
        f" training, or a job {assistant} is being asked to do that something else would do better. Not"
        " advice to the person; that is coaching_tip. No identifying details."
    )
    asks = f"\n{_governance_asks(assistant)}" if governance else ""
    sections.append(
        "EVERY PROMPT — \"prompts\" has one entry for each prompt the person typed: the brief is index 0,"
        " and each entry of \"follow_ups\" carries its own \"index\". Return exactly one entry per index, in"
        " order, and invent no others.\n"
        "- sentiment: how the person sounded in that one prompt.\n"
        f"- category: what that prompt asked for, from the list.{asks}"
    )
    sections.append(
        "COACHING (only when scored is true; otherwise empty strings)\n"
        "- coaching_tip: one sentence addressed to the person (\"you\"), naming the single change that would"
        " have most improved this brief. Practical and kind, with no identifying details: say \"name the"
        " folder to search\", not which folder.\n"
        "- coaching_tip: if every lever that applied passed all three checks, praise what made the brief"
        " work in one sentence instead.\n"
        "- better_prompt: if any lever that applied failed its \"specific\" check, rewrite their brief as"
        " they could have written it — no longer than it needs to be (a quick question stays a quick"
        " question), at most 120 words, keeping their intent and any specifics they gave, inventing nothing."
        " Otherwise an empty string."
    )
    if cowork:
        sections.append(
            "If \"scored\" is false, the brief was written by Cowork when the person set up a schedule: mark"
            " every lever as not applying, leave the coaching fields empty, and return an empty \"prompts\""
            " array — nobody typed those words, so there is nothing to judge a person on — but still"
            " classify the task."
        )
    else:
        # Not reachable today — every chat candidate is somebody's own typing —
        # but "scored" is in the payload, so the prompt has to say what false
        # means rather than leave the model to guess.
        sections.append(
            "If \"scored\" is false, nobody typed these words: mark every lever as not applying, leave the"
            " coaching fields empty, and return an empty \"prompts\" array, but still classify the"
            " conversation."
        )
    judged_fields = "use_case, summary, insight and coaching_tip"
    sections.append(
        f"IDENTIFYING DETAILS — applies to {judged_fields}, not to better_prompt (a rewrite of the person's"
        f" own brief, which keeps their specifics):\n{NO_IDENTIFIERS}"
    )
    return "\n\n".join(sections)


def governance_prompt(mode: str = "cowork") -> str:
    """The governance-only prompt ``split`` mode's second call uses.

    Deliberately knows nothing about levers, outcomes or coaching: it is handed
    the prompts and nothing else, which is what makes it the half an
    organisation can point at a cheaper model or at its own classifier.

    It still has to name the right assistant, for the same reason
    :func:`system_prompt` does: there is no Cowork answer behind a prompt
    somebody typed into Copilot Chat, so telling the judge to ignore what Cowork
    answered is an instruction about something that does not exist. Unlike the
    judge prompt this wording is not part of any input hash, so only the Cowork
    rendering has to stay as it was — and it does.
    """
    return f"""You check prompts people typed to Microsoft Copilot for the three things an organisation's governance team wants to know about: somebody's name, personal or confidential information, and profanity.

"prompts" lists the prompts, each with an "index". Return one entry per index, in order, and invent no others. Judge only the wording in front of you: never guess at context you were not given.
{_governance_asks("Cowork" if mode == "cowork" else "Copilot")}

Return the confidences and nothing else — never quote or repeat the wording you were given."""


#: Built once per mode: the prompt is the same for every conversation in a run,
#: and rendering it per conversation would put the worked examples through string
#: formatting 500 times.
SYSTEM_PROMPTS = {mode: system_prompt(mode) for mode in MODES}
#: ``split`` mode's first call: the same judgement with the confidences removed.
SYSTEM_PROMPTS_NO_GOVERNANCE = {mode: system_prompt(mode, governance=False) for mode in MODES}
#: The Cowork prompt by its old name, because that is the one a reader means by
#: "the analysis prompt" and the one whose wording is pinned by a test.
SYSTEM_PROMPT = SYSTEM_PROMPTS["cowork"]
SYSTEM_PROMPT_NO_GOVERNANCE = SYSTEM_PROMPTS_NO_GOVERNANCE["cowork"]
#: ``split`` mode's second call, one per mode for the same reason the judge
#: prompt is.
GOVERNANCE_PROMPTS = {mode: governance_prompt(mode) for mode in MODES}
GOVERNANCE_PROMPT = GOVERNANCE_PROMPTS["cowork"]


def _enum(values: list[str]) -> dict[str, Any]:
    return {"type": "string", "enum": values}


#: The three governance answers, in one place: they appear in the merged
#: schema's prompts and in the governance-only schema, and a confidence that
#: meant 1-10 in one and 1-5 in the other would be charted as if it were one
#: scale.
CONFIDENCE_FIELDS = ("name_confidence", "sensitive_confidence", "profanity_confidence")


def _prompt_schema(*, judgement: bool, governance: bool) -> dict[str, Any]:
    """One entry of the per-prompt array.

    Both halves in ``merged`` mode. In ``split`` mode the first call asks for
    the judgement and the second for the confidences, so each gets the half it
    is allowed to answer: a field left in a schema is a field the model will
    fill in, and an invented confidence is indistinguishable from a measured one.
    """
    props: dict[str, Any] = {"index": {"type": "integer"}}
    if judgement:
        props["sentiment"] = _enum(list(gov.SENTIMENTS))
        props["category"] = _enum(list(gov.PROMPT_CATEGORIES))
    if governance:
        props.update({
            field: {"type": "integer", "minimum": gov.CONFIDENCE_MIN, "maximum": gov.CONFIDENCE_MAX}
            for field in CONFIDENCE_FIELDS
        })
    return {"type": "object", "properties": props, "required": list(props), "additionalProperties": False}


def analysis_schema(mode: str = "cowork", *, governance: bool = True) -> dict[str, Any]:
    """The structured-output schema, for the thing being judged.

    No outcome fields, in either mode. A field a schema offers is a field the
    model fills in, and with no reply in the payload an outcome could only be a
    guess — indistinguishable on the charts from a measured one.
    """
    props: dict[str, Any] = {
        **bq.lever_properties(mode),
        "task_type": _enum(TASK_TYPES),
        "business_function": _enum(FUNCTIONS),
        "use_case": {"type": "string"},
        "data_sources": {"type": "array", "items": _enum(SOURCES)},
        "destinations": {"type": "array", "items": _enum(DESTINATIONS)},
        "complexity": _enum(COMPLEXITY),
        "summary": {"type": "string"},
        "sentiment": _enum(list(gov.SENTIMENTS)),
        "insight": {"type": "string"},
        "coaching_tip": {"type": "string"},
        "better_prompt": {"type": "string"},
        "prompts": {"type": "array", "items": _prompt_schema(judgement=True, governance=governance)},
    }
    return {
        "type": "object",
        "properties": props,
        "required": list(props),
        "additionalProperties": False,
    }


def governance_schema() -> dict[str, Any]:
    """``split`` mode's second call: the confidences, per prompt, and nothing else."""
    props = {"prompts": {"type": "array", "items": _prompt_schema(judgement=False, governance=True)}}
    return {"type": "object", "properties": props, "required": list(props), "additionalProperties": False}


def merge_governance(result: dict[str, Any], governance: dict[str, Any]) -> dict[str, Any]:
    """Fold ``split`` mode's second answer into the first, matched on ``index``.

    The first answer decides which prompts exist: a confidence for an index the
    judge never returned has no prompt behind it, so it is dropped rather than
    given a row of its own.
    """
    extra = {
        entry["index"]: entry
        for entry in governance.get("prompts") or []
        if isinstance(entry, dict) and isinstance(entry.get("index"), int) and not isinstance(entry.get("index"), bool)
    }
    merged = [
        {**entry, **{k: v for k, v in extra.get(entry.get("index"), {}).items() if k != "index"}}
        for entry in result.get("prompts") or []
        if isinstance(entry, dict)
    ]
    return {**result, "prompts": merged}


class Provider(Protocol):
    async def complete_json(
        self, *, system: str, user: str, schema: dict[str, Any], schema_name: str
    ) -> dict[str, Any]: ...


# --- what gets analysed ---------------------------------------------------------
@dataclass
class Candidate:
    conversation_id: str
    scored: bool
    schedule_id: str | None
    kind: str
    # Who it belongs to and when it happened: what the per-person-per-week
    # sample counts on. Defaulted so the four positional fields above stay the
    # identity of a candidate.
    user_id: str | None = None
    started_at: datetime | None = None
    # Exempt from the sample: every Cowork task is analysed whatever the scope
    # says, because the Cowork pages exist to account for every task.
    always_analysed: bool = True
    # Which judge reviews it (:data:`MODES`). A separate idea from
    # ``always_analysed``: one decides what the model is asked, the other
    # decides whether it is asked at all.
    mode: str = "cowork"
    # The product name, for the chat payload — "Copilot Chat", "Word", "Teams".
    # None on a Cowork task, which has one app by definition.
    app: str | None = None


def _week_key(moment: datetime | None) -> tuple[int, int] | None:
    """The ISO year and week a conversation falls in, for the sample's buckets."""
    if moment is None:
        return None
    year, week, _day = moment.isocalendar()
    return (year, week)


def sample_per_person_per_week(cands: list[Candidate], limit: int) -> list[Candidate]:
    """Keep at most ``limit`` conversations per person per week, newest first.

    ``cands`` must already be newest first, which is what makes "newest first"
    the thing kept rather than an accident of row order. A candidate marked
    ``always_analysed`` is kept whatever the limit says and does not use up a
    place, so a busy week of Cowork tasks cannot crowd out the chat sample.
    Conversations with no start time are kept: dropping a conversation because
    we do not know when it happened would quietly stop analysing it forever.
    """
    if limit < 1:
        return [c for c in cands if c.always_analysed]
    kept: list[Candidate] = []
    used: dict[tuple[str | None, tuple[int, int] | None], int] = defaultdict(int)
    for c in cands:
        if c.always_analysed or c.started_at is None:
            kept.append(c)
            continue
        key = (c.user_id, _week_key(c.started_at))
        if used[key] >= limit:
            continue
        used[key] += 1
        kept.append(c)
    return kept


async def candidates(
    session: AsyncSession,
    *,
    since: datetime | None = None,
    scope: str = DEFAULT_ANALYSIS_SCOPE,
    sample_per_week: int = DEFAULT_SAMPLE_PER_WEEK,
) -> list[Candidate]:
    """Conversations worth a call, newest first, across every Copilot app.

    From Cowork: typed work, schedule setups, and one run per schedule. From
    every other app — Copilot Chat and the Copilots inside Word, Excel, Outlook,
    Teams — any conversation the person typed the opening prompt of. Test
    activity is never sent.

    Each one carries the ``mode`` that says which judge reviews it
    (:func:`mode_for`), because the two are not interchangeable: a chat prompt
    scored against the Cowork prompt would be marked down for lacking a
    deliverable, guardrails and a finish line it was never meant to have.

    A Cowork task is also marked ``always_analysed``, which exempts it from the
    sample. That is the other half of the same widening: with chat in scope the
    *sample* scope finally has something to leave out, and what it leaves out
    must never be the Cowork tasks the Cowork pages are built from.

    ``since`` is the analysis lookback: a backfill can collect a year and judge
    only the last month of it, and older collected history is counted but not
    scored. ``scope`` and ``sample_per_week`` are the admin setting
    (:data:`ANALYSIS_SCOPES`).

    Newest first is load-bearing and not cosmetic. It is the order the sample
    keeps, and the order a backlog drains in when a run is cut short by a rate
    limit or by the per-run cap: the most recent work is what somebody is
    waiting to see.
    """
    where = [Conversation.first_prompt_id.is_not(None)]
    if since is not None:
        where.append(Conversation.started_at >= since)
    rows = (
        await session.execute(
            select(Conversation.conversation_id, Conversation.started_at, Conversation.user_id,
                   Conversation.is_cowork, Conversation.app_name,
                   ConversationInsight.kind, ConversationInsight.schedule_id,
                   ConversationInsight.excluded)
            .outerjoin(ConversationInsight, ConversationInsight.conversation_id == Conversation.conversation_id)
            .where(*where)
            # The id breaks a tie, so two runs of one schedule stamped at the
            # same instant always pick the same representative — and the
            # administration page's "waiting" count, which mirrors this choice
            # in SQL, can agree with it instead of counting one of them for ever.
            .order_by(Conversation.started_at.desc(), Conversation.conversation_id.desc())
        )
    ).all()
    out: list[Candidate] = []
    seen_schedules: set[str] = set()
    for conversation_id, started, user_id, is_cowork, app_name, kind, schedule_id, excluded in rows:
        if excluded:
            continue
        # Schedules, cadences and the test-activity flag are derived for Cowork
        # only (``worker.derive``), so a conversation from any other app has no
        # insight row: no kind, which reads as typed, which is what it is.
        cowork = bool(is_cowork)
        kind = kind or "typed"
        common = {
            "user_id": user_id,
            "started_at": started,
            "always_analysed": cowork,
            "mode": mode_for(cowork),
            "app": None if cowork else app_name,
        }
        if kind in CLASSIFIED_KINDS and schedule_id:
            if schedule_id in seen_schedules:
                continue
            seen_schedules.add(schedule_id)
            out.append(Candidate(conversation_id, False, schedule_id, kind, **common))
        elif kind == "likely_scheduled":
            out.append(Candidate(conversation_id, False, None, kind, **common))
        else:
            # typed, repeated and schedule_setup are the person's own words.
            out.append(Candidate(conversation_id, True, schedule_id, kind, **common))
    if scope == "sample":
        out = sample_per_person_per_week(out, sample_per_week)
    return out


def _clip(text: str | None, limit: int) -> str:
    text = (text or "").strip()
    return text if len(text) <= limit else text[:limit].rstrip() + " …[truncated]"


@dataclass
class Inputs:
    """One task as the model sees it, plus the ordering its answer refers back to.

    ``payload`` is the only part sent, and the only part hashed. ``prompt_ids``
    turns the ``index`` in the answer back into a message id — the model never
    sees an id, because ids mean nothing to it and would change the hash every
    time Graph re-issued one. ``prompts`` is the clipped wording by index, which
    is what ``split`` mode's second call is given.

    ``locale`` is the Copilot client's display language on the brief, used to
    decide whether the Brief score has been proven in what this was written in
    (:mod:`shared.language`). Deliberately **outside** ``payload``: it is not
    the judge's business, and putting it in would change every stored input
    hash and re-analyse the whole tenant for nothing.
    """

    payload: dict[str, Any]
    prompt_ids: list[str]
    prompts: list[str]
    locale: str | None = None


async def build_inputs(session: AsyncSession, cands: list[Candidate]) -> dict[str, Inputs]:
    """The compact, model-facing view of each task.

    What the person typed, and the audit record of what ran. Nothing Copilot
    said is here, because none of it is stored: no final answer, no clarifying
    question, and no figure derived from either
    (``docs/specs/prompts-only-retention.md``).
    """
    ids = [c.conversation_id for c in cands]
    if not ids:
        return {}

    async def every(build, *, scalars: bool = False) -> list:
        """Run ``build(chunk)`` once per chunk of ``ids`` and join the results.

        There is no ceiling on how many candidates a scheduled run hands in — a
        collection that has been waiting analyses everything that changed — and
        one ``IN`` over all of them exceeds what PostgreSQL will accept in a
        single statement. Joining chunks is safe for every read below because
        each one is a lookup keyed by conversation, and a conversation's rows
        are all in the same chunk: the ordering the messages query asks for is
        within a conversation, so splitting the list never reorders anything
        that is later read together.
        """
        out: list = []
        for chunk in in_chunks(ids):
            result = await session.execute(build(chunk))
            out += list(result.scalars()) if scalars else result.all()
        return out

    msgs: dict[str, list[tuple[str, str, str | None, str | None, str | None]]] = defaultdict(list)
    for conversation_id, message_id, kind, text, origin, locale in await every(
        lambda chunk: (
            select(Message.conversation_id, Message.message_id, Message.kind, Message.text,
                   Message.prompt_origin, Message.locale)
            .where(Message.conversation_id.in_(chunk))
            .order_by(Message.conversation_id, Message.created_at, Message.message_id)
        )
    ):
        msgs[conversation_id].append((message_id, kind, text, origin, locale))
    # No insight rows are read. They used to supply the task's outcome evidence
    # — whether the run produced anything, whether it waited for an approval —
    # all of which was read from what Cowork reported back
    # (``docs/specs/prompts-only-retention.md``). The audit record below is what
    # is left, and it says what ran rather than how it went.
    audits = {
        a.conversation_id: a
        for a in await every(
            lambda chunk: select(ConversationAudit).where(ConversationAudit.conversation_id.in_(chunk)),
            scalars=True,
        )
    }
    tools: dict[str, set[str]] = defaultdict(set)
    # Kept separately from the human-readable list: guardrails applicability is
    # decided from what the tool actually was, not from its tidied-up label.
    raw_tools: dict[str, list[str]] = defaultdict(list)
    for conversation_id, group, label, raw_name in await every(
        lambda chunk: (
            select(ConversationTool.conversation_id, ConversationTool.tool_group, ConversationTool.label,
                   ConversationTool.raw_name)
            .where(ConversationTool.conversation_id.in_(chunk), ConversationTool.hidden.is_(False))
        )
    ):
        tools[conversation_id].add(f"{group}: {label}")
        raw_tools[conversation_id].append(raw_name)
    files: dict[str, list[str]] = defaultdict(list)
    for conversation_id, name, direction in await every(
        lambda chunk: select(
            ConversationFile.conversation_id, ConversationFile.name, ConversationFile.direction
        ).where(ConversationFile.conversation_id.in_(chunk))
    ):
        files[conversation_id].append(f"{direction}: {name}")
    approvals: dict[str, list[str]] = defaultdict(list)
    approval_actions: dict[str, list[str]] = defaultdict(list)
    for a in await every(
        lambda chunk: select(ConversationApproval).where(ConversationApproval.conversation_id.in_(chunk)),
        scalars=True,
    ):
        settled = a.granted_once + a.granted_always + a.reused_grant
        approval_actions[a.conversation_id].append(a.action)
        approvals[a.conversation_id].append(
            f"{approval_label(a.action)} — asked {a.requested}, allowed {settled}"
            + (", never answered" if a.requested > settled + a.denied + a.preempted else "")
        )

    out: dict[str, Inputs] = {}
    for c in cands:
        timeline = msgs.get(c.conversation_id, [])
        # The person's own prompts, oldest first, and nothing else: a message is
        # always a prompt (:mod:`shared.prompt_only`), so a row of any other
        # kind can only be a legacy one the cleanup has not reached yet, and it
        # is skipped rather than read.
        # message id, prompt, the client's display language
        asked: list[tuple[str, str, str | None]] = []
        for message_id, kind, text, origin, locale in timeline:
            if not text or kind != "prompt":
                continue
            # Only prompts a person typed are analysed. A system-generated
            # prompt — a schedule firing, an agent acting — is collected and
            # counted, but judging somebody's wording when they wrote none of it
            # is meaningless (``docs/consolidation.md`` → *Collection and
            # analysis volume*). ``worker.transforms`` records what is still
            # unproven about telling the two apart.
            if origin == ORIGIN_SYSTEM:
                continue
            asked.append((message_id, text, locale))
        budget = MAX_PROMPT_CHARS
        prompt_ids: list[str] = []
        clipped: list[str] = []
        locales: list[str] = []
        for message_id, text, locale in asked:
            piece = _clip(text, max(200, budget))
            prompt_ids.append(message_id)
            clipped.append(piece)
            if locale and locale.strip():
                locales.append(locale.strip())
            budget -= len(piece)
            if budget <= 0:
                break
        audit = audits.get(c.conversation_id)
        if c.mode == "cowork":
            payload: dict[str, Any] = {
                "scored": c.scored,
                # Decided here, not by the judge, and part of the payload so a late
                # Purview record changes the hash and the task is judged again.
                "guardrails_needed": bq.guardrails_apply(
                    approval_actions=approval_actions.get(c.conversation_id, []),
                    tool_names=raw_tools.get(c.conversation_id, []),
                ),
                "how_it_started": {
                    "typed": "typed by the person",
                    "repeated": "typed by the person (the same brief has been used before)",
                    "schedule_setup": "typed by the person to set up a recurring schedule",
                    "scheduled": "a scheduled run — the brief was written by Cowork",
                    "likely_scheduled": "probably a scheduled run — the brief was written by Cowork",
                }.get(c.kind, "typed by the person"),
                "brief": clipped[0] if clipped else "",
                # Each later prompt the person typed, in order. Nothing is paired
                # with it: the question Cowork asked between them was Cowork's
                # wording and is not kept, so what is left is the evidence that
                # they had to type again at all.
                "follow_ups": [
                    {"index": i, "typed": prompt}
                    for i, prompt in enumerate(clipped[1:], start=1)
                ],
                # No final_answer, working_minutes or waiting_minutes. The first
                # was Cowork's reply; the other two were measured from the gaps
                # between its replies, and re-deriving them from the gaps between
                # somebody's prompts would be an invented number
                # (``docs/specs/prompts-only-retention.md``).
                "audit": None if audit is None else {
                    "tools": sorted(tools.get(c.conversation_id, set()))[:40],
                    "files": files.get(c.conversation_id, [])[:20],
                    "approvals": approvals.get(c.conversation_id, [])[:10],
                    "used_skills": audit.used_skills,
                    "used_sub_agents": audit.used_subagents,
                },
            }
        else:
            # Deliberately shorter, and every absence is a decision.
            #
            # No ``guardrails_needed`` and no ``audit``: guardrails is not a
            # chat lever, and there is no Purview record of a chat turn to read
            # one from. No ``working_minutes`` or ``waiting_minutes``: those are
            # how long an agent ran, and nothing ran. Sending a key the judge
            # has no use for costs tokens on every conversation in the tenant.
            #
            # ``app`` is sent because it changes what a good prompt looks like:
            # what counts as naming your sources in Excel is not what counts in
            # Outlook.
            payload = {
                "scored": c.scored,
                "app": c.app,
                "how_it_started": "typed by the person" + (
                    " (the same prompt has been used before)" if c.kind == "repeated" else ""
                ),
                "brief": clipped[0] if clipped else "",
                # The later prompts, in order, and nothing paired with them:
                # what Copilot said between them is not kept.
                "follow_ups": [
                    {"index": i, "typed": prompt}
                    for i, prompt in enumerate(clipped[1:], start=1)
                ],
            }
        out[c.conversation_id] = Inputs(
            payload=payload,
            prompt_ids=prompt_ids,
            prompts=clipped,
            # The earliest of the person's own prompts that recorded one —
            # earliest, because the brief is what the Brief score judges, and
            # the first recorded value is the closest evidence to it. Graph
            # leaves the field empty often enough that insisting on the brief's
            # own would throw away a whole conversation's worth of evidence.
            locale=locales[0] if locales else None,
        )
    return out


def input_hash(payload: dict[str, Any], model: str, mode: str = "cowork") -> str:
    """What this conversation was last sent under: payload, deployment, prompt version.

    The prompt version is the mode's own (:data:`PROMPT_VERSIONS`), so editing
    the chat prompt re-analyses chat and nothing else. Defaulted to ``cowork``
    so the hash of a Cowork task is what it has always been.
    """
    raw = json.dumps(payload, sort_keys=True, ensure_ascii=False) + "|" + model + "|" + PROMPT_VERSIONS[mode]
    return hashlib.sha256(raw.encode()).hexdigest()[:24]


# --- the model's answer → a row ------------------------------------------------
def _pick(value: Any, allowed: list[str], default: str) -> str:
    return value if value in allowed else default


def to_row(
    conversation_id: str,
    cand: Candidate,
    result: dict[str, Any],
    *,
    model: str,
    digest: str,
    brief: str | None = None,
    mode: str = "cowork",
    guardrails_needed: bool | None = None,
    prompts: list[dict[str, Any]] | None = None,
    language: str | None = None,
    language_basis: str | None = None,
) -> dict[str, Any]:
    """Validate and normalise one model answer. Never trusts the model's enums.

    The ratings and the score are worked out here rather than taken from the
    model: see :mod:`worker.brief_quality`. ``prompts`` is the already-validated
    per-prompt rows from :func:`prompt_rows`, which is where ``sensitive_info``
    comes from — the model is never asked for that flag, only for how sure it is
    (:mod:`shared.governance`).
    """
    scored = cand.scored
    if scored:
        ratings, detail = bq.read_levers(result, mode=mode, guardrails_needed=guardrails_needed)
    else:
        ratings, detail = {}, {}
    levers = {lever: ratings.get(lever) for lever in LEVERS}
    overall = bq.brief_score(ratings) if scored else None
    weakest = bq.weakest_lever(ratings) if scored else None
    use_case = " ".join(str(result.get("use_case") or "").split())[:80] or None
    if use_case:
        use_case = use_case[0].upper() + use_case[1:]
    better = (result.get("better_prompt") or "").strip() if scored else ""
    if not any(r is not None and r <= 1 for r in ratings.values()):
        better = ""  # nothing to fix — a rewrite would only echo the brief
    if better and " ".join(better.split()).lower() == " ".join((brief or "").split()).lower():
        better = ""
    return {
        "conversation_id": conversation_id,
        "status": "ok",
        "error": None,
        "input_hash": digest,
        "model": model,
        "analysed_at": datetime.now(timezone.utc),
        "scored": scored,
        # What this brief was taken to be written in. Recorded on a good
        # analysis too, not only on a held-back one: a score is a score *in a
        # language*, and the row should say which one it was judged as.
        "language": language,
        "language_basis": language_basis,
        "schedule_id": cand.schedule_id,
        "framework_version": bq.FRAMEWORK_VERSION if scored else None,
        "delegation_score": overall,
        **levers,
        "levers_applied": bq.levers_applied(ratings) if scored else None,
        "lever_detail": detail or None,
        "weakest_lever": weakest,
        # Always NULL, in both modes, and written explicitly rather than left
        # out: an outcome was read from what Cowork reported back, which is not
        # stored. The columns stay so an existing row's stored outcome is
        # cleared the moment it is judged again, instead of a judgement made
        # from prompts alone keeping a verdict that came from a reply. The model
        # is not asked for either field and ``result`` is not consulted
        # (``docs/specs/prompts-only-retention.md``).
        "outcome": None,
        "outcome_reason": None,
        # Cleared for the same reason, and this is what clears it: a row the
        # cleanup marked as judged while replies were visible has genuinely been
        # judged again by the time it gets here (:data:`LEGACY_BASIS`).
        "legacy_basis": None,
        "task_type": _pick(result.get("task_type"), TASK_TYPES, "other"),
        "business_function": _pick(result.get("business_function"), FUNCTIONS, "other"),
        "use_case": use_case,
        "data_sources": sorted({s for s in result.get("data_sources") or [] if s in SOURCES and s != "none"}),
        "destinations": sorted({d for d in result.get("destinations") or [] if d in DESTINATIONS and d != "none"}),
        "complexity": _pick(result.get("complexity"), COMPLEXITY, "medium"),
        "summary": (result.get("summary") or "").strip()[:400] or None,
        "sentiment": gov.pick(result.get("sentiment"), gov.SENTIMENTS),
        "insight": (result.get("insight") or "").strip()[:400] or None,
        "coaching_tip": ((result.get("coaching_tip") or "").strip()[:400] or None) if scored else None,
        "better_prompt": better[:1200] or None,
        "sensitive_info": gov.any_flagged(p["sensitive_confidence"] for p in prompts or []),
    }


_ROW_KEYS = [
    "status", "error", "input_hash", "model", "analysed_at", "scored", "schedule_id",
    "language", "language_basis",
    "framework_version", "delegation_score", *LEVERS, "levers_applied", "lever_detail",
    "weakest_lever", "outcome", "outcome_reason", "legacy_basis", "task_type",
    "business_function", "use_case", "data_sources", "destinations", "complexity", "summary",
    "sentiment", "insight", "coaching_tip", "better_prompt", "sensitive_info",
]

#: What a held-back row writes. Short on purpose: nothing was judged, so no
#: judgement column is touched, and ``error`` is cleared because a brief in
#: another language is not the failure the row may have held before.
_GATE_KEYS = [
    "status", "error", "input_hash", "model", "analysed_at", "scored", "schedule_id",
    "language", "language_basis",
]


def gate_row(cand: Candidate, *, model: str, digest: str, language: str | None, basis: str) -> dict[str, Any]:
    """The row for a brief the Brief score has not been proven in.

    It gets a row rather than nothing at all, which is the whole point: with no
    row the task reads as still waiting for its turn, for ever, and the page
    would promise a score that is never coming. ``input_hash`` is the digest the
    analysis would have been sent under, so the next run recognises the task as
    already looked at and does not re-examine it until its content changes.
    """
    return {
        "conversation_id": cand.conversation_id,
        "status": NOT_VALIDATED_STATUS,
        "error": None,
        "input_hash": digest,
        # The deployment it would have gone to. Kept so "which model judged
        # this?" has the same answer shape on every row, including this one,
        # where the answer is that none did.
        "model": model,
        "analysed_at": datetime.now(timezone.utc),
        "scored": cand.scored,
        "schedule_id": cand.schedule_id,
        "language": language,
        "language_basis": basis,
    }


def prompt_rows(conversation_id: str, inputs: Inputs, result: dict[str, Any], *, scored: bool) -> list[dict[str, Any]]:
    """The model's per-prompt answers, as :class:`MessageAnalysis` rows.

    Matched on ``index`` rather than on position, so a model that answers out of
    order, repeats an index or invents one still produces the right rows or none
    at all. Only for ``scored`` tasks: a scheduled run's prompts were written by
    Cowork, and flagging a machine for its choice of words is meaningless.
    """
    if not scored:
        return []
    rows: dict[int, dict[str, Any]] = {}
    for entry in result.get("prompts") or []:
        if not isinstance(entry, dict):
            continue
        index = entry.get("index")
        if not isinstance(index, int) or isinstance(index, bool):
            continue
        if index in rows or not 0 <= index < len(inputs.prompt_ids):
            continue
        rows[index] = {
            "conversation_id": conversation_id,
            "message_id": inputs.prompt_ids[index],
            "prompt_index": index,
            "sentiment": gov.pick(entry.get("sentiment"), gov.SENTIMENTS),
            "category": gov.pick(entry.get("category"), gov.PROMPT_CATEGORIES),
            **{field: gov.confidence(entry.get(field)) for field in CONFIDENCE_FIELDS},
        }
    return [rows[index] for index in sorted(rows)]


# --- the job ---------------------------------------------------------------
class AnalysisError(RuntimeError):
    """Analysis can't run (Azure OpenAI not configured)."""


@dataclass
class AnalysisProgress:
    # idle | running | completed | failed | throttled. "throttled" is not a
    # failure: the deployment asked us to slow down and the work is still owed.
    status: str = "idle"
    total: int = 0
    done: int = 0
    failed: int = 0
    skipped: int = 0
    # Still owed after this run: held over by the per-run cap, or left unsent
    # because the deployment is rate limited or out of quota.
    backlog: int = 0
    started_at: str | None = None
    updated_at: str | None = None
    detail: str | None = None


_progress = AnalysisProgress()
_lock = asyncio.Lock()


def get_progress() -> dict[str, Any]:
    return asdict(_progress)


def is_running() -> bool:
    return _lock.locked()


async def _drop_superseded_schedule_runs(session: AsyncSession, reps: dict[str, str]) -> int:
    """Delete analyses of earlier runs of a schedule that now has a newer one.

    A schedule is analysed once, on its newest run. An earlier run analysed
    while it was the newest keeps that row, and a task's own row wins over its
    schedule's, so the old text would stay on screen (and in the use-case
    labels) after a prompt change re-analysed the schedule. Dropping it lets
    the run borrow its schedule's current analysis. Only done once the current
    representative has a good analysis, and never to demo fixtures.

    ``reps`` is each schedule's newest run, by schedule id, worked out while
    planning (:class:`Plan`). It used to be worked out here from the whole
    candidate list, which meant the run held that list until after the model
    calls had finished for the sake of two of its columns (issue #94).
    """
    if not reps:
        return 0
    current = set(
        (await session.execute(
            select(ConversationAnalysis.conversation_id).where(
                ConversationAnalysis.conversation_id.in_(list(reps.values())), ConversationAnalysis.status == "ok"
            )
        )).scalars()
    )
    live = [sid for sid, tid in reps.items() if tid in current]
    if not live:
        return 0
    result = await session.execute(
        delete(ConversationAnalysis).where(
            ConversationAnalysis.schedule_id.in_(live),
            ConversationAnalysis.scored.is_(False),
            ConversationAnalysis.conversation_id.not_in(list(current)),
            or_(ConversationAnalysis.input_hash.is_(None), ConversationAnalysis.input_hash != DEMO_HASH),
        )
    )
    return result.rowcount or 0


@dataclass
class Job:
    """One task to send: which task it is, what the model sees, and the hash
    that says the answer it already has is out of date."""

    cand: Candidate
    inputs: Inputs
    digest: str
    # What the brief was read as being written in, decided while planning so
    # the gate and the stored row cannot disagree about it.
    language: str | None = None
    language_basis: str | None = None


@dataclass
class Plan:
    """What one run is about to do, and what it is leaving behind.

    ``deferred`` is held over by the per-run cap and ``not_typed`` was never
    anybody's words to judge; both are owed work rather than failures, which is
    why they are counted here and not written against a conversation.

    ``gated`` is the opposite case and the reason it is rows rather than a
    count: those briefs are **not** owed anything — the scoring has not been
    proven in the language they were written in, so nothing further will happen
    to them, and a task nothing further will happen to has to be able to say so
    on screen (:func:`gate_row`).
    """

    todo: list[Job]
    #: How many conversations were eligible this run — the ``candidates`` figure
    #: in Run history. A count, rather than the list it was counted from: on a
    #: run with a backlog that list is every conversation in the tenant, and
    #: this and :attr:`schedule_reps` are the only two things anything after
    #: planning ever asked it for (issue #94).
    candidate_count: int = 0
    #: Each scheduled run's newest conversation, keyed by schedule id, for
    #: :func:`_drop_superseded_schedule_runs`. Scored tasks are not in here:
    #: a schedule's representative is by definition one of its runs.
    schedule_reps: dict[str, str] = field(default_factory=dict)
    deferred: int = 0
    not_typed: int = 0
    gated: list[dict[str, Any]] = field(default_factory=list)


async def _plan(
    session: AsyncSession,
    model: str,
    *,
    force: bool,
    max_tasks: int | None,
    since: datetime | None = None,
    scope: str = DEFAULT_ANALYSIS_SCOPE,
    sample_per_week: int = DEFAULT_SAMPLE_PER_WEEK,
) -> Plan:
    """Candidates, the ones whose input changed since their last good analysis,
    and what is being left for the next run.

    **Planned a chunk at a time, and that is the memory of the whole run.**
    Nothing here can be decided about a candidate without the model-facing
    input for it, because the hash that says whether the answer already stored
    is still current is a hash *of that input*. So every candidate's input is
    built, however few of them this run will send — and on a tenant with a
    waiting backlog, every candidate is every conversation in it. Building them
    all first and choosing afterwards is what the 25,000-person measurement
    caught: planning alone added 1.7 GB, holding 629,279 inputs in order to
    send 300 (issue #94).

    So each chunk is built, decided, and dropped. The answer is identical, and
    that is a property of the decision rather than a hope: one candidate's
    decision reads its own input, its own stored row and the per-run cap, and
    never another candidate's anything. ``todo`` is filled in candidate order
    and stops at the cap, which is the same set as taking the first ``limit`` of
    the full list, and everything past it is counted instead of kept — the next
    run rebuilds that input from the database anyway.

    The chunk size is :data:`shared.chunks.IN_CHUNK`, which is also what keeps
    the stored-rows lookup inside PostgreSQL's bound-parameter ceiling. That
    lookup was previously the whole ``conversation_analysis`` table, unfiltered,
    for the same reason: it was cheaper to ask once. It is cheaper per statement
    and dearer in memory, and on a real tenant memory is the scarce one.
    """
    cands = await candidates(session, since=since, scope=scope, sample_per_week=sample_per_week)
    # Floored at nothing, because "send none of them" is the only sensible
    # reading of a cap below zero. The old form sliced the finished list, where
    # a cap of -1 quietly meant "all but the last one".
    limit = max(0, max_tasks if max_tasks is not None else settings.analysis_max_tasks)
    candidate_count = len(cands)
    schedule_reps: dict[str, str] = {}
    todo: list[Job] = []
    deferred = 0
    not_typed = 0
    gated: list[dict[str, Any]] = []
    for batch in in_chunks(cands):
        inputs = await build_inputs(session, batch)
        # The rows themselves rather than a tuple of two of their columns: the
        # language gate below has to ask what an already-held-back row was held
        # back *for*, and a widening tuple is how that reads as ``prev[3]``.
        known = {
            r.conversation_id: r
            for r in (
                await session.execute(
                    select(ConversationAnalysis).where(
                        ConversationAnalysis.conversation_id.in_(
                            [c.conversation_id for c in batch]
                        )
                    )
                )
            ).scalars()
        }
        for c in batch:
            # Noted for every candidate, before any of the decisions below: a
            # schedule's newest run supersedes its older ones whether or not
            # this run is going to analyse it.
            if c.schedule_id and not c.scored:
                schedule_reps[c.schedule_id] = c.conversation_id
            ins = inputs[c.conversation_id]
            digest = input_hash(ins.payload, model, c.mode)
            prev = known.get(c.conversation_id)
            # Demo analyses are fixtures: never sent to a real model.
            if prev and prev.input_hash == DEMO_HASH:
                _progress.skipped += 1
                continue
            # Judged while Copilot's replies were still stored. Decided before
            # the cache, not after, and that ordering is the whole of it.
            #
            # Left alone by an ordinary run: the prompt versions moved because
            # this product stopped keeping those replies, and re-sending the
            # tenant's whole history on the strength of a privacy change is a
            # bill nobody asked for. The row keeps its score and says on screen
            # what it was judged from. The marker is already there on the first
            # run after the deployment, because the migration writes it rather
            # than the cleanup.
            #
            # The hold applies whether or not the hash matches, and when the row
            # *is* deliberately revisited the cache is not consulted at all. The
            # cleanup restamps the hash of a conversation whose prompts it can
            # prove unchanged, so a match is evidence about the prompts and
            # never evidence that the stored answer was reached without a reply
            # in front of the judge — treated as a cache hit, a marked row could
            # never be re-judged even when somebody asked for it. A mismatch
            # means the cleanup could not prove the prompts unchanged, and from
            # this side "a later prompt arrived" and "we cannot tell" are
            # indistinguishable: holding costs a stale judgement, guessing costs
            # money. Re-opened by ``ANALYSIS_REJUDGE_LEGACY`` or by an
            # administrator asking for this analysis again (``force``).
            legacy = bool(prev and prev.legacy_basis == LEGACY_BASIS and prev.status == "ok")
            if legacy and not force and not settings.analysis_rejudge_legacy:
                _progress.skipped += 1
                continue
            if not force and not legacy and prev and prev.input_hash == digest and prev.status == "ok":
                _progress.skipped += 1
                continue
            # Already held back, and still held back for the same reason.
            # Checked against the language it was held back *in*, not just
            # against the status, so that widening ``VALIDATED_LANGUAGES``
            # re-examines every one of these on the next ordinary run — a gate
            # nobody can reopen is a gate that outlives the reason for it.
            if (
                not force
                and prev
                and prev.input_hash == digest
                and prev.status == NOT_VALIDATED_STATUS
                and not is_validated(prev.language, prev.language_basis)
            ):
                _progress.skipped += 1
                continue
            # A scored task with nothing typed in it has no brief to judge:
            # every prompt it holds was raised by something other than a person.
            # Sending it would spend a call to score an empty string. A
            # scheduled run is different and still goes: its words are Cowork's,
            # so it is classified and not scored, which is what ``scored``
            # already says.
            if c.scored and not ins.prompts:
                not_typed += 1
                continue
            language, basis = read_language(ins.prompts, locale=ins.locale)
            # Only a task whose score would be published is gated. A scheduled
            # run is classified and not scored, and its classification — the
            # task type, the use case, what it achieved — is what the adoption
            # and cost pages are built from. Holding those back would empty nine
            # pages to protect a score that run never gets.
            if c.scored and not is_validated(language, basis):
                gated.append(
                    gate_row(c, model=model, digest=digest, language=language, basis=basis)
                )
                continue
            if len(todo) >= limit:
                # Past the per-run cap. Counted, not kept: this is the work the
                # run was never going to do, and holding its input to throw away
                # at the end of planning is the whole of issue #94.
                deferred += 1
                continue
            todo.append(Job(
                cand=c, inputs=ins, digest=digest, language=language, language_basis=basis,
            ))
    # The candidate list is not carried out of here, and that is the saving —
    # not an explicit ``del``, which would only move the free a few microseconds
    # earlier. ``Plan`` used to hold it, so it stayed alive through every model
    # call in the run for the sake of two of its columns, both of which are
    # worked out above instead. It is still the last whole-tenant structure
    # planning holds while planning runs (issue #94).
    return Plan(
        todo=todo,
        candidate_count=candidate_count,
        schedule_reps=schedule_reps,
        deferred=deferred,
        not_typed=not_typed,
        gated=gated,
    )


async def run_analysis(
    session_factory: SessionFactory,
    *,
    provider: Provider | None = None,
    model: str | None = None,
    job_name: str = "analysis",
    max_tasks: int | None = None,
    concurrency: int | None = None,
    force: bool = False,
    analysis_mode: str | None = None,
    since: datetime | None = None,
    scope: str | None = None,
    sample_per_week: int | None = None,
) -> dict[str, Any]:
    """Analyse every candidate whose content changed since its last analysis.

    ``analysis_mode`` overrides the configured ``merged``/``split`` choice; it
    exists so a caller can exercise the two-call path without writing settings.
    ``scope`` and ``sample_per_week`` override the configured *what gets
    analysed* setting the same way. ``since`` is the analysis lookback — a
    backfill passes its own, which is how it can collect a year and judge a
    month.

    **Back-pressure, not failure.** There is no cost ceiling in the app: spend
    is controlled with Azure OpenAI quotas and Azure budgets, so a rate limit
    or an exhausted quota is this product's signal to slow down, not an error
    to record against somebody's conversation. The first rate limit stops the
    run launching new calls; everything unsent stays in the backlog, is
    reported in Run history, and the next run picks it up newest first. No row
    is written for it, so nothing on screen claims a task was analysed and
    failed when it was never sent (``docs/consolidation.md`` → *Collection and
    analysis volume*; ``docs/scale-test.md``).
    """
    if _lock.locked():
        raise AnalysisError("An analysis run is already in progress.")
    async with _lock:
        now = datetime.now(timezone.utc)
        _progress.status = "running"
        _progress.total = _progress.done = _progress.failed = _progress.skipped = 0
        _progress.backlog = 0
        _progress.started_at = _progress.updated_at = now.isoformat()
        _progress.detail = None

        async with session_factory() as session:
            cfg = await session.get(AppConfig, 1)
            if provider is None:
                if cfg is None or not (cfg.aoai_endpoint and cfg.aoai_key_encrypted):
                    _progress.status = "idle"
                    raise AnalysisError("Azure OpenAI is not configured yet.")
                provider = build_provider(cfg)
            model = model or (cfg.aoai_deployment if cfg else None) or DEFAULT_MODEL
            chosen = analysis_mode or (cfg.analysis_mode if cfg else None) or DEFAULT_ANALYSIS_MODE
            if chosen not in ANALYSIS_MODES:
                chosen = DEFAULT_ANALYSIS_MODE
            split = chosen == "split"
            chosen_scope = scope or (cfg.analysis_scope if cfg else None) or DEFAULT_ANALYSIS_SCOPE
            if chosen_scope not in ANALYSIS_SCOPES:
                chosen_scope = DEFAULT_ANALYSIS_SCOPE
            per_week = sample_per_week or (cfg.analysis_sample_per_week if cfg else None) or DEFAULT_SAMPLE_PER_WEEK

            job = JobRun(job_name=job_name, status="running")
            session.add(job)
            await session.commit()

        sem = asyncio.Semaphore(concurrency or settings.analysis_concurrency)
        rows: list[dict[str, Any]] = []
        prompt_judgements: list[dict[str, Any]] = []
        errors: list[str] = []
        # One prompt and one schema per mode, chosen per conversation below:
        # which judge reviews a conversation is a property of the conversation,
        # not of the run.
        prompts_by_mode = SYSTEM_PROMPTS_NO_GOVERNANCE if split else SYSTEM_PROMPTS
        schemas = {mode: analysis_schema(mode, governance=not split) for mode in MODES}
        gov_schema = governance_schema()
        plan = Plan(todo=[])
        # Back-pressure state, shared by the tasks in flight. ``hit`` is set by
        # the first rate-limited call and read by every task still queued on the
        # semaphore, which is what turns one 429 into a stopped run instead of
        # several hundred more calls at a deployment that is already saying no.
        pressure: dict[str, Any] = {"hit": False, "retry_after": None, "count": 0, "detail": None}
        held_back: list[str] = []

        def _back_off(exc: BaseException, conversation_id: str) -> None:
            pressure["hit"] = True
            pressure["count"] += 1
            wait = retry_after_seconds(exc)
            if wait is not None and (pressure["retry_after"] is None or wait > pressure["retry_after"]):
                pressure["retry_after"] = wait
            if pressure["detail"] is None:
                pressure["detail"] = safe_error(exc)
            held_back.append(conversation_id)
            _progress.backlog = len(held_back)

        async def one(job: Job) -> None:
            c, payload = job.cand, job.inputs.payload
            async with sem:
                # Checked after the semaphore, not before: a task that waited
                # its turn behind a rate-limited one must not go out anyway.
                if pressure["hit"]:
                    held_back.append(c.conversation_id)
                    _progress.backlog = len(held_back)
                    return
                try:
                    result = await provider.complete_json(
                        system=prompts_by_mode[c.mode],
                        user=json.dumps(payload, ensure_ascii=False, indent=1),
                        schema=schemas[c.mode],
                        schema_name=SCHEMA_NAMES[c.mode],
                    )
                    # The second call only ever happens in split mode, and only
                    # when there is something a person typed to judge.
                    if split and c.scored and job.inputs.prompts:
                        result = merge_governance(result, await provider.complete_json(
                            system=GOVERNANCE_PROMPTS[c.mode],
                            user=json.dumps(
                                {"prompts": [{"index": i, "text": t} for i, t in enumerate(job.inputs.prompts)]},
                                ensure_ascii=False, indent=1,
                            ),
                            schema=gov_schema,
                            schema_name="prompt_governance",
                        ))
                    judged = prompt_rows(c.conversation_id, job.inputs, result, scored=c.scored)
                    prompt_judgements.extend(judged)
                    rows.append(to_row(
                        c.conversation_id, c, result, model=model, digest=job.digest,
                        brief=payload.get("brief"), mode=c.mode,
                        guardrails_needed=payload.get("guardrails_needed"),
                        prompts=judged,
                        language=job.language, language_basis=job.language_basis,
                    ))
                    _progress.done += 1
                except Exception as exc:  # noqa: BLE001 - recorded per task
                    # A rate limit says nothing about this conversation, so
                    # nothing is written against it: it stays in the backlog
                    # with its old row (or no row) untouched, and the next run
                    # re-plans it because its input hash still does not match.
                    if isinstance(exc, RateLimited) or looks_rate_limited(exc):
                        _back_off(exc, c.conversation_id)
                        return
                    _progress.failed += 1
                    # The failure's type, status and code, never its wording.
                    # This string is stored on the conversation and read back on
                    # screen, and the model SDK puts the service's whole reply
                    # into the exception it raises
                    # (``docs/specs/prompts-only-retention.md``).
                    safe = safe_error(exc)
                    errors.append(safe)
                    rows.append({
                        "conversation_id": c.conversation_id, "status": "failed", "error": safe,
                        "input_hash": None, "model": model, "analysed_at": datetime.now(timezone.utc),
                        "scored": c.scored, "schedule_id": c.schedule_id,
                    })
                finally:
                    _progress.updated_at = datetime.now(timezone.utc).isoformat()

        try:
            async with session_factory() as session:
                plan = await _plan(
                    session, model, force=force, max_tasks=max_tasks, since=since,
                    scope=chosen_scope, sample_per_week=per_week,
                )
            todo = plan.todo
            _progress.total = len(todo)
            await asyncio.gather(*(one(job) for job in todo))
            async with session_factory() as session:
                ok = [r for r in rows if r["status"] == "ok"]
                bad = [r for r in rows if r["status"] == "failed"]
                await bulk_upsert(session, ConversationAnalysis, ok, index_elements=["conversation_id"], update_keys=_ROW_KEYS)
                # Per-prompt judgements are replaced wholesale for every task
                # just analysed: a re-analysis can return fewer prompts than
                # last time (a conversation clipped by the character budget),
                # and an upsert would leave the extras behind as current.
                rejudged = [r["conversation_id"] for r in ok if r["scored"]]
                if rejudged:
                    await session.execute(delete(MessageAnalysis).where(MessageAnalysis.conversation_id.in_(rejudged)))
                session.add_all([MessageAnalysis(**r) for r in prompt_judgements])
                # A failure never overwrites an earlier good analysis.
                good = set(
                    (await session.execute(
                        select(ConversationAnalysis.conversation_id).where(
                            ConversationAnalysis.conversation_id.in_([r["conversation_id"] for r in bad]),
                            ConversationAnalysis.status == "ok",
                        )
                    )).scalars()
                ) if bad else set()
                await bulk_upsert(
                    session, ConversationAnalysis, [r for r in bad if r["conversation_id"] not in good],
                    index_elements=["conversation_id"],
                    update_keys=["status", "error", "input_hash", "model", "analysed_at"],
                )
                # Briefs the Brief score has not been proven in. Written, so the
                # task can say so instead of reading as still waiting — and
                # never over an existing good analysis, for the same reason a
                # failure never is: a score that was produced is better than a
                # task that looks unexamined.
                held = []
                if plan.gated:
                    # Chunked for the same reason ``build_inputs`` is: everything
                    # held back for a language the judge is not checked in piles
                    # up across the whole candidate list, which has no ceiling.
                    scored_already: set[str] = set()
                    for chunk in in_chunks(r["conversation_id"] for r in plan.gated):
                        scored_already |= set(
                            (await session.execute(
                                select(ConversationAnalysis.conversation_id).where(
                                    ConversationAnalysis.conversation_id.in_(chunk),
                                    ConversationAnalysis.status == "ok",
                                )
                            )).scalars()
                        )
                    held = [r for r in plan.gated if r["conversation_id"] not in scored_already]
                    await bulk_upsert(
                        session, ConversationAnalysis, held,
                        index_elements=["conversation_id"], update_keys=_GATE_KEYS,
                    )
                superseded = await _drop_superseded_schedule_runs(session, plan.schedule_reps)
                stats = {
                    "candidates": plan.candidate_count,
                    "analysed": len(ok),
                    "failed": len(bad),
                    "unchanged": _progress.skipped,
                    "deferred": plan.deferred,
                    # Everything still owed when this run ended: held over by
                    # the per-run cap, plus whatever a rate limit left unsent.
                    # The number Run history shows.
                    "backlog": plan.deferred + len(held_back),
                    "superseded": superseded,
                    "model": model,
                    "analysis_mode": chosen,
                    "analysis_scope": chosen_scope,
                    "prompts_judged": len(prompt_judgements),
                }
                if chosen_scope == "sample":
                    stats["sample_per_week"] = per_week
                if plan.not_typed:
                    stats["not_typed"] = plan.not_typed
                if held:
                    # Not a failure and not a backlog: nothing is owed on these.
                    stats["language_not_validated"] = len(held)
                if since is not None:
                    stats["analysis_since"] = since.isoformat()
                if held_back:
                    stats["rate_limited"] = pressure["count"]
                    stats["waiting_for_quota"] = len(held_back)
                    if pressure["retry_after"] is not None:
                        stats["retry_after_seconds"] = pressure["retry_after"]
                if errors:
                    stats["first_error"] = errors[0]
                job = await session.get(JobRun, job.id)
                # Three outcomes, not two. A throttled run did what it could and
                # is owed the rest; a failed run means the configuration is
                # wrong, not the tasks. Calling back-pressure a failure is what
                # would put a red cross in Run history for working as designed.
                if held_back:
                    job.status = "throttled"
                    stats["detail"] = (
                        f"{len(held_back)} left for the next run: the analysis deployment is "
                        "rate limited or out of quota."
                    )
                elif todo and not ok:
                    job.status = "failed"
                else:
                    job.status = "success"
                if job.status == "failed":
                    stats["error"] = f"Every analysis call failed: {errors[0] if errors else 'unknown error'}"
                job.finished_at = datetime.now(timezone.utc)
                job.stats = stats
                await session.commit()
            _progress.status = {"failed": "failed", "throttled": "throttled"}.get(job.status, "completed")
            _progress.detail = stats.get("error") or stats.get("detail")
            logger.info("Analysis '%s': %s", job_name, stats)
            return stats
        except Exception as exc:
            _progress.status = "failed"
            # Shown on the progress line and kept on the job run, so it names
            # the failure rather than repeating the service's own wording
            # (``docs/specs/prompts-only-retention.md``).
            safe = safe_error(exc)
            _progress.detail = safe
            # The label, not a traceback. The model SDK's exception carries the
            # service's response, which quotes the brief we sent, and a
            # database error's representation carries the statement's bound
            # parameters. The traceback is given up deliberately, and the cost
            # is ours: a bug in this handler is harder to place from the log
            # alone.
            logger.error("Analysis '%s' failed: %s", job_name, safe)
            async with session_factory() as session:
                failed = await session.get(JobRun, job.id)
                if failed is not None and failed.status == "running":
                    failed.status = "failed"
                    failed.finished_at = datetime.now(timezone.utc)
                    failed.stats = {"error": safe}
                    await session.commit()
            raise
        finally:
            _progress.updated_at = datetime.now(timezone.utc).isoformat()


async def analyse_quietly(
    session_factory: SessionFactory, *, job_name: str, since: datetime | None = None
) -> dict[str, Any] | None:
    """Run analysis after a collection; skip silently when it isn't set up.

    ``since`` is the analysis lookback a backfill asked for; a scheduled
    collection passes none, which analyses everything that changed.
    """
    try:
        return await run_analysis(session_factory, job_name=job_name, since=since)
    except AnalysisError as exc:
        logger.info("Analysis skipped: %s", exc)
    except Exception as exc:  # noqa: BLE001 - never undo a collection
        # The same exception ``run_analysis`` re-raised, so logging a traceback
        # here would put back exactly what that handler withholds.
        logger.error("Analysis after collection failed: %s", safe_error(exc))
    return None
