"""Centralisation opportunities.

A use case that several people do separately — each with their own prompt,
brief, schedule or follow-ups — may be better delivered once: a shared Cowork
skill, a Copilot Studio agent, a Foundry agent, a Power Automate flow, or a
feature the organisation already has.

Every Copilot app since phase 7b, not Cowork alone (``docs/parity.md`` row 85):
a question five people type into Copilot Chat every Monday is as much a
candidate as a task five people brief Cowork with. The evidence says which apps
it happens in and how many of its conversations were handed over, because that
is what decides which routes are honest.

* **Which** use cases are candidates is decided here, deterministically: at
  least ``opportunity_min_people`` people (Settings), test activity left out.
* **How** each could be delivered is recommended by Azure OpenAI from the
  evidence — people, departments, sources, outputs, cadence and example
  briefs. Re-sent only when that evidence changes shape.

  Two pieces of that evidence have gone, because both were read from Copilot's
  replies and the replies are not stored
  (``docs/specs/prompts-only-retention.md``): how the handed-over tasks turned
  out, and how often a scheduled run found nothing. They are left out of the
  evidence rather than sent as zero or as "unclear", so the model is never told
  that every run found something.
* The administrator's **decision** (considering, planned, dismissed) is
  never touched by a re-run.

The same usage figures feed the Use cases page (:func:`aggregate`).
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import math
from collections import Counter
from datetime import date, datetime, timedelta, timezone
from typing import Any

from sqlalchemy import and_, func, or_, select

from shared.diagnostics import safe_error
from shared.models import (
    APP_LABEL,
    AppConfig,
    EntraUser,
    JobRun,
    Message,
    Opportunity,
    Schedule,
    Conversation,
    ConversationAnalysis,
    ConversationCredit,
    ConversationInsight,
    ConversationTool,
    UseCase,
)
from shared.upsert import bulk_upsert
from worker.analysis import DEMO_HASH, NO_IDENTIFIERS, Provider
from worker.aoai import build_provider
from worker.catalogue import label_key, label_map
from worker.ingest import SessionFactory

logger = logging.getLogger("worker.opportunities")

# Phase 7b: the evidence now says which Copilot apps a use case happens in, and
# the prompt tells the model not to recommend handing over work nobody hands over.
# Every opportunity is re-assessed once as a result — tens of model calls for a
# real tenant, not one per conversation, because a candidate needs several people
# behind it before it is ever assessed.
#
# opp-6: task outcomes and the empty-run rate are no longer in the evidence or
# in the prompt, because both were read from Copilot's replies. The bump is what
# stops the next run presenting an opp-5 recommendation — one that may rest on
# "most runs find nothing" — as current.
PROMPT_VERSION = "opp-6"
ROUTES = [
    "cowork_skill", "copilot_studio_agent", "foundry_agent", "power_automate",
    "existing_feature", "leave_as_is",
]
LEVELS = ["low", "medium", "high"]
DECISIONS = ["open", "considering", "planned", "dismissed"]
RECENT_DAYS = 28
# How many conversations :func:`stream_rows` holds at once. A round trip per
# chunk against a quarter of a million rows is 500 of them, which is cheap
# beside holding the lot; the figure is a balance, not a limit of anything.
STREAM_CHUNK = 500
SCHEDULED_KINDS = ("scheduled", "likely_scheduled")
MAX_EXAMPLE_CHARS = 600
# Sources that aren't anyone's own mailbox, calendar, chats or files.
SHARED_SOURCES = {"web", "line_of_business_system"}

SYSTEM_PROMPT = f"""You advise an organisation on Microsoft Copilot. People use it in two ways: they ask Copilot Chat or an app's Copilot (Word, Excel, Outlook, Teams) a question and get an answer back, or they brief Copilot Cowork — an agent that does multi-step work across Outlook, Teams, SharePoint/OneDrive, the web and files, on demand or on a schedule.

You receive one use case that several people do separately, with evidence: which Copilot apps it happens in, how many of those conversations were handed over to Cowork, how many people and departments, how many tasks and scheduled runs, the sources Copilot read and where results went, task types, the tools it used, and example briefs. Recommend how the organisation could deliver this work once instead of everyone doing it separately — or say it should be left as it is.

The evidence says nothing about how any of this work turned out, and nothing about how often a scheduled run found anything, because what Copilot replied is not kept. Do not assume either way, and do not claim a route would produce better results or fewer wasted runs.

Read "cowork_tasks" before you choose a route. It is how many of these conversations were handed over to Cowork to run. When it is 0, nobody delegates this work — people are typing a question and reading the answer — so cowork_skill is not available to you: the honest routes are a Copilot Studio agent (if the sources and output are shared), existing_feature, or leave_as_is, and a shared prompt template is worth naming in shared_part rather than as a route. Do not propose scheduling, automating or handing over work the evidence does not show anybody handing over.

ROUTES
- cowork_skill: a shared Cowork skill or prompt template. Best when each person's own context is the point (my inbox, my calendar, my files) and people do it slightly differently: one well-written brief everyone uses, run with their own access.
- copilot_studio_agent: a Copilot Studio agent published to Teams. Best when the sources and output are the same for a group (a team's news brief, a renewals register, questions about a line-of-business system such as Dynamics), so it can run once and be shared; supports connectors, triggers and schedules.
- foundry_agent: an Azure AI Foundry agent. Best when it needs custom code, bespoke data or retrieval, heavy processing, several systems integrated, or formal evaluation.
- power_automate: a Power Automate flow or Logic App. Best when the work is deterministic with no judgement (notify me when X arrives, copy or file things, a fixed report) — cheaper and more reliable than a model running on a timer.
- existing_feature: something Microsoft 365 already does — name it in existing_feature (for example Outlook rules or VIP notifications, Teams meeting recap, the Viva Insights briefing email, Copilot summarise in Outlook).
- leave_as_is: the variation between people is the value, or the volume is too small to be worth centralising.

Decide in this order:
1. Whose data is it? "data_scope" in the evidence says. Work on each person's own mailbox, calendar, chats or files is personal: the shared part is the brief, not the data, so prefer cowork_skill or existing_feature — an agent built once can't act on everyone's own mailbox. Work on shared data (a site, a channel, a system, the public web) can run once for the group: prefer copilot_studio_agent, or foundry_agent if it is complex.
2. Is there judgement in it? If not, power_automate.
3. Does Microsoft 365 already do it? Then existing_feature.

Write for an IT or business decision-maker. Be specific to the evidence; don't invent systems, teams or numbers that aren't in it. The example briefs are evidence only: don't repeat their specifics. {NO_IDENTIFIERS}
- title: 4–8 words naming the opportunity, e.g. "One shared weekly inbox review".
- route_reason: two sentences on why this route fits the evidence.
- alternative_route and alternative_reason: the next-best route and one sentence on when it would be better.
- proposal: two to four sentences on what to build or change.
- shared_part: what would be built once. personal_part: what still differs per person ("none" if nothing).
- existing_feature: the feature's name if route is existing_feature, otherwise an empty string.
- benefit: one sentence on what the organisation gains — time, consistency, one brief instead of many. Not better outcomes and not fewer wasted runs: nothing in the evidence measures either. When "credits_per_month" is given, it is an estimate of the Copilot Credits this work uses a month; you may say whether the route would use fewer, but don't invent a figure for the saving.
- effort and confidence: low, medium or high."""


def opportunity_schema() -> dict[str, Any]:
    text = {"type": "string"}
    props = {
        "title": text,
        "route": {"type": "string", "enum": ROUTES},
        "route_reason": text,
        "alternative_route": {"type": "string", "enum": ROUTES},
        "alternative_reason": text,
        "proposal": text,
        "shared_part": text,
        "personal_part": text,
        "existing_feature": text,
        "benefit": text,
        "effort": {"type": "string", "enum": LEVELS},
        "confidence": {"type": "string", "enum": LEVELS},
    }
    return {"type": "object", "properties": props, "required": list(props), "additionalProperties": False}


# --- usage per use case -----------------------------------------------------------
#: What every caller here means by "a real conversation": one the insights pass
#: has not marked as excluded. Named rather than written out in two places
#: because :func:`aggregate_stream` has to add to this default rather than
#: replace it, and two copies of it would be two definitions of the population.
NOT_EXCLUDED = func.coalesce(ConversationInsight.excluded, False).is_(False)

#: Above this many schedules, :func:`_can_be_counted` stops listing their ids
#: and asks for any scheduled conversation instead. PostgreSQL takes 65,535
#: bound parameters in one statement and SQLite 32,766, so a tenant with more
#: schedules than this would turn a narrowing into a hard error. The wider
#: condition is still a narrowing and the answer is the same either way —
#: :func:`resolve` does the final say in Python regardless.
MAX_LISTED_SCHEDULES = 20_000


def _rows_query(conditions: list[Any] | None = None) -> Any:
    """The statement behind :func:`fetch_rows` and :func:`stream_rows`.

    One copy, because the two differ only in how the answer is consumed and a
    second column list would be a second definition of what a conversation is
    for the Use cases and Opportunities pages.
    """
    if conditions is None:
        conditions = [NOT_EXCLUDED]
    q = (
        select(
            Conversation.conversation_id, Conversation.user_id, Conversation.started_at, Conversation.conversation_date, Conversation.first_prompt_id,
            APP_LABEL.label("app_name"), Conversation.is_cowork,
            EntraUser.department, ConversationInsight.kind, ConversationInsight.schedule_id,
            ConversationInsight.local_started_at,
            ConversationAnalysis.use_case, ConversationAnalysis.scored, ConversationAnalysis.delegation_score.label("score"),
            ConversationAnalysis.task_type, ConversationAnalysis.business_function,
            ConversationAnalysis.data_sources, ConversationAnalysis.destinations, ConversationAnalysis.complexity,
            ConversationAnalysis.summary, ConversationCredit.credits,
        )
        .select_from(Conversation)
        .outerjoin(EntraUser, EntraUser.user_id == Conversation.user_id)
        .outerjoin(ConversationInsight, ConversationInsight.conversation_id == Conversation.conversation_id)
        .outerjoin(ConversationAnalysis, and_(ConversationAnalysis.conversation_id == Conversation.conversation_id, ConversationAnalysis.status == "ok"))
        # ``conversation_credits``, the measured table: what Microsoft's billing
        # sessions say each task cost. The uploaded export's share-out is a
        # different figure and is never mixed in with this one; it is retired
        # in 8d. ``api.metrics._task_query`` joins the same table for the same
        # reason, and these two have to agree or the Use cases page and the
        # Cost page would show different credits for the same work.
        .outerjoin(ConversationCredit, ConversationCredit.conversation_id == Conversation.conversation_id)
    )
    return q.where(and_(*conditions)) if conditions else q


async def stream_rows(session, conditions: list[Any] | None = None):
    """The same rows as :func:`fetch_rows`, one at a time off a server cursor.

    For the callers that only add each row into a tally and never look at it
    again. Twenty-one columns for every conversation in the tenant is the
    largest single allocation this product makes — on a 25,000-person tenant the
    whole of it was in memory at once before anything was counted (issue #93) —
    and nothing in :func:`aggregate` needs two rows at the same time.

    **One streamed query at a time on a session.** A streaming result holds a
    cursor open, and on SQLite a second statement issued on the same connection
    while that cursor is live is not guaranteed to work: the rule is to finish
    the loop before asking the session for anything else. :func:`usage` below
    reads both of its lookup tables *before* it opens this, deliberately, and
    that ordering is load-bearing rather than tidy.

    ``yield_per`` is what makes this a stream at all, and is not decoration.
    :meth:`AsyncSession.stream` on its own asks for a server-side cursor and
    then buffers the whole result anyway — measured here, 7,000 conversations
    peaked within 10 KiB of the fetch-everything version, so the change would
    have bought nothing. With it the pass holds ``STREAM_CHUNK`` rows and no
    more, whatever the tenant's size.

    **Rows are taken a chunk at a time, not one at a time, and that is the
    whole speed of this function.** Asking an async result for one row crosses
    the greenlet boundary SQLAlchemy puts between async code and its own
    synchronous driver calls, and that crossing costs far more than reading a
    row does. Written as ``async for row in result`` it is paid once per row:
    on a 25,000-person tenant with 640,000 conversations it came to fifteen
    seconds of doing nothing, on every request to Use cases, Opportunities,
    Patterns, Your coaching and People coaching, which is what made those five
    pages slower after issue #93's memory work than they were before it.
    :meth:`AsyncResult.partitions` crosses once per ``STREAM_CHUNK`` rows
    instead, so the same work costs a five-hundredth of the crossings. The
    generator still yields one row at a time, because that is what
    :func:`aggregate_stream` wants and a plain Python generator is free, and
    memory is unchanged: a partition is the buffer ``yield_per`` was already
    holding, not a second copy of it.
    """
    result = await session.stream(_rows_query(conditions).execution_options(yield_per=STREAM_CHUNK))
    async for chunk in result.partitions(STREAM_CHUNK):
        for row in chunk:
            yield row


async def fetch_rows(session, conditions: list[Any] | None = None) -> list[Any]:
    """Every conversation with what's known about it, filtered by ``conditions``
    (defaults to every Copilot app, leaving test activity out).

    Still a list, on purpose: :mod:`api.metrics` indexes and re-iterates what
    this returns, so the streaming version is :func:`stream_rows` beside it
    rather than a change of contract here.

    The default was Cowork only until phase 7b. It is every app now because the
    pages built on these rows widened — Use cases and Opportunities are "across
    every app" (``docs/parity.md`` rows 84 and 85) — and because the alternative
    does not work: this module cannot import :class:`api.metrics.TaskFilter` to
    be handed widened conditions, since :mod:`api.metrics` imports *this* module.
    Flipping the default is the only route that is not a cycle, and it keeps the
    worker's candidate set identical to what the page shows.

    A caller that needs Cowork only passes ``TaskFilter().conditions()``, which
    carries ``COWORK_ONLY``. Two in :mod:`api.metrics` did until phase 7c — the
    *How you compare* boards — and they now pass
    ``TaskFilter(cowork_only=False).conditions()`` instead. That is deliberately
    still spelled out rather than left to this default: what those two boards
    need is to count *the same population as each other*, and a filter written
    out at the call site is what makes a later change to one of them obviously
    wrong beside the other.
    """
    return (await session.execute(_rows_query(conditions))).all()


async def schedule_labels(session) -> dict[str, str]:
    """schedule_id -> the use-case label of whichever of its runs was analysed."""
    rows = (
        await session.execute(
            select(ConversationAnalysis.schedule_id, ConversationAnalysis.use_case, ConversationAnalysis.scored)
            .where(ConversationAnalysis.status == "ok", ConversationAnalysis.schedule_id.is_not(None),
                   ConversationAnalysis.use_case.is_not(None))
            .order_by(ConversationAnalysis.scored, ConversationAnalysis.analysed_at.desc())
        )
    ).all()
    out: dict[str, str] = {}
    for sid, uc, _scored in rows:
        out.setdefault(sid, uc)  # an unscored run first: it is the schedule itself
    return out


def resolve(row: Any, labels: dict[str, str], sched: dict[str, str]) -> str | None:
    """The catalogue entry a task belongs to; scheduled runs borrow their schedule's."""
    label = row.use_case or (sched.get(row.schedule_id) if row.schedule_id else None)
    return labels.get(label_key(label)) if label else None


def trend(recent: int, prior: int, first_seen: date | None, today: date) -> str:
    """By people active in the last four weeks against the four before."""
    if first_seen and (today - first_seen).days < RECENT_DAYS:
        return "new"
    if recent == 0 and prior == 0:
        return "quiet"
    if recent >= prior + 1 and recent >= 1.5 * max(prior, 1):
        return "growing"
    if prior >= 2 and recent <= prior / 2:
        return "declining"
    return "steady"


def _accumulate(
    out: dict[str, dict[str, Any]],
    r: Any,
    labels: dict[str, str],
    sched: dict[str, str],
    recent_from: date,
    prior_from: date,
) -> None:
    """Add one conversation into the tally. One copy of this loop body.

    Pulled out of :func:`aggregate` so that the list version and the streaming
    version share it rather than keeping two copies in step. Nothing in here
    looks at any row but ``r``, which is what makes streaming possible at all.
    """
    uid = resolve(r, labels, sched)
    if uid is None:
        return
    u = out.setdefault(uid, {
        "people": set(), "departments": set(), "tasks": 0, "typed": 0, "scheduled_runs": 0,
        "schedules": set(), "recent_people": set(), "prior_people": set(),
        # Which Copilot apps this use case happens in, and how many of its
        # conversations are Cowork tasks. A recommendation depends on it: a
        # shared Cowork skill is not a route for work nobody hands over.
        "apps": Counter(), "cowork_tasks": 0,
        "first": None, "last": None, "types": Counter(), "functions": Counter(),
        "sources": Counter(), "destinations": Counter(), "complexity": Counter(),
        "scores": [], "summaries": [], "conversation_ids": [], "typed_ids": [],
        "credits": 0.0, "costed": 0, "credit_months": set(),
    })
    # Three tallies this used to keep are gone, not zeroed: how many scheduled
    # runs found nothing, what those runs cost, and how the analysed tasks turned
    # out. All three were read from Copilot's replies, which are not stored
    # (``docs/specs/prompts-only-retention.md``), and a zero here would have
    # reached the model and the Use cases page as "every run found something".
    u["tasks"] += 1
    if r.credits is not None:
        u["credits"] += r.credits
        u["costed"] += 1
        if r.conversation_date is not None:
            u["credit_months"].add((r.conversation_date.year, r.conversation_date.month))
    u["people"].add(r.user_id)
    u["apps"][getattr(r, "app_name", None) or "Unknown"] += 1
    if getattr(r, "is_cowork", False):
        u["cowork_tasks"] += 1
    if r.department:
        u["departments"].add(r.department)
    kind = r.kind or "typed"
    if kind in SCHEDULED_KINDS:
        u["scheduled_runs"] += 1
    else:
        u["typed"] += 1
        if r.first_prompt_id:
            u["typed_ids"].append((r.started_at, r.user_id, r.conversation_id))
    if r.schedule_id and kind in SCHEDULED_KINDS + ("schedule_setup",):
        u["schedules"].add(r.schedule_id)
    d = r.conversation_date
    if d is not None:
        u["first"] = d if u["first"] is None or d < u["first"] else u["first"]
        u["last"] = d if u["last"] is None or d > u["last"] else u["last"]
        if d >= recent_from:
            u["recent_people"].add(r.user_id)
        elif d >= prior_from:
            u["prior_people"].add(r.user_id)
    u["conversation_ids"].append(r.conversation_id)
    if r.use_case:  # only tasks analysed themselves carry these
        u["types"][r.task_type or "other"] += 1
        u["functions"][r.business_function or "other"] += 1
        u["complexity"][r.complexity or "medium"] += 1
        for s in r.data_sources or []:
            u["sources"][s] += 1
        for s in r.destinations or []:
            u["destinations"][s] += 1
        if r.scored and r.score is not None:
            u["scores"].append(r.score)
        if r.summary and len(u["summaries"]) < 6 and r.summary not in u["summaries"]:
            u["summaries"].append(r.summary[:240])


def _windows(today: date | None) -> tuple[date, date, date]:
    """Today, and the two four-week windows the trend compares."""
    today = today or datetime.now(timezone.utc).date()
    recent_from = today - timedelta(days=RECENT_DAYS)
    return today, recent_from, recent_from - timedelta(days=RECENT_DAYS)


def _finish(out: dict[str, dict[str, Any]], today: date) -> dict[str, dict[str, Any]]:
    """The one figure that needs the whole tally rather than one row."""
    for u in out.values():
        u["trend"] = trend(len(u["recent_people"]), len(u["prior_people"]), u["first"], today)
    return out


def aggregate(
    rows: list[Any], labels: dict[str, str], sched: dict[str, str], today: date | None = None
) -> dict[str, dict[str, Any]]:
    """Usage per catalogue entry over ``rows``."""
    today, recent_from, prior_from = _windows(today)
    out: dict[str, dict[str, Any]] = {}
    for r in rows:
        _accumulate(out, r, labels, sched, recent_from, prior_from)
    return _finish(out, today)


def _can_be_counted(sched: dict[str, str]) -> Any:
    """Only the conversations :func:`_accumulate` will not throw away.

    :func:`resolve` discards any row that carries neither a use case of its own
    nor a schedule whose use case is known, and on a real tenant that is almost
    all of them: analysis scores a sample, so a 640,000-conversation tenant may
    have a few thousand rows that can land anywhere in the tally and 630,000
    that are read, examined and dropped. Asking the database for them was the
    rest of why the Use cases, Opportunities, Patterns, Your coaching and
    People coaching pages took the better part of twenty seconds — the work was
    proportional to how much Copilot the organisation uses rather than to how
    much of it has been analysed.

    This is a narrowing, not a rule: ``resolve`` still decides. Anything this
    lets through that it would discard costs a row; nothing it keeps out could
    have been counted.
    """
    counted = ConversationAnalysis.use_case.is_not(None)
    if not sched:
        return counted
    if len(sched) > MAX_LISTED_SCHEDULES:
        return or_(counted, ConversationInsight.schedule_id.is_not(None))
    return or_(counted, ConversationInsight.schedule_id.in_(list(sched)))


async def aggregate_stream(
    session,
    labels: dict[str, str],
    sched: dict[str, str],
    conditions: list[Any] | None = None,
    today: date | None = None,
) -> dict[str, dict[str, Any]]:
    """:func:`aggregate`'s answer, without the rows ever being a list.

    ``labels`` and ``sched`` are arguments rather than read in here because they
    are two more queries, and they have to be finished before the stream opens —
    see :func:`stream_rows`. They also decide which rows are worth reading at
    all: see :func:`_can_be_counted`, which is added to the caller's conditions
    rather than replacing them.
    """
    today, recent_from, prior_from = _windows(today)
    narrowed = list(conditions) if conditions is not None else [NOT_EXCLUDED]
    narrowed.append(_can_be_counted(sched))
    out: dict[str, dict[str, Any]] = {}
    async for r in stream_rows(session, narrowed):
        _accumulate(out, r, labels, sched, recent_from, prior_from)
    return _finish(out, today)


async def usage(session, conditions: list[Any] | None = None) -> dict[str, dict[str, Any]]:
    """Usage per catalogue entry across the whole selection.

    The two lookup tables are read first and the conversations are streamed
    after them, in that order and not the other way round: a streamed result
    holds a cursor open, and asking the same session for something else while
    it is live is the one thing :func:`stream_rows` says not to do.
    """
    labels, sched = await label_map(session), await schedule_labels(session)
    return await aggregate_stream(session, labels, sched, conditions)


# --- candidates and evidence -------------------------------------------------------
async def candidate_ids(session, min_people: int | None = None) -> tuple[dict[str, dict], dict[str, UseCase]]:
    """Use cases done by at least ``min_people`` people, with their usage."""
    if min_people is None:
        cfg = await session.get(AppConfig, 1)
        min_people = (cfg.opportunity_min_people if cfg else None) or 3
    entries = {u.use_case_id: u for u in (await session.execute(select(UseCase))).scalars()}
    use = await usage(session)
    picked = {
        uid: u for uid, u in use.items()
        if len(u["people"]) >= min_people
        and uid in entries
        and entries[uid].task_type != "test_or_demo"
    }
    return picked, entries


def _top(counter: Counter, n: int = 4) -> list[str]:
    return [k for k, _ in counter.most_common(n)]


def credits_per_month(u: dict[str, Any]) -> float | None:
    """Credits a month, over the months this use case has costed tasks in."""
    if not u.get("costed"):
        return None
    return round(u["credits"] / max(1, len(u["credit_months"])), 1)


async def evidence(session, entry: UseCase, u: dict[str, Any]) -> dict[str, Any]:
    """What the recommendation rests on. Shown in the UI and hashed: it is
    bucketed so that one more task doesn't trigger a new call."""
    cadences = sorted(set(
        (await session.execute(
            select(Schedule.cadence_label).where(Schedule.schedule_id.in_(u["schedules"] or {""}))
        )).scalars()
    ))
    groups = Counter(
        g for g, in (await session.execute(
            select(ConversationTool.tool_group).where(ConversationTool.conversation_id.in_(u["conversation_ids"][:2000]), ConversationTool.hidden.is_(False))
        )).all()
    )
    # The earliest typed brief from each of up to three people: stable as more arrive.
    seen: set[str] = set()
    picks: list[str] = []
    for _started, uid, tid in sorted(u["typed_ids"], key=lambda x: (x[0] is None, x[0])):
        if uid in seen:
            continue
        seen.add(uid)
        picks.append(tid)
        if len(picks) == 3:
            break
    briefs: list[str] = []
    if picks:
        first = dict((await session.execute(
            select(Conversation.conversation_id, Message.text)
            .join(Message, and_(Message.conversation_id == Conversation.conversation_id, Message.message_id == Conversation.first_prompt_id))
            .where(Conversation.conversation_id.in_(picks))
        )).all())
        briefs = [(first.get(t) or "")[:MAX_EXAMPLE_CHARS] for t in picks if first.get(t)]
    runs = u["scheduled_runs"]
    sources = set(u["sources"])
    shared = sources & SHARED_SOURCES
    scope = (
        "shared data (the web, a business system)" if shared and not sources - SHARED_SOURCES
        else "each person's own Microsoft 365 data" if sources and not shared
        else "a mix of each person's own data and shared sources" if sources
        else "unknown"
    )
    return {
        "use_case": entry.name,
        "description": entry.description,
        "data_scope": scope,
        # Which Copilot apps the work happens in, commonest first, and how many
        # of the conversations were handed over to Cowork. ``cowork_tasks: 0``
        # means nobody delegates this — the model is told so in as many words,
        # because the Cowork routes presuppose handed-over work.
        "apps": _top(u.get("apps") or Counter(), 5),
        "cowork_tasks": u.get("cowork_tasks", 0),
        "people": len(u["people"]),
        "departments": sorted(u["departments"]),
        "tasks_typed": u["typed"],
        "scheduled_runs": runs,
        "schedules": len(u["schedules"]),
        "cadences": cadences,
        "task_types": _top(u["types"], 3),
        "business_functions": _top(u["functions"], 2),
        "sources": _top(u["sources"], 5),
        "destinations": _top(u["destinations"], 4),
        "complexity": _top(u["complexity"], 1),
        "average_brief": round(sum(u["scores"]) / len(u["scores"]), 1) if u["scores"] else None,
        # From Microsoft's billing sessions, per task; None when no task in this
        # use case has a credit figure yet.
        "credits_per_month": credits_per_month(u),
        "tool_groups": _top(groups, 6),
        "summaries": u["summaries"][:5],
        "example_briefs": briefs,
    }


def evidence_hash(ev: dict[str, Any], model: str) -> str:
    """Counts are bucketed (powers of two), so growth alone rarely re-sends."""
    def bucket(n: Any) -> Any:
        return int(math.log2(n)) if isinstance(n, int) and n > 0 else n

    shape = {
        **ev,
        "tasks_typed": bucket(ev["tasks_typed"]),
        "scheduled_runs": bucket(ev["scheduled_runs"]),
        "average_brief": None if ev["average_brief"] is None else round(ev["average_brief"]),
        "credits_per_month": None if not ev.get("credits_per_month") else int(math.log2(ev["credits_per_month"] + 1)),
        "summaries": None,
        "tool_groups": sorted(ev["tool_groups"]),
    }
    raw = json.dumps(shape, sort_keys=True, ensure_ascii=False) + "|" + model + "|" + PROMPT_VERSION
    return hashlib.sha256(raw.encode()).hexdigest()[:24]


def _pick(value: Any, allowed: list[str], default: str) -> str:
    return value if value in allowed else default


def to_row(use_case_id: str, ev: dict[str, Any], result: dict[str, Any], *, model: str, digest: str) -> dict[str, Any]:
    def text(key: str, limit: int = 800) -> str | None:
        return (str(result.get(key) or "").strip()[:limit]) or None

    route = _pick(result.get("route"), ROUTES, "leave_as_is")
    alt = _pick(result.get("alternative_route"), ROUTES, "leave_as_is")
    return {
        "use_case_id": use_case_id,
        "status": "ok",
        "error": None,
        "input_hash": digest,
        "model": model,
        "analysed_at": datetime.now(timezone.utc),
        "evidence": ev,
        "route": route,
        "route_reason": text("route_reason"),
        "alternative_route": None if alt == route else alt,
        "alternative_reason": None if alt == route else text("alternative_reason"),
        "title": text("title", 120),
        "proposal": text("proposal", 1200),
        "shared_part": text("shared_part"),
        "personal_part": text("personal_part"),
        "existing_feature": text("existing_feature", 120) if route == "existing_feature" else None,
        "benefit": text("benefit"),
        "effort": _pick(result.get("effort"), LEVELS, "medium"),
        "confidence": _pick(result.get("confidence"), LEVELS, "medium"),
    }


_ROW_KEYS = [
    "status", "error", "input_hash", "model", "analysed_at", "evidence", "route", "route_reason",
    "alternative_route", "alternative_reason", "title", "proposal", "shared_part", "personal_part",
    "existing_feature", "benefit", "effort", "confidence",
]


# --- the job ----------------------------------------------------------------------
_lock = asyncio.Lock()


def is_running() -> bool:
    return _lock.locked()


async def run_opportunities(
    session_factory: SessionFactory,
    *,
    provider: Provider | None = None,
    model: str | None = None,
    force: bool = False,
    job_name: str = "opportunities",
) -> dict[str, Any]:
    """Recommend a route for each candidate whose evidence changed."""
    if _lock.locked():
        raise RuntimeError("Opportunities are already being assessed.")
    async with _lock:
        async with session_factory() as session:
            cfg = await session.get(AppConfig, 1)
            if provider is None:
                if cfg is None or not (cfg.aoai_endpoint and cfg.aoai_key_encrypted):
                    raise RuntimeError("Azure OpenAI is not configured yet.")
                provider = build_provider(cfg)
            model = model or (cfg.aoai_deployment if cfg else None) or "model"
            job = JobRun(job_name=job_name, status="running")
            session.add(job)
            await session.commit()
            job_id = job.id
        stats: dict[str, Any] = {"candidates": 0, "assessed": 0, "unchanged": 0, "failed": 0}
        errors: list[str] = []
        try:
            async with session_factory() as session:
                picked, entries = await candidate_ids(session)
                known = {
                    o.use_case_id: (o.input_hash, o.status)
                    for o in (await session.execute(select(Opportunity))).scalars()
                }
                todo = []
                for uid, u in picked.items():
                    ev = await evidence(session, entries[uid], u)
                    digest = evidence_hash(ev, model)
                    prev = known.get(uid)
                    if prev and prev[0] == DEMO_HASH:
                        stats["unchanged"] += 1
                        continue
                    if not force and prev and prev == (digest, "ok"):
                        stats["unchanged"] += 1
                        continue
                    todo.append((uid, ev, digest))
                stats["candidates"] = len(picked)
            rows: list[dict] = []
            failed: list[dict] = []
            schema = opportunity_schema()
            sem = asyncio.Semaphore(3)

            async def one(uid: str, ev: dict, digest: str) -> None:
                async with sem:
                    try:
                        result = await provider.complete_json(
                            system=SYSTEM_PROMPT,
                            user=json.dumps(ev, ensure_ascii=False, indent=1),
                            schema=schema,
                            schema_name="centralisation_opportunity",
                        )
                        rows.append(to_row(uid, ev, result, model=model, digest=digest))
                    except Exception as exc:  # noqa: BLE001 - recorded per candidate
                        # The failure's type, status and code, never its
                        # wording: this is stored on the opportunity and read
                        # back on screen
                        # (``docs/specs/prompts-only-retention.md``).
                        safe = safe_error(exc)
                        errors.append(safe)
                        failed.append({
                            "use_case_id": uid, "status": "failed", "error": safe,
                            "input_hash": None, "model": model,
                            "analysed_at": datetime.now(timezone.utc), "evidence": ev,
                        })

            await asyncio.gather(*(one(*t) for t in todo))
            async with session_factory() as session:
                await bulk_upsert(session, Opportunity, rows, index_elements=["use_case_id"], update_keys=_ROW_KEYS)
                good = set((await session.execute(
                    select(Opportunity.use_case_id).where(Opportunity.status == "ok")
                )).scalars())
                await bulk_upsert(
                    session, Opportunity, [r for r in failed if r["use_case_id"] not in good],
                    index_elements=["use_case_id"],
                    update_keys=["status", "error", "input_hash", "model", "analysed_at", "evidence"],
                )
                stats["assessed"] = len(rows)
                stats["failed"] = len(failed)
                job = await session.get(JobRun, job_id)
                job.status = "failed" if todo and not rows else "success"
                if errors:
                    stats["first_error"] = errors[0]
                job.finished_at = datetime.now(timezone.utc)
                job.stats = stats
                await session.commit()
            logger.info("Opportunities '%s': %s", job_name, stats)
            return stats
        except Exception as exc:
            # The label, not a traceback: a model call's exception carries the
            # service's whole reply, which quotes the evidence we sent, and a
            # database error's representation carries the statement's bound
            # parameters. The traceback is given up deliberately, and the cost
            # is ours — a bug in this handler is harder to place from the log
            # alone.
            safe = safe_error(exc)
            logger.error("Opportunities '%s' failed: %s", job_name, safe)
            async with session_factory() as session:
                job = await session.get(JobRun, job_id)
                job.status = "failed"
                job.finished_at = datetime.now(timezone.utc)
                # Named, not quoted: Run history shows this one
                # (``docs/specs/prompts-only-retention.md``).
                job.stats = {**stats, "error": safe}
                await session.commit()
            raise


async def opportunities_quietly(session_factory: SessionFactory, *, job_name: str) -> dict[str, Any] | None:
    try:
        return await run_opportunities(session_factory, job_name=job_name)
    except RuntimeError as exc:
        logger.info("Opportunities skipped: %s", exc)
    except Exception as exc:  # noqa: BLE001 - never undo what came before
        logger.error("Opportunity assessment failed: %s", safe_error(exc))
    return None
