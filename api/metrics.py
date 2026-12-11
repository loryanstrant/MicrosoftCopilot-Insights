"""SQL metrics for the Cowork dashboards.

All aggregation happens here (never in the client), over ``conversations`` (one
row per Copilot conversation, rebuilt from its messages), ``messages`` (the
prompts and responses themselves) and ``entra_users`` (directory attributes for
slicing by person, department, manager and country).

Everything that lists or counts tasks funnels through one filtered selection
(:meth:`TaskFilter.conditions` over :func:`_task_query`) so every figure slices
by the same dimensions: date range, person, department, manager and country.

``conversations`` holds every Copilot app, and the Cowork figures in this module
say so by asking: :meth:`TaskFilter.conditions` prepends ``COWORK_ONLY`` unless
the filter says otherwise. Phase 7b turned that into a choice the route makes —
Conversations, Use cases, Opportunities and Patterns ask for every app — and
phase 7c did the same for the coaching surfaces, so Prompt quality, People
coaching, *Your coaching* and *How you compare* now count a prompt somebody
typed into any Copilot app. What stays Cowork is what only means anything about
a handed-over task: schedules, wastage, tools and credits
(``docs/parity.md``). The names here still say "task", which is what the Cowork
half holds; the collection surfaces in :mod:`api.routers.admin` say
"conversation".

**Nothing here reports what Copilot replied, because no reply is stored**
(``docs/specs/prompts-only-retention.md``). Every figure that was read from a
reply — how a task turned out, how long it took, whether a scheduled run found
anything — is answered *unavailable* and never 0, ``false`` or "completed". The
fields that were only ever a reply count are gone from the payloads altogether
rather than sent as nothing.
"""
from __future__ import annotations

import statistics
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from typing import Any, Protocol

from sqlalchemy import and_, case, distinct, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from api import observed_usage
from shared import governance as gov
from shared import request_cache
from shared.copilot_apps import surface_name
from shared.db import gather_reads
from shared.language import NOT_VALIDATED_STATUS, language_name
from shared.models import (
    APP_LABEL,
    COWORK_ONLY,
    UNKNOWN_APP,
    AppConfig,
    AzureDailyCost,
    Conversation,
    ConversationAnalysis,
    ConversationApproval,
    ConversationAudit,
    ConversationCredit,
    ConversationFile,
    ConversationInsight,
    ConversationTool,
    CreditBalance,
    CreditDayStatus,
    CreditFundingMonth,
    EntraUser,
    Finding,
    JobRun,
    LicensedUser,
    Message,
    MessageAnalysis,
    Opportunity,
    Schedule,
    UseCase,
    UseCaseLabel,
)
from shared.tools import approval_label, model_label
from worker import catalogue as catalogue_mod
from worker import costs as costs_mod
from worker import headroom as headroom_mod
from worker import opportunities as opp_mod
from worker.analysis import LEVERS, NO_IDENTIFIERS
from worker.taskcredits import HISTORICAL_BASES
from worker.transforms import ORIGIN_SYSTEM, ORIGIN_TYPED

#: Does this conversation hold anything a person actually typed?
#:
#: A conversation whose every prompt was raised by something rather than written
#: by somebody has no brief to judge, so the analysis deliberately writes no row
#: for it (:func:`worker.analysis._plan` counts those as ``not_typed``). Left out
#: of this test, such a conversation counts as still-awaiting for ever: it never
#: becomes eligible, so the coverage line would say the scores are partial long
#: after the work had finished — and a banner that is always on is a banner
#: nobody reads. A schedule's setup is the exception and is still owed: its
#: words are Cowork's, so it is classified rather than scored.
#:
#: **Indexed, and the index matches this condition word for word.** Both
#: callers ask this of every conversation in the tenant, and where it sits
#: under an ``OR`` the planner cannot fold it into a join — so on the
#: 25,000-person load test it ran 631,132 times for one figure.
#: ``ix_messages_typed_prompt`` (migration 0026) is a partial index over
#: exactly the rows this accepts, which turns each of those into an index-only
#: probe. A change to the condition below without the same change to the index
#: leaves five pages slow and nothing failing, so the two are written to be
#: read together.
#:
#: **Public, and imported rather than rewritten, because the other way round
#: cost six seconds.** The Administration page used to ask the same question in
#: its own words — ``prompt_origin IS NULL OR prompt_origin <> 'system'``
#: instead of the ``coalesce`` below. The two mean the same thing and return
#: the same number, but a planner decides whether a partial index applies by
#: matching expressions rather than by understanding them, so that page never
#: used the index and spent 5.9 of its 6.1 seconds on this one count (issue
#: #93). A second copy of this condition is a slow page waiting to happen;
#: there is one of it, and callers import it.
HAS_TYPED_PROMPT = (
    select(Message.message_id)
    .where(
        Message.conversation_id == Conversation.conversation_id,
        Message.user_id == Conversation.user_id,
        Message.kind == "prompt",
        Message.text.is_not(None),
        Message.text != "",
        func.coalesce(Message.prompt_origin, ORIGIN_TYPED) != ORIGIN_SYSTEM,
    )
    .exists()
)

#: The held-back analysis row as the EXISTS below reads it. See the note on that
#: subquery for why it cannot be the table itself.
_GateExists = aliased(ConversationAnalysis, name="gate_exists")

#: Was this conversation held back from scoring because of what it was written in?
#:
#: The brief-quality framework is calibrated in English only, so the worker
#: records ``language_not_validated`` instead of a score for a brief written in
#: anything else (:mod:`shared.language`). Such a row is not an analysis, so the
#: ok-only join in :func:`_task_query` leaves it NULL — and without this test it
#: would read as still-awaiting for ever, exactly the trap
#: :data:`HAS_TYPED_PROMPT` exists to avoid. Nothing is owed on these: they are
#: counted and named on the coverage line instead.
#: Written against its own alias, and correlated by hand. :func:`_task_query`
#: already joins ``conversation_analysis`` for a good analysis, and an EXISTS
#: over the same table auto-correlates its only FROM away against that join —
#: leaving a subquery with nothing to select from, which SQLAlchemy refuses.
_GATED_BY_LANGUAGE = (
    select(_GateExists.conversation_id)
    .where(
        _GateExists.conversation_id == Conversation.conversation_id,
        _GateExists.status == NOT_VALIDATED_STATUS,
    )
    .correlate(Conversation)
    .exists()
)

#: A person's weakest lever is only worth naming while it is still below this.
#: Levers are rated 0-3, so 2.5 sits between "usually adequate" and "usually
#: specific and actionable".
FOCUS_BELOW = 2.5

# Manager directory alias (self-join on entra_users for the manager's name).
_Mgr = aliased(EntraUser, name="mgr")
# The same analysis row again, for reading what a held-back task was held back
# for. :func:`_task_query` joins ``conversation_analysis`` restricted to a good
# analysis, so the gated row is invisible through that join and needs its own.
_Gate = aliased(ConversationAnalysis, name="gate")
# The first prompt of a task, which stands in as its title until analysis
# gives the task a proper one.
_First = aliased(Message, name="first_prompt")

TITLE_CHARS = 300
# Scheduled runs are classified once per schedule, so each run borrows its
# schedule's use case.
_SCHEDULE_USE = (
    select(
        ConversationAnalysis.schedule_id.label("schedule_id"),
        func.max(ConversationAnalysis.use_case).label("use_case"),
    )
    .where(ConversationAnalysis.status == "ok", ConversationAnalysis.schedule_id.is_not(None))
    .group_by(ConversationAnalysis.schedule_id)
    .subquery("schedule_use")
)

# How much was written in a task: every message it holds, which since
# prompts-only retention means every prompt somebody typed and nothing else
# (``docs/specs/prompts-only-retention.md``). The figure is the size of the
# person's own side of the conversation; Copilot's replies are not stored, so
# none of their words have ever been counted here and none are missing from it.
#
# WORDS, and the field name says so. ``messages.word_count`` is a whitespace
# split of the stored text, computed at ingest alongside the character-based
# ``text_length`` (``worker/transforms.py``). Returned to every organisation
# viewer whether or not they may read the wording — how much was said is not
# what was said (issue #19).
_TASK_WORDS = (
    select(func.coalesce(func.sum(Message.word_count), 0))
    .where(Message.conversation_id == Conversation.conversation_id, Message.user_id == Conversation.user_id)
    .correlate(Conversation)
    .scalar_subquery()
)


def _clean(values: list[str] | None) -> list[str]:
    return [v for v in (values or []) if v not in (None, "")]


def _round(value: Any, digits: int = 1) -> float | None:
    return round(float(value), digits) if value is not None else None


def _iso(value: Any) -> str | None:
    return value.isoformat() if value is not None else None


@dataclass
class TaskFilter:
    date_from: date | None = None
    date_to: date | None = None
    users: list[str] = field(default_factory=list)          # user_ids
    # People to leave *out*, by user_id: "everybody except me", which is what a
    # comparison group is. It is a predicate rather than a list of everybody
    # else's ids because those are the same population written two ways, and one
    # of the two writes 25,000 bound parameters into an ``IN`` clause that no
    # index can help with — 1.9s for one page on the 25,000-person run
    # (issue #93). Never combined with ``users``; each site uses one or the other.
    exclude_users: list[str] = field(default_factory=list)
    departments: list[str] = field(default_factory=list)
    managers: list[str] = field(default_factory=list)       # manager user_ids
    countries: list[str] = field(default_factory=list)
    # typed | scheduled | repeated | schedule_setup | likely_scheduled
    kinds: list[str] = field(default_factory=list)
    # Which Copilot apps, by the name shown on screen (shared.models.APP_LABEL).
    # Only honoured when ``cowork_only`` is False — see below.
    apps: list[str] = field(default_factory=list)
    # Test and demo activity matched by the exclusion phrases in Settings is
    # left out of every figure unless asked for.
    include_excluded: bool = False
    # Cowork only, which is the default because what is left on the Cowork side
    # of the line is the expensive half to get wrong: schedules, wastage, tools,
    # credits. The routes that widened set this False — Conversations,
    # Use cases, Opportunities and Patterns in phase 7b, and in phase 7c the
    # coaching surfaces: Prompt quality, People coaching, *Your coaching*, *How
    # you compare* and the person's own conversation list (``docs/parity.md`` →
    # *Widen*). It is a field rather than a per-call argument so that a filter
    # carries its own scope: every function below takes a ``TaskFilter`` and
    # none of them has to be told twice.
    cowork_only: bool = True

    def conditions(self) -> list[Any]:
        conds: list[Any] = [COWORK_ONLY] if self.cowork_only else []
        revision = observed_usage.selected_revision()
        content = None
        # A Cowork-only page ignores the app slicer rather than being emptied by
        # it: the slicer is in the shared filter bar now, so "Word" is a live
        # selection while somebody is looking at Schedules, and applying it
        # there would show an empty page that reads like no schedules exist.
        # The bar says so on those pages (``frontend/src/components/FilterBar.tsx``).
        if not self.cowork_only and _clean(self.apps):
            from shared.copilot_apps import report_app_name
            p = observed_usage.prompt_population(self, usage_rules=False, anonymous=True)
            content = select(p.c.prompt_id).where(
                p.c.history_conversation_id == Conversation.conversation_id,
                p.c.user_id == Conversation.user_id, p.c.content_available.is_(True),
            ).correlate(Conversation).exists()
            conds.append(or_(revision.is_not(None), APP_LABEL.in_([report_app_name(v) for v in _clean(self.apps)]), content))
        if not self.include_excluded:
            conds.append(func.coalesce(ConversationInsight.excluded, False).is_(False))
        if _clean(self.kinds):
            conds.append(func.coalesce(ConversationInsight.kind, "typed").in_(_clean(self.kinds)))
        if self.date_from is not None:
            condition = Conversation.conversation_date >= self.date_from
            conds.append(condition if self.cowork_only else or_(revision.is_not(None), condition))
        if self.date_to is not None:
            condition = Conversation.conversation_date <= self.date_to
            conds.append(condition if self.cowork_only else or_(revision.is_not(None), condition))
        if _clean(self.users):
            conds.append(Conversation.user_id.in_(_clean(self.users)))
        if _clean(self.exclude_users):
            # Everybody but these people — and nobody is "everybody but
            # themselves" by accident: a conversation whose messages carried no
            # owner is stored with an empty ``user_id``
            # (:func:`worker.conversations.rollup`), it belongs to nobody rather
            # than to somebody else, and the blank is excluded here exactly as
            # it was when this was a list of every other id: ``_clean`` dropped
            # the blank before it could reach the ``IN`` clause. A NULL owner
            # cannot exist (the column is NOT NULL) and would be excluded by
            # ``NOT IN`` anyway.
            conds.append(Conversation.user_id.not_in(_clean(self.exclude_users)))
            conds.append(Conversation.user_id != "")
        if _clean(self.departments):
            conds.append(EntraUser.department.in_(_clean(self.departments)))
        if _clean(self.managers):
            conds.append(EntraUser.manager_id.in_(_clean(self.managers)))
        if _clean(self.countries):
            conds.append(EntraUser.country.in_(_clean(self.countries)))
        if not self.cowork_only:
            # Content reports count each real conversation once, even if several
            # canonical prompts match. Audit-only facts cannot supply a score.
            if content is None:
                p = observed_usage.prompt_population(self, usage_rules=False)
                content = select(p.c.prompt_id).where(
                    p.c.history_conversation_id == Conversation.conversation_id,
                    p.c.user_id == Conversation.user_id,
                    p.c.content_available.is_(True),
                ).correlate(Conversation).exists()
            conds.append(or_(revision.is_(None), content))
        return conds


class PersonSlicers(Protocol):
    """The slicers that pick *people* rather than activity.

    Both of the product's filters carry them — :class:`TaskFilter` here and
    :class:`api.usage.AppFilter` for the all-app pages — and the licence counts
    on both sides have to narrow identically, so :func:`_people_conditions` is
    written once against this shape instead of twice against two classes.

    ``exclude_users`` is here for the same reason, even though only *How you
    compare* has ever set it: a filter that narrows activity to everybody but
    one person has to narrow the population the same way, or the figure claims
    to be about a group it is not about.
    """

    users: list[str]
    exclude_users: list[str]
    departments: list[str]
    managers: list[str]
    countries: list[str]


def _people_conditions(f: PersonSlicers) -> list[Any]:
    """Only the slicers that pick *people*, for counting a population.

    Counting a population — "how many licence holders are in this cut" — must
    use the person slicers and nothing else. The date, app and task-type
    slicers pick *activity*: narrowing to November cannot change how many
    licences a tenant holds, so applying them here would answer a different
    question from the one the figure claims to answer.

    Written for a query whose FROM is ``licensed_users`` with the directory
    joined onto it, which is how every licence count in the product reaches
    this. :func:`_owner_conditions` is the same four slicers against a query
    with no ``licensed_users`` in it at all — a schedule's or a finding's owner
    — so the two cannot be folded together however alike they read.
    """
    conds: list[Any] = []
    if _clean(f.users):
        conds.append(LicensedUser.user_id.in_(_clean(f.users)))
    if _clean(f.exclude_users):
        # Every licence holder but these people — and this *is* a change from
        # what the one caller used to get, deliberately and invisibly. *How you
        # compare* used to hand this function a list of everybody who had a
        # conversation, so a licence holder who has never opened Copilot was
        # missing from adoption's denominator, which is the one population that
        # should certainly contain them. It reaches no screen either way:
        # :func:`_group_figures` keeps five figures from a group's reports and
        # neither ``licensed_users`` nor ``adoption_pct`` is one of them, while
        # ``tasks_per_person`` divides by people who did something rather than
        # by licence holders. Pinned in ``tests/test_comparison.py`` so that it
        # stays a decision rather than becoming a surprise (issue #93).
        conds.append(LicensedUser.user_id.not_in(_clean(f.exclude_users)))
    if _clean(f.departments):
        conds.append(EntraUser.department.in_(_clean(f.departments)))
    if _clean(f.managers):
        conds.append(EntraUser.manager_id.in_(_clean(f.managers)))
    if _clean(f.countries):
        conds.append(EntraUser.country.in_(_clean(f.countries)))
    offices = _clean(getattr(f, "offices", []))
    if offices:
        conds.append(EntraUser.office_location.in_(offices))
    return conds


async def licensed_count(session: AsyncSession, f: PersonSlicers) -> int:
    """How many people hold a Copilot licence, in this cut of the directory.

    Adoption's denominator, on the Cowork pages and the Usage pages alike. One
    function rather than a hand-rolled query at each site: the subtle part is
    *which* slicers narrow it, and every extra copy is another place for a date
    filter to creep in and make adoption wrong in the same direction everywhere.

    The directory join is LEFT, so a licence held by somebody missing from the
    directory still counts — until a directory slicer is applied, which is
    exactly when it should stop counting.
    """
    q = (
        select(func.count())
        .select_from(LicensedUser)
        .outerjoin(EntraUser, EntraUser.user_id == LicensedUser.user_id)
    )
    conds = _people_conditions(f)
    if conds:
        q = q.where(and_(*conds))
    return int(await session.scalar(q) or 0)


def _task_query(f: TaskFilter, *columns: Any):
    """``SELECT columns FROM conversations`` with the directory joined and filters applied.

    The directory joins are LEFT so a task whose owner is missing from the
    directory still counts, unless a directory filter is applied.
    """
    q = (
        select(*columns)
        .select_from(Conversation)
        .outerjoin(EntraUser, EntraUser.user_id == Conversation.user_id)
        .outerjoin(_Mgr, _Mgr.user_id == EntraUser.manager_id)
        .outerjoin(ConversationInsight, ConversationInsight.conversation_id == Conversation.conversation_id)
        # Only a good analysis counts; a failed attempt reads as "not analysed".
        .outerjoin(
            ConversationAnalysis,
            and_(ConversationAnalysis.conversation_id == Conversation.conversation_id, ConversationAnalysis.status == "ok"),
        )
        # ``conversation_credits``, not ``conversation_costs``: the measured
        # table is the one the screens read. Its figures come from Microsoft's
        # own billing sessions rather than from sharing an uploaded monthly
        # total across a person's tasks, and credits are no longer uploaded at
        # all — the uploaded table is retired in 8d. The two are never added
        # together or shown as one figure.
        .outerjoin(ConversationCredit, ConversationCredit.conversation_id == Conversation.conversation_id)
    )
    conds = f.conditions()
    return q.where(and_(*conds)) if conds else q


# --- run history ---------------------------------------------------------
#
# ``job_runs.job_name`` is not a tidy enum, and the set differs per repo. These
# are what *this* code writes; the rest are the siblings' values, carried so a
# row written under another schema still reads. An unrecognised kind is shown
# as its raw value rather than filtered out: a run that happened and is not
# listed is worse than one labelled awkwardly.
JOB_KIND_LABELS = {
    "daily": "Scheduled collection",
    "scheduled": "Scheduled collection",
    "manual": "Manual collection",
    "backfill": "Historical backfill",
    "users": "User refresh",
    "audit": "Audit enrichment",
    "scheduled-audit": "Scheduled audit enrichment",
    "manual-audit": "Manual audit enrichment",
    "backfill-audit": "Backfill audit enrichment",
    "analysis": "Task analysis",
    "scheduled-frustration": "Scheduled frustrated-prompt analysis",
    "manual-frustration": "Manual frustrated-prompt analysis",
    "backfill-frustration": "Backfill frustrated-prompt analysis",
    "frustration_analysis": "Frustrated-prompt analysis",
    "scheduled-analysis": "Scheduled task analysis",
    "manual-analysis": "Manual task analysis",
    "backfill-analysis": "Backfill task analysis",
    "catalogue": "Use-case catalogue",
    "scheduled-catalogue": "Scheduled catalogue update",
    "manual-catalogue": "Manual catalogue update",
    "backfill-catalogue": "Backfill catalogue update",
    "opportunities": "Opportunity assessment",
    "scheduled-opportunities": "Scheduled opportunity assessment",
    "manual-opportunities": "Manual opportunity assessment",
    "backfill-opportunities": "Backfill opportunity assessment",
    "azure-cost": "Azure cost",
    "scheduled-azure-cost": "Scheduled Azure cost",
    "manual-azure-cost": "Manual Azure cost",
    "backfill-azure-cost": "Backfill Azure cost",
    # The admin-centre uploads (the same names the Cowork Reporter uses).
    # Uploading is retired (credits now come from Microsoft Graph); these
    # labels describe history only, so old Run history rows keep reading as
    # words rather than raw identifiers.
    "csv-cowork-usage": "Cowork usage report upload",
    "csv-credit-consumption": "Copilot Credits upload",
}

# ``success`` and ``completed`` mean the same thing — they differ only by which
# module wrote the row. This is the one place the mapping is decided.
#
# ``throttled`` is deliberately its own state and not a failure: an analysis run
# that stopped because Azure OpenAI is rate limited or out of quota did its job
# and left the rest in a backlog it will come back for. Folded into "failed" it
# would put a cross against working as designed, and the administrator would go
# looking for a fault that isn't there.
# ``partial`` is a third outcome and not a softer failure: the run finished and
# wrote what it could, and something it asked for was refused. Folded into
# "succeeded" it hides a missing subscription behind a tick; folded into
# "failed" it sends somebody hunting for a collection that mostly worked. The
# run's own ``errors`` list says which part was refused.
JOB_STATUS_STATE = {
    "success": "succeeded",
    "completed": "succeeded",
    "running": "running",
    "preparing": "running",
    "throttled": "throttled",
    "partial": "partial",
    "failed": "failed",
    "cancelled": "cancelled",
}


async def run_history(
    session: AsyncSession, *, limit: int = 100
) -> list[dict[str, Any]]:
    """Every collection, user refresh and backfill run, newest first."""
    rows = (
        await session.execute(
            select(JobRun).order_by(JobRun.started_at.desc()).limit(limit)
        )
    ).scalars().all()

    out: list[dict[str, Any]] = []
    for r in rows:
        stats = r.stats if isinstance(r.stats, dict) else {}
        duration = None
        if r.started_at and r.finished_at:
            duration = max(0, int((r.finished_at - r.started_at).total_seconds()))
        out.append(
            {
                "id": r.id,
                "kind": JOB_KIND_LABELS.get(r.job_name, r.job_name),
                "raw_kind": r.job_name,
                "state": JOB_STATUS_STATE.get(r.status, r.status),
                "raw_status": r.status,
                "started_at": _iso(r.started_at),
                "finished_at": _iso(r.finished_at),
                "duration_seconds": duration,
                # The error lives in stats on a failed run; surfacing it is the
                # difference between a log people can act on and one they cannot.
                "error": stats.get("error"),
                "stats": {k: v for k, v in stats.items() if k != "error"},
            }
        )
    return out


# --- filter options ------------------------------------------------------
async def filter_options(session: AsyncSession) -> dict[str, Any]:
    """Distinct slicer values for the shared filter bar.

    Every app, not just Cowork. Since phase 7b the bar sits above pages that
    list conversations from Copilot Chat, Word, Outlook and the rest, so a
    person who has only ever used those has rows on screen — and a slicer that
    cannot select a row it is shown next to is worse than one offering a choice
    that happens to come back empty (``docs/parity.md`` row 33). The populations
    that decide *disclosure* are a different question and stay Cowork:
    :func:`_team_of` and :func:`personal_comparison` count their own.

    ``tasks`` is each person's conversation count across every app, which is
    what the control shows beside their name to order the list.
    """
    if await observed_usage.active(session):
        p = observed_usage.prompt_population(TaskFilter(cowork_only=False), usage_rules=False)
        people_rows = (await session.execute(select(
            p.c.user_id, func.max(p.c.name), func.max(p.c.department),
            func.count(distinct(p.c.conversation_id)),
        ).group_by(p.c.user_id).order_by(func.count(distinct(p.c.conversation_id)).desc()))).all()
        owners = select(p.c.user_id).distinct()
        directory = select(EntraUser).where(EntraUser.user_id.in_(owners)).subquery()
        managers = (await session.execute(select(directory.c.manager_id, _Mgr.display_name).distinct()
            .outerjoin(_Mgr, _Mgr.user_id == directory.c.manager_id)
            .where(directory.c.manager_id.is_not(None)))).all()
        return {
            "users": [{"id": uid, "name": name or uid, "department": dept, "tasks": n}
                      for uid, name, dept, n in people_rows],
            "departments": sorted(d for d in (await session.execute(select(distinct(directory.c.department)))).scalars() if d),
            "countries": sorted(c for c in (await session.execute(select(distinct(directory.c.country)))).scalars() if c),
            "managers": [{"id": uid, "name": name or uid} for uid, name in managers],
            "apps": sorted(a for a in (await session.execute(select(distinct(p.c.app)))).scalars() if a),
        }
    people_rows = (
        await session.execute(
            select(
                Conversation.user_id,
                func.max(EntraUser.display_name),
                func.max(EntraUser.department),
                func.count().label("n"),
            )
            .outerjoin(EntraUser, EntraUser.user_id == Conversation.user_id)
            .group_by(Conversation.user_id)
            .order_by(func.count().desc())
        )
    ).all()
    users = [
        {"id": uid, "name": name or uid, "department": dept, "tasks": n}
        for uid, name, dept, n in people_rows
    ]
    # The three slicers below are the directory attributes of the people above,
    # and each is asked of the directory directly: for this person, does a
    # conversation of theirs exist?
    #
    # They used to be asked by sending the people back as a list —
    # ``EntraUser.user_id.in_(user_ids)``, three times over. That is one bound
    # parameter per person per statement, so the filter bar on a 25,000-person
    # tenant sent 75,000 of them to open; past 65,535 in any one statement
    # PostgreSQL refuses it outright (``tests/test_parameter_limits.py``), which
    # is a bar that stops working at a size rather than one that gets slow.
    #
    # Unnarrowed, deliberately, exactly like the list it replaces: ``users``
    # above is every owner of a conversation in any Copilot app, with no date,
    # person or exclusion filter on it, because this bar carries no filter of
    # its own. The conversation with a blank owner that ``worker.conversations``
    # writes is handled the same way by both forms — it matches no directory row
    # either as a list element or through the ``EXISTS``.
    departments = sorted(
        d
        for (d,) in (
            await session.execute(
                select(distinct(EntraUser.department)).where(
                    _HAS_ANY_CONVERSATION,
                    EntraUser.department.is_not(None),
                )
            )
        ).all()
        if d
    )
    countries = sorted(
        c
        for (c,) in (
            await session.execute(
                select(distinct(EntraUser.country)).where(
                    _HAS_ANY_CONVERSATION,
                    EntraUser.country.is_not(None),
                )
            )
        ).all()
        if c
    )
    mgr_rows = (
        await session.execute(
            select(distinct(EntraUser.manager_id), _Mgr.display_name)
            .outerjoin(_Mgr, _Mgr.user_id == EntraUser.manager_id)
            .where(
                _HAS_ANY_CONVERSATION,
                EntraUser.manager_id.is_not(None),
            )
        )
    ).all()
    managers = [{"id": mid, "name": name or mid} for mid, name in mgr_rows if mid]
    # Every app ever collected, deliberately unscoped by anything else here.
    # Built from the current selection the control would offer only the apps
    # that selection happens to contain: narrow to a department that has only
    # used Word and Word becomes the only choice left, with no way back from
    # inside the control. Same reasoning, same list, as
    # :func:`api.usage._app_names`, which the Usage page's own payload carries.
    apps = sorted(
        str(a)
        for a in (
            await session.execute(
                select(APP_LABEL.label("app_name")).select_from(Conversation).distinct()
            )
        ).scalars()
        if a
    )
    p = observed_usage.prompt_population(TaskFilter(cowork_only=False, include_excluded=True), usage_rules=False)
    if await session.scalar(select(p.c.app).where(p.c.app == "Researcher").limit(1)):
        apps = list((await session.scalars(select(p.c.app).distinct().order_by(p.c.app))).all())
    return {
        "users": users,
        "departments": departments,
        "countries": countries,
        "managers": managers,
        "apps": apps,
    }


async def directory_users(session: AsyncSession) -> list[dict[str, Any]]:
    """The imported tenant directory, with each person's Copilot activity.

    Starts from the directory rather than from the conversations, so somebody
    with a licence and no activity at all still appears — that is the row this
    list is most often opened to find.

    Counts **every** Copilot app, not Cowork alone, because this page answers
    "who in the tenant is using Copilot" and a Cowork-only figure reads as
    nobody on a tenant that mostly uses Chat. The Cowork count is kept
    alongside it rather than dropped: Cowork tasks are what everything else in
    this product analyses, so a reader comparing this page with the task pages
    needs to see both figures rather than wonder why they disagree.

    One pass over the conversations with conditional sums, rather than a Cowork
    subquery joined to an all-app one: two subqueries would scan the same rows
    twice to produce two halves of the same answer.

    Activity an administrator has excluded is left out of every figure here —
    a conversation marked as a test is not somebody's use of Copilot.
    """
    activity = (
        select(
            Conversation.user_id,
            func.count().label("conversations"),
            func.coalesce(func.sum(Conversation.prompt_count), 0).label("prompts"),
            func.max(Conversation.last_activity_at).label("last_used_at"),
            func.count(distinct(Conversation.app_name)).label("apps_used"),
            # The two ``COWORK_ONLY`` sums below are the Cowork column of this
            # page, beside the every-app one above it, exactly as the docstring
            # describes. Deliberate, and widened by neither phase 7b nor 7c:
            # the whole point of the column is that it is the narrower of the
            # two figures a reader is comparing.
            func.coalesce(
                func.sum(case((COWORK_ONLY, 1), else_=0)), 0
            ).label("tasks"),
            func.max(
                case((COWORK_ONLY, Conversation.started_at))
            ).label("last_task_at"),
        )
        .outerjoin(ConversationInsight, ConversationInsight.conversation_id == Conversation.conversation_id)
        .where(func.coalesce(ConversationInsight.excluded, False).is_(False))
        .group_by(Conversation.user_id)
        .subquery()
    )
    cowork_activity = activity
    canonical = await observed_usage.active(session)
    p = None
    if canonical:
        p = observed_usage.prompt_population(TaskFilter(cowork_only=False), usage_rules=False)
        # Cowork tasks retain their History classification and start time.
        activity = select(
            p.c.user_id, func.count(distinct(p.c.conversation_id)).label("conversations"),
            func.count().label("prompts"), func.max(p.c.report_at).label("last_used_at"),
            func.count(distinct(p.c.app)).label("apps_used"),
            func.count(distinct(case((p.c.is_cowork, p.c.history_conversation_id)))).label("tasks"),
            func.max(case((p.c.is_cowork, Conversation.started_at))).label("last_task_at"),
        ).select_from(p).outerjoin(Conversation, and_(
            Conversation.conversation_id == p.c.history_conversation_id,
            Conversation.user_id == p.c.user_id,
        )).group_by(p.c.user_id).subquery()
    rows = (
        await session.execute(
            select(
                EntraUser,
                # Named one by one rather than selecting the subquery whole:
                # it carries its own ``user_id``, which would collide with the
                # directory's and leave the row ambiguous to read.
                func.coalesce(activity.c.conversations, 0).label("conversations"),
                func.coalesce(activity.c.prompts, 0).label("prompts"),
                func.coalesce(activity.c.apps_used, 0).label("apps_used"),
                activity.c.last_used_at,
                func.coalesce(activity.c.tasks, 0).label("tasks"),
                activity.c.last_task_at,
                _Mgr.display_name.label("manager_name"),
            )
            .outerjoin(activity, activity.c.user_id == EntraUser.user_id)
            .outerjoin(_Mgr, _Mgr.user_id == EntraUser.manager_id)
            .order_by(EntraUser.display_name)
        )
    ).all()
    result = [
        {
            "user_id": r.EntraUser.user_id,
            "user_principal_name": r.EntraUser.upn,
            "display_name": r.EntraUser.display_name,
            "job_title": r.EntraUser.job_title,
            "department": r.EntraUser.department,
            "company_name": r.EntraUser.company_name,
            "office_location": r.EntraUser.office_location,
            "country": r.EntraUser.country,
            "manager_name": r.manager_name,
            "user_type": r.EntraUser.user_type,
            "has_copilot_license": bool(r.EntraUser.has_copilot_license),
            "conversations": int(r.conversations or 0),
            "prompts": int(r.prompts or 0),
            # How many different Copilot apps they have used. Blank app names
            # are not counted as an app, so this is "apps we can name".
            "apps_used": int(r.apps_used or 0),
            "last_used_at": r.last_used_at,
            "tasks": int(r.tasks or 0),
            "last_task_at": r.last_task_at,
        }
        for r in rows
    ]

    if canonical:
        # These columns describe History Cowork tasks, including response-only
        # conversations. Canonical prompts do not redefine that denominator.
        cowork = {r.user_id: r for r in (await session.execute(select(
            cowork_activity.c.user_id, cowork_activity.c.tasks, cowork_activity.c.last_task_at,
        ).where(cowork_activity.c.tasks > 0))).all()}
        content = dict((await session.execute(select(p.c.user_id, func.count())
            .where(p.c.content_available.is_(True)).group_by(p.c.user_id))).all())
        events = set((await session.execute(observed_usage.event_activity_users(
            TaskFilter(cowork_only=False)))).scalars())
        for row in result:
            task_activity = cowork.get(row["user_id"])
            row["tasks"] = int(task_activity.tasks) if task_activity else 0
            row["last_task_at"] = task_activity.last_task_at if task_activity else None
            row["content_available_prompts"] = int(content.get(row["user_id"], 0))
            row["activity_recorded"] = row["user_id"] in events
            row["activity_status"] = (
                "Observed prompts" if row["prompts"] else
                "Activity recorded; prompt count unavailable" if row["activity_recorded"] else
                "No observed prompts"
            )
    return result


# --- headline summary ----------------------------------------------------
#: A run Cowork raised from a schedule, rather than a brief somebody typed.
#:
#: ``kind`` is NULL on a conversation with no insight row, and NULL is in no
#: tuple: ``IN`` answers NULL, a ``CASE WHEN`` treats that as not matching, and
#: Python's ``k in (...)`` answered False for the same row. The two agree.
_IS_SCHEDULED_RUN = ConversationInsight.kind.in_(opp_mod.SCHEDULED_KINDS)


def _observed_conversations(f: TaskFilter):
    """One conversation from the broader historical report population."""
    p = observed_usage.prompt_population(f, usage_rules=False)
    return select(
        p.c.conversation_id, p.c.user_id,
        func.count().label("prompts"), func.min(p.c.report_at).label("started_at"),
        func.max(p.c.report_at).label("last_used_at"),
        func.max(p.c.name).label("name"), func.max(p.c.department).label("department"),
    ).group_by(p.c.conversation_id, p.c.user_id).subquery()


async def _observed_summary(session: AsyncSession, f: TaskFilter) -> dict[str, Any]:
    p = observed_usage.prompt_population(f, usage_rules=False)
    c = _observed_conversations(f)
    row = (await session.execute(select(
        func.count().label("tasks"), func.coalesce(func.sum(c.c.prompts), 0).label("prompts"),
        func.count(distinct(c.c.user_id)).label("people"),
        func.sum(case((c.c.prompts > 1, 1), else_=0)).label("follow_up"),
    ))).one()
    licensed = await licensed_count(session, f)
    licensed_active = int(await session.scalar(select(func.count(distinct(p.c.user_id)))
        .where(p.c.user_id.in_(select(LicensedUser.user_id)))) or 0)
    content, days = (await session.execute(select(
        func.coalesce(func.sum(case((p.c.content_available, 1), else_=0)), 0),
        func.count(distinct(p.c.day)),
    ))).one()
    tasks, people, prompts = int(row.tasks), int(row.people), int(row.prompts)
    return {
        "tasks": tasks, "prompts": prompts, "people": people, "active_days": int(days),
        "licensed_users": licensed, "adoption_pct": _pct(licensed_active, licensed),
        "tasks_per_person": _round(tasks / people) if people else None,
        "prompts_per_task": _round(prompts / tasks) if tasks else None,
        "follow_up_pct": _pct(int(row.follow_up or 0), tasks),
        "median_elapsed_minutes": None, "median_active_minutes": None,
        "scheduled_tasks": None, "typed_tasks": None, "scheduled_pct": None,
        "empty_scheduled_runs": None, "content_available_prompts": int(content),
        "population": "Observed prompts", "quality_population": "Collected content only",
    }


async def summary(session: AsyncSession, *, f: TaskFilter) -> dict[str, Any]:
    if not f.cowork_only and await observed_usage.active(session):
        return await _observed_summary(session, f)
    row = (
        await session.execute(
            _task_query(
                f,
                func.count().label("tasks"),
                func.coalesce(func.sum(Conversation.prompt_count), 0).label("prompts"),
                func.count(distinct(Conversation.user_id)).label("people"),
                func.count(distinct(Conversation.conversation_date)).label("active_days"),
                func.sum(
                    # A follow-up is a second prompt in the same task: the
                    # person came back to steer it rather than firing and
                    # forgetting.
                    case((Conversation.prompt_count > 1, 1), else_=0)
                ).label("with_follow_up"),
                # Counted here, by the database, rather than by walking every
                # row of the selection in Python. These two used to come off the
                # fetch below: on a 25,000-person tenant that is hundreds of
                # thousands of rows crossing the wire so that two of their
                # columns could be added up (issue #93). A count never needed
                # the rows.
                func.sum(case((_IS_SCHEDULED_RUN, 1), else_=0)).label("scheduled"),
            )
        )
    ).one()
    scheduled = int(row.scheduled or 0)
    # Adoption's denominator is the licence holders in *this* cut, never the
    # whole tenant's: narrowed to Finance, the pair has to read "8 of the 31
    # people in Finance who hold a licence". It used to count every licence in
    # the tenant while the numerator below obeyed the slicers, so a narrowed
    # page reported a few per cent where the truth was a quarter — and nothing
    # on screen said the two halves were different populations (issue #51).
    licensed = await licensed_count(session, f)
    # Adoption counts only people who hold a licence today, so someone whose
    # licence has since been removed cannot push it past 100%.
    licensed_active = await session.scalar(
        _task_query(f, func.count(distinct(Conversation.user_id))).where(
            Conversation.user_id.in_(select(LicensedUser.user_id))
        )
    ) or 0
    tasks = int(row.tasks or 0)
    people = int(row.people or 0)
    return {
        "tasks": tasks,
        "prompts": int(row.prompts or 0),
        "people": people,
        "active_days": int(row.active_days or 0),
        "licensed_users": int(licensed),
        # Share of licensed people who ran at least one Cowork task in range.
        "adoption_pct": _round(100 * licensed_active / licensed) if licensed else None,
        "tasks_per_person": _round(tasks / people) if people else None,
        "prompts_per_task": _round(int(row.prompts or 0) / tasks) if tasks else None,
        "follow_up_pct": _round(100 * int(row.with_follow_up or 0) / tasks) if tasks else None,
        # Three figures that are unavailable rather than zero, and the same three
        # the observed-prompt summary above has always withheld. How long a task
        # took was the gap between the first prompt and the last reply, the
        # working time was that gap minus the waits between replies, and a run
        # "found nothing" only because of what the reply said. No reply is stored
        # (``docs/specs/prompts-only-retention.md``), so there is nothing to
        # measure — and a 0 here would have read as "every task was instant" and
        # "every scheduled run found something".
        "median_elapsed_minutes": None,
        "median_active_minutes": None,
        "scheduled_tasks": scheduled,
        "typed_tasks": tasks - scheduled,
        "scheduled_pct": _round(100 * scheduled / tasks) if tasks else None,
        "empty_scheduled_runs": None,
    }


async def daily(session: AsyncSession, *, f: TaskFilter) -> list[dict[str, Any]]:
    """Tasks, prompts and people per day, oldest first."""
    if not f.cowork_only and await observed_usage.active(session):
        p = observed_usage.prompt_population(f, usage_rules=False)
        rows = (await session.execute(select(p.c.day,
            func.count(distinct(p.c.conversation_id)), func.count(), func.count(distinct(p.c.user_id)))
            .where(p.c.day.is_not(None)).group_by(p.c.day).order_by(p.c.day))).all()
        return [{"date": d, "tasks": t, "prompts": n, "people": people} for d, t, n, people in rows]
    rows = (
        await session.execute(
            _task_query(
                f,
                Conversation.conversation_date,
                func.count().label("tasks"),
                func.coalesce(func.sum(Conversation.prompt_count), 0).label("prompts"),
                func.count(distinct(Conversation.user_id)).label("people"),
            )
            .where(Conversation.conversation_date.is_not(None))
            .group_by(Conversation.conversation_date)
            .order_by(Conversation.conversation_date)
        )
    ).all()
    return [
        {
            "date": d.isoformat(),
            "tasks": int(t),
            "prompts": int(p or 0),
            "people": int(n),
        }
        for d, t, p, n in rows
    ]


async def by_person(
    session: AsyncSession, *, f: TaskFilter, limit: int = 500
) -> list[dict[str, Any]]:
    """Per-person rollup, busiest first."""
    if not f.cowork_only and await observed_usage.active(session):
        p = observed_usage.prompt_population(f, usage_rules=False)
        rows = (await session.execute(select(p.c.user_id, func.max(p.c.name).label("name"),
            func.max(p.c.department).label("department"),
            func.count(distinct(p.c.conversation_id)).label("tasks"), func.count().label("prompts"),
            func.count(distinct(p.c.day)).label("active_days"), func.max(p.c.report_at).label("last_task_at"))
            .group_by(p.c.user_id).order_by(func.count(distinct(p.c.conversation_id)).desc(), p.c.user_id)
            .limit(limit))).all()
        return [{**dict(r._mapping), "name": r.name or r.user_id, "last_task_at": _iso(r.last_task_at)} for r in rows]
    rows = (
        await session.execute(
            _task_query(
                f,
                Conversation.user_id,
                func.max(EntraUser.display_name).label("name"),
                func.max(EntraUser.department).label("department"),
                func.count().label("tasks"),
                func.coalesce(func.sum(Conversation.prompt_count), 0).label("prompts"),
                func.count(distinct(Conversation.conversation_date)).label("active_days"),
                func.max(Conversation.started_at).label("last_task_at"),
            )
            .group_by(Conversation.user_id)
            .order_by(func.count().desc())
            .limit(limit)
        )
    ).all()
    return [
        {
            "user_id": r.user_id,
            "name": r.name or r.user_id,
            "department": r.department,
            "tasks": int(r.tasks),
            "prompts": int(r.prompts or 0),
            "active_days": int(r.active_days),
            "last_task_at": _iso(r.last_task_at),
        }
        for r in rows
    ]


# --- tasks ---------------------------------------------------------------
def _task_row(r: Any) -> dict[str, Any]:
    model = getattr(r, "primary_model", None)
    return {
        "kind": getattr(r, "kind", None) or "typed",
        "schedule_id": getattr(r, "schedule_id", None),
        # Four answers about what happened after the prompt, all of them
        # unavailable and none of them false. Working time and waiting time were
        # measured between replies; "found nothing" and "waited for approval"
        # were read out of the reply's wording. Replies are not stored
        # (``docs/specs/prompts-only-retention.md``). The two flags used to be
        # coerced with ``bool()``, which turned a missing answer into a
        # confident "no" — "this run found something" and "nobody was kept
        # waiting" are claims this product can no longer make.
        "active_seconds": None,
        "waiting_seconds": None,
        "empty_result": None,
        "waited_for_approval": None,
        # None until the audit log has been matched to this task.
        "tools": getattr(r, "distinct_tools", None),
        "model": model_label(model) if model else None,
        "enriched": getattr(r, "audit_records", None) is not None,
        "conversation_id": r.conversation_id,
        "user_id": r.user_id,
        "user_name": r.user_name,
        "department": r.department,
        # Which Copilot app it happened in, and whether it is a Cowork task.
        # The flag is sent as well as the name because the two answer different
        # questions on screen: the name goes in the column, the flag decides
        # whether the Cowork-only parts of the detail panel are worth showing.
        "app_name": getattr(r, "app_name", None) or UNKNOWN_APP,
        "is_cowork": bool(getattr(r, "is_cowork", False)),
        # And where the person was when they asked. The app says which Copilot
        # answered; the surface says whether they were in Word, in Copilot Chat
        # at work or on the web — a mixed list is unreadable without both,
        # because "Copilot Chat" covers two surfaces and "appchat" covers
        # several apps (``docs/specs/phase-7-every-app.md``).
        "surface": surface_name(getattr(r, "conversation_type", None)),
        "title": r.title,
        "started_at": _iso(r.started_at),
        "last_activity_at": _iso(r.last_activity_at),
        "prompt_count": int(r.prompt_count or 0),
        # Words across every stored message, which are all prompts: the size of
        # what a viewer without the prompt-reader role is not being shown.
        #
        # ``response_count``, ``elapsed_seconds`` and ``outcome`` were keys here
        # and are gone from the payload rather than sent as null: a reply count
        # and a time to reply describe something that is not kept at all, and
        # how a task turned out was the judge's reading of the reply
        # (``docs/specs/prompts-only-retention.md``).
        "word_count": int(getattr(r, "word_count", 0) or 0),
        "score": getattr(r, "score", None),
        "use_case": getattr(r, "use_case", None),
        # What Microsoft's billing sessions say this task cost. Matched to one
        # session by time where that could be established, shared out across
        # the person's tasks by working time where it could not; ``basis`` on
        # the detail payload is what says which of the two a figure is.
        "credits": _round(getattr(r, "credits", None), 2),
    }


async def _history_tasks_table(
    session: AsyncSession,
    *,
    f: TaskFilter,
    limit: int = 1000,
    offset: int = 0,
    search: str | None = None,
    conversation_ids: list[str] | None = None,
) -> list[dict[str, Any]]:
    """Conversations newest first, titled by their first prompt.

    Cowork tasks only unless ``f`` says every app (``f.cowork_only``), which is
    what the Conversations page asks for since phase 7b.
    """
    q = _task_query(
        f,
        Conversation.conversation_id,
        Conversation.user_id,
        EntraUser.display_name.label("user_name"),
        EntraUser.department.label("department"),
        APP_LABEL.label("app_name"),
        Conversation.is_cowork,
        Conversation.conversation_type,
        func.substr(_First.text, 1, TITLE_CHARS).label("title"),
        Conversation.started_at,
        Conversation.last_activity_at,
        Conversation.prompt_count,
        _TASK_WORDS.label("word_count"),
        ConversationAudit.distinct_tools,
        ConversationAudit.primary_model,
        ConversationAudit.records.label("audit_records"),
        ConversationInsight.kind,
        ConversationInsight.schedule_id,
        ConversationAnalysis.delegation_score.label("score"),
        func.coalesce(ConversationAnalysis.use_case, _SCHEDULE_USE.c.use_case).label("use_case"),
        ConversationCredit.credits,
    ).outerjoin(
        _First,
        and_(_First.conversation_id == Conversation.conversation_id, _First.message_id == Conversation.first_prompt_id),
    ).outerjoin(ConversationAudit, ConversationAudit.conversation_id == Conversation.conversation_id).outerjoin(
        _SCHEDULE_USE, _SCHEDULE_USE.c.schedule_id == ConversationInsight.schedule_id
    )
    if search and search.strip():
        like = f"%{search.strip()}%"
        q = q.where(or_(_First.text.ilike(like), EntraUser.display_name.ilike(like)))
    if conversation_ids is not None:
        q = q.where(Conversation.conversation_id.in_(conversation_ids))
    rows = (
        await session.execute(
            q.order_by(Conversation.started_at.desc()).limit(limit).offset(offset)
        )
    ).all()
    return [_task_row(r) for r in rows]


def _observed_task_query(f: TaskFilter):
    p = observed_usage.prompt_population(f, usage_rules=False)
    c = select(
        p.c.conversation_id, p.c.user_id,
        func.max(p.c.tenant_id).label("tenant_id"),
        func.max(p.c.history_conversation_id).label("history_id"),
        func.max(p.c.name).label("user_name"), func.max(p.c.department).label("department"),
        case((func.count(distinct(p.c.app)) > 1, "Multiple apps"), else_=func.max(p.c.app)).label("app_name"),
        func.min(p.c.report_at).label("started_at"), func.max(p.c.report_at).label("last_activity_at"),
        func.count().label("prompt_count"),
        func.sum(case((p.c.content_available, 1), else_=0)).label("content_available_prompts"),
    ).group_by(p.c.conversation_id, p.c.user_id).subquery()
    return (select(
        c, Conversation.is_cowork, Conversation.conversation_type,
        _TASK_WORDS.label("word_count"),
        func.substr(_First.text, 1, TITLE_CHARS).label("title"),
        ConversationInsight.kind, ConversationInsight.schedule_id,
        ConversationAudit.distinct_tools,
        ConversationAudit.primary_model, ConversationAudit.records.label("audit_records"),
        ConversationAnalysis.delegation_score.label("score"),
        ConversationAnalysis.use_case, ConversationCredit.credits,
    ).select_from(c).outerjoin(Conversation, and_(
        Conversation.conversation_id == c.c.history_id, Conversation.user_id == c.c.user_id,
    )).outerjoin(_First, and_(
        _First.conversation_id == c.c.history_id, _First.user_id == c.c.user_id,
        _First.tenant_id == c.c.tenant_id, _First.message_id == Conversation.first_prompt_id,
    ))
        .outerjoin(ConversationInsight, ConversationInsight.conversation_id == c.c.history_id)
        .outerjoin(ConversationAudit, ConversationAudit.conversation_id == c.c.history_id)
        .outerjoin(ConversationAnalysis, and_(
            ConversationAnalysis.conversation_id == c.c.history_id,
            ConversationAnalysis.status == "ok", c.c.content_available_prompts > 0,
        ))
        .outerjoin(ConversationCredit, ConversationCredit.conversation_id == c.c.history_id)
    )


def _observed_task_row(r: Any) -> dict[str, Any]:
    row = _task_row(r)
    row["content_available_prompts"] = int(r.content_available_prompts or 0)
    row["content_status"] = "Prompt text available" if r.content_available_prompts else "Prompt text not available"
    if not r.content_available_prompts:
        row.update(score=None, use_case=None)
    if not r.history_id:
        # Unknown is not typed, zero words, or a failed score.
        row.update(kind=None, word_count=None, surface=None, score=None, use_case=None)
    return row


async def tasks_table(
    session: AsyncSession, *, f: TaskFilter, limit: int = 1000, offset: int = 0,
    search: str | None = None, conversation_ids: list[str] | None = None,
) -> list[dict[str, Any]]:
    if f.cowork_only or not await observed_usage.active(session):
        return await _history_tasks_table(session, f=f, limit=limit, offset=offset,
                                         search=search, conversation_ids=conversation_ids)
    q = _observed_task_query(f)
    columns = q.selected_columns
    if search and search.strip():
        like = f"%{search.strip()}%"
        q = q.where(or_(_First.text.ilike(like), columns.user_name.ilike(like)))
    if conversation_ids is not None:
        q = q.where(or_(columns.conversation_id.in_(conversation_ids), columns.history_id.in_(conversation_ids)))
    rows = (await session.execute(q.order_by(columns.started_at.desc(), columns.conversation_id)
                                  .limit(limit).offset(offset))).all()
    return [_observed_task_row(r) for r in rows]


async def task_detail(session: AsyncSession, conversation_id: str) -> dict[str, Any] | None:
    if not await observed_usage.active(session):
        return await _history_task_detail(session, conversation_id)
    q = _observed_task_query(TaskFilter(cowork_only=False, include_excluded=True))
    columns = q.selected_columns
    # Old content links remain valid; the canonical key is used for new links.
    row = (await session.execute(q.where(or_(columns.conversation_id == conversation_id,
                                            columns.history_id == conversation_id)))).first()
    if row is None:
        history = await _response_only_cowork(session, conversation_id)
        return await _history_task_detail(session, conversation_id, tenant_id=history.tenant_id) if history else None
    result = (await _history_task_detail(session, row.history_id, tenant_id=row.tenant_id)) if row.history_id else None
    if result is None:
        result = {"task": _observed_task_row(row), "audit": None, "analysis": None, "messages": []}
    else:
        result["task"].update(_observed_task_row(row))
    if not row.content_available_prompts:
        result["analysis"] = None
    p = observed_usage.prompt_population(TaskFilter(cowork_only=False, include_excluded=True), usage_rules=False)
    facts = (await session.execute(select(p).where(p.c.conversation_id == row.conversation_id)
                                  .order_by(p.c.report_at, p.c.message_id))).mappings().all()
    by_id = {r["message_id"]: r for r in facts}
    collected = set()
    for message in result["messages"]:
        if message["kind"] == "prompt" and message["message_id"] in by_id:
            fact = by_id[message["message_id"]]
            message.update(_observed_prompt_metadata(fact))
            collected.add(message["message_id"])
    for fact in facts:
        if fact["message_id"] not in collected:
            result["messages"].append({
                "message_id": fact["message_id"], "kind": "prompt",
                "created_at": _iso(fact["report_at"]), "text": None,
                "text_length": None, "attachment_count": None, "judgement": None,
                **_observed_prompt_metadata(fact),
            })
    result["messages"].sort(key=lambda m: (m["created_at"] or "", m["message_id"]))
    return result


def _observed_prompt_metadata(fact) -> dict[str, Any]:
    return {
        "app_name": fact["app"], "app_status": fact["app_status"],
        "source_status": "Both sources" if fact["history"] and fact["audit"] else
                         "History only" if fact["history"] else "Audit only",
        "content_available": bool(fact["content_available"]),
        "content_status": "Prompt text available" if fact["content_available"] else "Prompt text not available",
        "time_basis": fact["time_basis"],
    }


async def _response_only_cowork(session: AsyncSession, conversation_id: str):
    """History-only Cowork tasks need no prompt, but must prove tenant ownership.

    Deliberately kept after prompts-only retention, and deliberately not listed
    among the cleanup's targets. It reads the owner and the tenant of a
    conversation that holds a reply and no prompt — two identifiers, no wording
    — and the cleanup that deletes those replies simply leaves it matching
    nothing. Removing it instead would have turned an openable conversation into
    a 404 for anybody looking before the cleanup runs, which is a change to what
    the product shows rather than to what it stores
    (``docs/specs/prompts-only-retention.md``).
    """
    tenant = select(AppConfig.tenant_id).where(AppConfig.id == 1).scalar_subquery()
    response = select(Message.message_id).where(
        Message.conversation_id == Conversation.conversation_id,
        Message.user_id == Conversation.user_id,
        Message.tenant_id == tenant,
        Message.kind == "response",
    ).correlate(Conversation).exists()
    unsafe = select(Message.message_id).where(
        Message.conversation_id == Conversation.conversation_id,
        or_(Message.user_id != Conversation.user_id, Message.tenant_id.is_(None),
            Message.tenant_id != tenant, Message.kind == "prompt"),
    ).correlate(Conversation).exists()
    return (await session.execute(select(
        Conversation.user_id, tenant.label("tenant_id"),
    ).where(Conversation.conversation_id == conversation_id, COWORK_ONLY,
        Conversation.prompt_count == 0, tenant.is_not(None), response, ~unsafe))).first()


async def task_owner(session: AsyncSession, conversation_id: str) -> str | None:
    if await observed_usage.active(session):
        p = observed_usage.prompt_population(TaskFilter(cowork_only=False, include_excluded=True), usage_rules=False)
        # Resolve only actual History joins, never an audit thread to a legacy id.
        owners = (await session.execute(select(distinct(p.c.user_id)).where(or_(
            p.c.conversation_id == conversation_id, p.c.history_conversation_id == conversation_id,
        )))).scalars().all()
        if owners:
            return owners[0] if len(owners) == 1 else None
        history = await _response_only_cowork(session, conversation_id)
        return history.user_id if history else None
    return await session.scalar(select(Conversation.user_id).where(Conversation.conversation_id == conversation_id))


async def _history_task_detail(
    session: AsyncSession, conversation_id: str, *, tenant_id: str | None = None,
) -> dict[str, Any] | None:
    """One conversation with its full message timeline, oldest first.

    Every app since phase 7b: the Conversations page lists a prompt typed into
    Copilot Chat, Word or Outlook, and a row you can see has to be a row you can
    open (``docs/parity.md`` → *Widen*). Permission is enforced by the route, not
    here — :func:`task_owner` is what decides whether somebody may read it.

    The Cowork-only parts of the answer are the parts a chat prompt has no answer
    for: the schedule label, the tools and the credits are all null for one,
    which is what the detail panel keys off.

    The timeline is every prompt and nothing else, asked for explicitly rather
    than assumed. No reply is stored (``docs/specs/prompts-only-retention.md``)
    and the schema forbids one, but a reply row written before the cleanup ran
    is still in the table — so this filters on the kind rather than trusting
    that the only rows left are prompts. That is what makes the spec's
    "no response is returned by any route, before the cleanup as well as after
    it" true of the one route that returned the wording itself.
    """
    rows = (
        await session.execute(
            select(
                Conversation.conversation_id,
                Conversation.user_id,
                EntraUser.display_name.label("user_name"),
                EntraUser.department.label("department"),
                APP_LABEL.label("app_name"),
                Conversation.is_cowork,
                Conversation.conversation_type,
                func.substr(_First.text, 1, TITLE_CHARS).label("title"),
                Conversation.started_at,
                Conversation.last_activity_at,
                Conversation.prompt_count,
                _TASK_WORDS.label("word_count"),
                ConversationInsight.kind,
                ConversationInsight.schedule_id,
                ConversationInsight.off_hours,
                ConversationInsight.excluded,
                ConversationInsight.local_started_at,
                ConversationCredit.credits,
                # Alongside the figure, how it was arrived at and the words that
                # say so. One query rather than a second read of the same row:
                # the panel shows the figure and its basis together, so they
                # have to come from one look at the table (8c.1, 8c.2).
                ConversationCredit.basis.label("credits_basis"),
                ConversationCredit.note.label("credits_note"),
            )
            .select_from(Conversation)
            .outerjoin(ConversationInsight, ConversationInsight.conversation_id == Conversation.conversation_id)
            .outerjoin(ConversationCredit, ConversationCredit.conversation_id == Conversation.conversation_id)
            .outerjoin(EntraUser, EntraUser.user_id == Conversation.user_id)
            .outerjoin(
                _First,
                and_(
                    _First.conversation_id == Conversation.conversation_id,
                    _First.message_id == Conversation.first_prompt_id,
                ),
            )
            .where(Conversation.conversation_id == conversation_id)
        )
    ).all()
    if not rows:
        return None
    r = rows[0]
    message_query = select(Message).where(
        Message.conversation_id == conversation_id, Message.user_id == r.user_id,
        Message.kind == "prompt",
    )
    if tenant_id is not None:
        message_query = message_query.where(Message.tenant_id == tenant_id)
    messages = (await session.execute(
        message_query.order_by(Message.created_at, Message.message_id)
    )).scalars().all()
    task = _task_row(r)
    # No per-task figure is measured by Microsoft. Historical notes are not
    # trusted prose; a fixed explanation preserves the stored amount's basis.
    task["credits_basis"] = r.credits_basis
    task["credits_note"] = (r.credits_note if r.credits_basis == "apportioned_equally" else
        "Historical estimate; the stored amount is unchanged." if r.credits_basis in
        {"matched_by_time", "apportioned_by_working_time"} else None)
    task["off_hours"] = bool(r.off_hours)
    task["excluded"] = bool(r.excluded)
    task["local_started_at"] = r.local_started_at
    task["schedule_label"] = None
    if r.schedule_id:
        sched = await session.get(Schedule, r.schedule_id)
        if sched:
            task["schedule_label"] = sched.cadence_label
    audit = await _task_audit(session, conversation_id)
    task["enriched"] = audit is not None
    if audit:
        task["tools"] = len(audit["tools"])
        task["model"] = audit["models"][0]["label"] if audit["models"] else None
    analysis = await _task_analysis(session, conversation_id, r.schedule_id)
    if analysis and analysis.get("status") == "ok":
        task["score"] = analysis["score"]
        task["use_case"] = analysis["use_case"]
    from api.frustration import conversation_labels
    friction = await conversation_labels(session, conversation_id)
    judgements = {
        j.message_id: j
        for j in (
            await session.execute(
                select(MessageAnalysis).where(MessageAnalysis.conversation_id == conversation_id)
            )
        ).scalars()
    }
    return {
        "task": task,
        "audit": audit,
        "analysis": analysis,
        "messages": [
            {
                "message_id": m.message_id,
                "kind": m.kind,
                "created_at": _iso(m.created_at),
                "text": m.text,
                "text_length": m.text_length,
                "attachment_count": m.attachment_count,
                "judgement": _prompt_judgement(judgements.get(m.message_id)),
                "friction": friction.get(m.message_id) if m.kind == "prompt" else None,
            }
            for m in messages
        ],
    }


def _prompt_judgement(j: MessageAnalysis | None) -> dict[str, Any] | None:
    """What the model concluded about one prompt, or ``None`` if it wasn't judged.

    ``None`` is not "nothing found": only prompts a person typed are judged, and
    a long conversation's later prompts can fall outside the character budget
    the judge is given. The three ``contains_`` answers are the stored 1-10
    confidences crossing :data:`shared.governance.FLAG_THRESHOLD` — the flag is
    worked out here rather than asked of the model, and the confidence is sent
    alongside so the page can say how sure it was.
    """
    if j is None:
        return None
    return {
        "sentiment": j.sentiment,
        "category": j.category,
        "contains_name": gov.flagged(j.name_confidence),
        "contains_sensitive_info": gov.flagged(j.sensitive_confidence),
        "contains_profanity": gov.flagged(j.profanity_confidence),
        "confidence": {
            "name": j.name_confidence,
            "sensitive_info": j.sensitive_confidence,
            "profanity": j.profanity_confidence,
        },
    }


async def _task_audit(session: AsyncSession, conversation_id: str) -> dict[str, Any] | None:
    """What the audit log says one task used, or ``None`` if not matched yet."""
    summary = await session.get(ConversationAudit, conversation_id)
    if summary is None:
        return None
    tools = (
        await session.execute(
            select(ConversationTool)
            .where(ConversationTool.conversation_id == conversation_id, ConversationTool.hidden.is_(False))
            .order_by(ConversationTool.tool_group, ConversationTool.label)
        )
    ).scalars().all()
    files = (
        await session.execute(
            select(ConversationFile).where(ConversationFile.conversation_id == conversation_id).order_by(ConversationFile.name)
        )
    ).scalars().all()
    approvals = (
        await session.execute(
            select(ConversationApproval).where(ConversationApproval.conversation_id == conversation_id).order_by(ConversationApproval.action)
        )
    ).scalars().all()
    return {
        "records": summary.records,
        "models": [{"key": m, "label": model_label(m)} for m in (summary.models or [])],
        "tool_calls": summary.tool_calls,
        "used_skills": summary.used_skills,
        "used_subagents": summary.used_subagents,
        "set_up_schedule": summary.set_up_schedule,
        "tools": [
            {
                "key": t.tool_key,
                "group": t.tool_group,
                "label": t.label,
                "raw_name": t.raw_name,
                "plugin_id": t.plugin_id,
                "uses": t.uses,
            }
            for t in tools
        ],
        "files": [
            {"name": f.name, "direction": f.direction, "file_type": f.file_type}
            for f in files
        ],
        "approvals": [
            {
                "action": a.action,
                "label": approval_label(a.action),
                "requested": a.requested,
                "granted_once": a.granted_once,
                "granted_always": a.granted_always,
                "reused_grant": a.reused_grant,
                "preempted": a.preempted,
                "denied": a.denied,
            }
            for a in approvals
        ],
    }


# --- tools & models --------------------------------------------------------
async def tools_report(session: AsyncSession, *, f: TaskFilter) -> dict[str, Any]:
    """Tools, models, approvals and files across the selected tasks.

    Everything is counted over tasks the audit log has been matched to;
    ``coverage`` says how many that is, so a figure is never read as complete
    when Purview has not caught up yet.
    """
    scope = _task_query(f, Conversation.conversation_id, Conversation.user_id).subquery()
    total = await session.scalar(select(func.count()).select_from(scope)) or 0
    enriched = await session.scalar(
        select(func.count()).select_from(scope).join(ConversationAudit, ConversationAudit.conversation_id == scope.c.conversation_id)
    ) or 0
    head = (
        await session.execute(
            select(
                func.coalesce(func.sum(ConversationAudit.tool_calls), 0),
                func.coalesce(func.sum(ConversationAudit.files_created), 0),
                func.coalesce(func.sum(ConversationAudit.approvals_requested), 0),
                func.coalesce(func.sum(ConversationAudit.approvals_reused), 0),
                func.sum(case((ConversationAudit.used_skills, 1), else_=0)),
                func.sum(case((ConversationAudit.used_subagents, 1), else_=0)),
            ).select_from(scope).join(ConversationAudit, ConversationAudit.conversation_id == scope.c.conversation_id)
        )
    ).one()

    visible = and_(ConversationTool.conversation_id == scope.c.conversation_id, ConversationTool.hidden.is_(False))
    groups = (
        await session.execute(
            select(
                ConversationTool.tool_group,
                func.count(distinct(ConversationTool.conversation_id)),
                func.count(distinct(scope.c.user_id)),
                func.sum(ConversationTool.uses),
            )
            .select_from(scope).join(ConversationTool, visible)
            .group_by(ConversationTool.tool_group)
            .order_by(func.count(distinct(ConversationTool.conversation_id)).desc())
        )
    ).all()
    tools = (
        await session.execute(
            select(
                ConversationTool.tool_key,
                func.max(ConversationTool.tool_group),
                func.max(ConversationTool.label),
                func.max(ConversationTool.plugin_id),
                func.count(distinct(ConversationTool.conversation_id)),
                func.count(distinct(scope.c.user_id)),
                func.sum(ConversationTool.uses),
            )
            .select_from(scope).join(ConversationTool, visible)
            .group_by(ConversationTool.tool_key)
            .order_by(func.count(distinct(ConversationTool.conversation_id)).desc())
        )
    ).all()
    models = (
        await session.execute(
            select(
                ConversationAudit.primary_model,
                func.count(),
                func.count(distinct(scope.c.user_id)),
            )
            .select_from(scope).join(ConversationAudit, ConversationAudit.conversation_id == scope.c.conversation_id)
            .group_by(ConversationAudit.primary_model)
            .order_by(func.count().desc())
        )
    ).all()
    approvals = (
        await session.execute(
            select(
                ConversationApproval.action,
                func.count(distinct(ConversationApproval.conversation_id)),
                func.sum(ConversationApproval.requested),
                func.sum(ConversationApproval.granted_once),
                func.sum(ConversationApproval.granted_always),
                func.sum(ConversationApproval.reused_grant),
                func.sum(ConversationApproval.preempted),
                func.sum(ConversationApproval.denied),
            )
            .select_from(scope).join(ConversationApproval, ConversationApproval.conversation_id == scope.c.conversation_id)
            .group_by(ConversationApproval.action)
            .order_by(func.count(distinct(ConversationApproval.conversation_id)).desc())
        )
    ).all()
    files = (
        await session.execute(
            select(
                ConversationFile.file_type,
                func.sum(case((ConversationFile.direction == "created", 1), else_=0)),
                func.sum(case((ConversationFile.direction != "created", 1), else_=0)),
            )
            .select_from(scope).join(ConversationFile, ConversationFile.conversation_id == scope.c.conversation_id)
            .group_by(ConversationFile.file_type)
            .order_by(func.count().desc())
        )
    ).all()
    return {
        "coverage": {
            "tasks": int(total),
            "enriched": int(enriched),
            "pct": _round(100 * enriched / total) if total else None,
        },
        "tool_calls": int(head[0] or 0),
        "files_created": int(head[1] or 0),
        "approvals_requested": int(head[2] or 0),
        "approvals_reused": int(head[3] or 0),
        "tasks_with_skills": int(head[4] or 0),
        "tasks_with_subagents": int(head[5] or 0),
        "groups": [
            {"group": g, "tasks": int(n), "people": int(p), "uses": int(u or 0)}
            for g, n, p, u in groups
        ],
        "tools": [
            {
                "key": k, "group": g, "label": lbl, "plugin_id": pid,
                "tasks": int(n), "people": int(p), "uses": int(u or 0),
            }
            for k, g, lbl, pid, n, p, u in tools
        ],
        "models": [
            {"key": m, "label": model_label(m), "tasks": int(n), "people": int(p)}
            for m, n, p in models
        ],
        "approvals": [
            {
                "action": a, "label": approval_label(a), "tasks": int(n),
                "requested": int(rq or 0), "granted_once": int(go or 0),
                "granted_always": int(ga or 0), "reused_grant": int(rg or 0),
                "preempted": int(pe or 0), "denied": int(dn or 0),
            }
            for a, n, rq, go, ga, rg, pe, dn in approvals
        ],
        "files": [
            {"file_type": ft, "created": int(c or 0), "read": int(r or 0)}
            for ft, c, r in files
        ],
    }


# --- schedules & wastage -----------------------------------------------------
def _owner_conditions(f: TaskFilter) -> list[Any]:
    """The person/organisation slicers, applied to a schedule's or finding's owner.

    **The four it leaves out, it leaves out on purpose, and the bar has to say
    so.** Every other page runs through :func:`_task_query`, which applies the
    whole filter; the two callers of this function list rows from ``schedules``
    and ``findings`` instead, and neither table carries a date, a task type, a
    Copilot app or an exclusion flag to filter on. A schedule is a standing
    instruction and a finding describes how things stand now, so there is no
    honest condition to add rather than a missing one.

    That makes the controls for those slicers decoration on Schedules and
    Wastage, which is the one thing ``docs/parity.md`` row 33 forbids — "never a
    filter that appears to be applied and is not". *Task type* is therefore
    hidden on both pages and the date range is explained on both, in
    ``frontend/src/components/FilterBar.tsx`` (``RowSubject``); the app slicer
    was already hidden for its own reasons.
    ``tests/test_filter_honesty.py`` pins the pair together, so applying one of
    these slicers here without un-hiding its control fails the build.

    ``exclude_users`` is a person slicer and is honoured, which is the point of
    saying so: it is only ever set by *How you compare*, whose organisation group
    means "everybody but the viewer", and dropping it here would have put the
    viewer's own schedules inside a figure captioned as everybody but them. That
    figure is discarded today — :func:`_group_figures` keeps five keys and the
    schedule list is not one of them — so this is the honest answer waiting for
    the day somebody puts the organisation's schedules on a screen, not a bug
    anybody could have seen (issue #93).
    """
    conds: list[Any] = []
    if _clean(f.users):
        conds.append(EntraUser.user_id.in_(_clean(f.users)))
    if _clean(f.exclude_users):
        conds.append(EntraUser.user_id.not_in(_clean(f.exclude_users)))
    if _clean(f.departments):
        conds.append(EntraUser.department.in_(_clean(f.departments)))
    if _clean(f.managers):
        conds.append(EntraUser.manager_id.in_(_clean(f.managers)))
    if _clean(f.countries):
        conds.append(EntraUser.country.in_(_clean(f.countries)))
    return conds


def _schedule_row(s: Schedule, name: str | None, department: str | None) -> dict[str, Any]:
    return {
        "schedule_id": s.schedule_id,
        "user_id": s.user_id,
        "user_name": name or s.user_id,
        "department": department,
        "kind": s.kind,
        "brief": (s.brief or "")[:TITLE_CHARS],
        # The size of the wording, for a viewer who may not read the brief.
        # Totals across the schedule's runs; filled in by the callers, which
        # have the session, but always present so no page has to handle a
        # missing key. Words — see _TASK_WORDS.
        "prompt_count": 0,
        "word_count": 0,
        "cadence": s.cadence,
        "cadence_label": s.cadence_label,
        "interval_hours": s.interval_hours,
        "runs": s.runs,
        "first_run": _iso(s.first_run),
        "last_run": _iso(s.last_run),
        "active": s.active,
        "has_setup": bool(s.setup_conversation_id),
        "setup_conversation_id": s.setup_conversation_id,
        "versions": s.versions,
        # How many of this schedule's runs came back with nothing, what share of
        # them that was, and how long it spent working: all three were read from
        # the replies, which are not stored
        # (``docs/specs/prompts-only-retention.md``). Unavailable, never 0 —
        # "0 empty runs" is the claim that every run found something, which is
        # exactly the finding this page used to raise.
        "empty_runs": None,
        "empty_pct": None,
        "off_hours_runs": s.off_hours_runs,
        "stalled_runs": s.stalled_runs,
        "tool_calls": s.tool_calls,
        "active_minutes": None,
        "suggestion": s.suggestion,
    }


async def schedules_list(
    session: AsyncSession, *, f: TaskFilter, include_repeated: bool = True
) -> list[dict[str, Any]]:
    q = (
        select(Schedule, EntraUser.display_name, EntraUser.department)
        .outerjoin(EntraUser, EntraUser.user_id == Schedule.user_id)
        .order_by(Schedule.runs.desc())
    )
    # Person slicers only — see :func:`_owner_conditions` for why the date, task
    # type and app slicers have no condition to add against a schedule, and for
    # what the filter bar is obliged to say on this page because of it.
    conds = _owner_conditions(f)
    if not f.include_excluded:
        conds.append(Schedule.excluded.is_(False))
    if not include_repeated:
        conds.append(Schedule.kind == "scheduled")
    if conds:
        q = q.where(and_(*conds))
    rows = [_schedule_row(s, n, d) for s, n, d in (await session.execute(q)).all()]
    ids = [r["schedule_id"] for r in rows]
    spent = await _schedule_credits(session, ids)
    written = await _schedule_written(session, ids)
    for r in rows:
        r.update(spent.get(r["schedule_id"], {"credits": None, "off_hours_credits": None}))
        if r["schedule_id"] in written:
            r.update(written[r["schedule_id"]])
    return rows


async def _schedule_credits(session: AsyncSession, ids: list[str]) -> dict[str, dict[str, float | None]]:
    """What each schedule cost, and the part spent on runs outside working hours.

    From ``conversation_credits``: Microsoft's own billing sessions, per task.
    An inner join, so a schedule none of whose runs has a credit figure is
    absent rather than carrying a zero — nothing read is not nothing spent.

    The third figure this used to return — what was spent on runs that found
    nothing — is gone rather than zeroed. Whether a run found anything was read
    from its reply and no reply is stored
    (``docs/specs/prompts-only-retention.md``), so the split cannot be made;
    a 0 would have said the money was all well spent. Off-hours is a start
    time, which is still measured.
    """
    if not ids:
        return {}
    rows = (await session.execute(
        select(
            ConversationInsight.schedule_id,
            func.sum(ConversationCredit.credits),
            func.sum(case((ConversationInsight.off_hours.is_(True), ConversationCredit.credits), else_=0)),
        )
        .join(ConversationCredit, ConversationCredit.conversation_id == ConversationInsight.conversation_id)
        .where(ConversationInsight.schedule_id.in_(ids))
        .group_by(ConversationInsight.schedule_id)
    )).all()
    return {
        sid: {"credits": _round(c, 1), "off_hours_credits": _round(o, 1)}
        for sid, c, o in rows
    }


async def _schedule_written(session: AsyncSession, ids: list[str]) -> dict[str, dict[str, int]]:
    """Prompts and words written across each schedule's runs.

    A schedule's own wording is its brief, which an organisation viewer without
    the prompt-reader role does not see; these say how much there is. Words,
    for the reason given at :data:`_TASK_WORDS`.

    The word figure comes from a grouped aggregate over this schedule's own
    messages, joined one-to-one on the task, rather than the correlated
    :data:`_TASK_WORDS` subquery the task pages use. Those pages are bounded by
    a page size; the schedules list is not, so a per-run correlated probe would
    cost one index lookup per run ever made — the join matches how
    :func:`_schedule_credits` right above reaches ConversationCredit.
    """
    if not ids:
        return {}
    words = (
        select(Message.conversation_id.label("conversation_id"), func.sum(Message.word_count).label("words"))
        .where(
            Message.conversation_id.in_(
                select(ConversationInsight.conversation_id).where(ConversationInsight.schedule_id.in_(ids))
            )
        )
        .group_by(Message.conversation_id)
        .subquery("schedule_words")
    )
    rows = (await session.execute(
        select(
            ConversationInsight.schedule_id,
            func.coalesce(func.sum(Conversation.prompt_count), 0),
            func.coalesce(func.sum(words.c.words), 0),
        )
        .join(Conversation, Conversation.conversation_id == ConversationInsight.conversation_id)
        # One row per task by construction (grouped on conversation_id), so the
        # prompt sum above is not multiplied by the message count.
        .outerjoin(words, words.c.conversation_id == Conversation.conversation_id)
        .where(ConversationInsight.schedule_id.in_(ids))
        .group_by(ConversationInsight.schedule_id)
    )).all()
    return {
        sid: {
            "prompt_count": int(p or 0),
            "word_count": int(c or 0),
        }
        for sid, p, c in rows
    }


async def schedule_detail(session: AsyncSession, schedule_id: str) -> dict[str, Any] | None:
    row = (
        await session.execute(
            select(Schedule, EntraUser.display_name, EntraUser.department)
            .outerjoin(EntraUser, EntraUser.user_id == Schedule.user_id)
            .where(Schedule.schedule_id == schedule_id)
        )
    ).first()
    if row is None:
        return None
    s, name, dept = row
    runs = (
        await session.execute(
            select(
                Conversation.conversation_id, Conversation.started_at, ConversationInsight.local_started_at,
                ConversationInsight.off_hours,
                ConversationInsight.stalled_on_approval, ConversationAudit.tool_calls,
            )
            .join(ConversationInsight, ConversationInsight.conversation_id == Conversation.conversation_id)
            .outerjoin(ConversationAudit, ConversationAudit.conversation_id == Conversation.conversation_id)
            .where(ConversationInsight.schedule_id == schedule_id)
            .order_by(Conversation.started_at.desc())
        )
    ).all()
    out = _schedule_row(s, name, dept)
    out.update((await _schedule_credits(session, [schedule_id])).get(
        schedule_id, {"credits": None, "off_hours_credits": None}))
    out.update((await _schedule_written(session, [schedule_id])).get(schedule_id, {}))
    out["brief"] = s.brief
    costs = dict((await session.execute(
        select(ConversationCredit.conversation_id, ConversationCredit.credits)
        .join(ConversationInsight, ConversationInsight.conversation_id == ConversationCredit.conversation_id)
        .where(ConversationInsight.schedule_id == schedule_id)
    )).all())
    # Each run's own line. Whether it found anything and how long it worked were
    # read from the reply and are unavailable rather than false and zero
    # (``docs/specs/prompts-only-retention.md``); the start time, the off-hours
    # flag and the tool calls are measured and stay.
    out["runs_list"] = [
        {
            "conversation_id": tid, "started_at": _iso(st), "local_started_at": loc,
            "empty_result": None, "off_hours": bool(off),
            "active_seconds": None, "stalled": bool(stl), "tool_calls": tc,
            "credits": _round(costs.get(tid), 2),
        }
        for tid, st, loc, off, stl, tc in runs
    ]
    return out


_SEVERITY = case(
    (Finding.severity == "high", 0), (Finding.severity == "medium", 1), else_=2
)


async def findings_list(session: AsyncSession, *, f: TaskFilter) -> list[dict[str, Any]]:
    q = (
        select(Finding, EntraUser.display_name, EntraUser.department)
        .outerjoin(EntraUser, EntraUser.user_id == Finding.user_id)
        .order_by(_SEVERITY, Finding.weight.desc())
    )
    # Person slicers only, and ``findings`` has even less to filter on than
    # ``schedules`` — no date, no task type, no app, not even an exclusion flag.
    # See :func:`_owner_conditions`. Wastage's other half, the unused-licence
    # figure, is a separate route that *does* narrow by date, which is why the
    # bar on that page says the dates change one figure and not the rest.
    conds = _owner_conditions(f)
    if conds:
        q = q.where(and_(*conds))
    found = (await session.execute(q)).all()
    sched = await _schedule_credits(session, [x.schedule_id for x, _, _ in found if x.schedule_id])
    task_credits = dict((await session.execute(
        select(ConversationCredit.conversation_id, ConversationCredit.credits).where(
            ConversationCredit.conversation_id.in_([x.conversation_id for x, _, _ in found if x.conversation_id] or [""])
        )
    )).all())

    def wasted(x: Finding) -> float | None:
        # What the finding cost, where there is a figure for it: the runs it is
        # about for a schedule (the off-hours ones), the whole schedule for one
        # that runs too often, and the task itself otherwise.
        #
        # ``empty_runs`` was a seventh kind of finding and a seventh entry here.
        # Both are gone: the finding said a schedule keeps coming back with
        # nothing, which was read from the replies that are no longer stored
        # (``docs/specs/prompts-only-retention.md``).
        if x.schedule_id and x.schedule_id in sched:
            s = sched[x.schedule_id]
            return {"off_hours": s["off_hours_credits"]}.get(x.kind, s["credits"])
        if x.conversation_id and x.conversation_id in task_credits:
            return _round(task_credits[x.conversation_id], 1)
        return None

    return [
        {
            "finding_id": x.finding_id, "kind": x.kind, "severity": x.severity,
            "user_id": x.user_id, "user_name": name or x.user_id, "department": dept,
            "schedule_id": x.schedule_id, "conversation_id": x.conversation_id, "headline": x.title,
            "detail": x.detail, "suggestion": x.suggestion, "weight": x.weight,
            "evidence": x.evidence,
            "credits": wasted(x),
        }
        for x, name, dept in found
    ]


async def schedule_owner(session: AsyncSession, schedule_id: str) -> str | None:
    return await session.scalar(select(Schedule.user_id).where(Schedule.schedule_id == schedule_id))


# --- analysis ------------------------------------------------------------
def _prompt_only_analysis(value: Any) -> bool:
    """Explicit null is the new prompt-only contract; unknown never grants prose."""
    return getattr(value, "legacy_basis", object()) is None


def _analysis_dict(a: ConversationAnalysis, *, from_schedule: bool = False) -> dict[str, Any]:
    if a.status == NOT_VALIDATED_STATUS:
        # Held back, not broken: the Brief score framework has only been checked
        # in English, so a brief written in something else is left unscored and
        # says so (:mod:`shared.language`). The language is named when the
        # characters or the client setting named one; a writing system several
        # languages share names none of them.
        return {
            "status": NOT_VALIDATED_STATUS,
            "language": a.language,
            "language_name": language_name(a.language) if a.language else None,
            "language_basis": a.language_basis,
            "analysed_at": _iso(a.analysed_at),
            "from_schedule": from_schedule,
        }
    if a.status != "ok":
        return {
            "status": "failed",
            # Stored provider errors may quote old input or response text.
            "error": None,
            "analysed_at": _iso(a.analysed_at),
            "from_schedule": from_schedule,
        }
    prompt_only = _prompt_only_analysis(a)
    return {
        "status": "ok",
        "notes_withheld": not prompt_only and bool(a.summary or a.insight or a.coaching_tip or a.better_prompt),
        # A scheduled run that wasn't analysed itself shows its schedule's
        # classification, and says so, because what is on screen was judged
        # from another run of the same standing instruction.
        "from_schedule": from_schedule,
        "analysed_at": _iso(a.analysed_at),
        "model": a.model,
        "scored": bool(a.scored),
        "score": a.delegation_score,
        # Each lever is 0-3; None = the task didn't need this lever, which is
        # why levers_applied is sent alongside — "8, over five levers" is a
        # different claim from "8, over all seven".
        "levers": {lever: getattr(a, lever) for lever in LEVERS},
        "levers_applied": a.levers_applied,
        "lever_detail": (a.lever_detail or None) if prompt_only else None,
        "framework_version": a.framework_version,
        # What this judgement was made from, when it was not made from the
        # prompt alone. ``"response_visible"`` means it was written while
        # Copilot's reply was still being stored and shown to the judge, so the
        # wording below — summary, insight, coaching_tip, better_prompt — cites
        # evidence this product no longer holds and cannot be checked against
        # anything. Null on every judgement made since. It is a string and not
        # a flag because it names the basis rather than asserting a reply still
        # exists, and a basis added later needs no second key. Published rather
        # than used to blank the score: the score is the person's own brief
        # being judged, which is why it stands (``docs/specs/
        # prompts-only-retention.md``).
        "legacy_basis": a.legacy_basis,
        "weakest_lever": a.weakest_lever,
        # How the task turned out, and why the judge said so. Both are answered
        # unavailable, for every analysis including the ones stored before the
        # change: the judge decided an outcome by reading Copilot's reply, and
        # no reply is stored (``docs/specs/prompts-only-retention.md``). Not
        # "unclear" — that is a judgement, and nobody made it.
        "outcome": None,
        "outcome_reason": None,
        "task_type": a.task_type,
        "business_function": a.business_function,
        "use_case": a.use_case,
        "data_sources": list(a.data_sources or []),
        "destinations": list(a.destinations or []),
        "complexity": a.complexity,
        "summary": a.summary if prompt_only else None,
        # How the person sounded, and what the task says about adoption. The
        # insight is for whoever is rolling Copilot out; coaching_tip is for
        # the person who gave the task.
        "sentiment": a.sentiment,
        "insight": a.insight if prompt_only else None,
        "coaching_tip": a.coaching_tip if prompt_only else None,
        "better_prompt": a.better_prompt if prompt_only else None,
        "sensitive_info": bool(a.sensitive_info),
    }


async def _task_analysis(
    session: AsyncSession, conversation_id: str, schedule_id: str | None
) -> dict[str, Any] | None:
    own = await session.get(ConversationAnalysis, conversation_id)
    if own is not None and own.status == "ok":
        return _analysis_dict(own)
    if schedule_id:
        borrowed = await session.scalar(
            select(ConversationAnalysis)
            .where(
                ConversationAnalysis.schedule_id == schedule_id,
                ConversationAnalysis.status == "ok",
                ConversationAnalysis.scored.is_(False),
            )
            .order_by(ConversationAnalysis.analysed_at.desc())
            .limit(1)
        )
        if borrowed is not None:
            return _analysis_dict(borrowed, from_schedule=True)
    return _analysis_dict(own) if own is not None else None


def _mean(values: list[float]) -> float | None:
    return round(statistics.fmean(values), 1) if values else None


def _pct(part: int, whole: int) -> float | None:
    return round(100 * part / whole, 1) if whole else None


_SCHEDULE_KINDS = ("scheduled", "likely_scheduled", "schedule_setup")

#: A scored brief: what every average, lever and weekly figure in
#: :func:`analysis_report` is over. Spelled once because it is now applied in
#: SQL as well as in Python (``scored`` in that function), and the two forms
#: have to stay the same population or an average and its denominator stop
#: being about the same rows.
_SCORED_BRIEF = and_(
    ConversationAnalysis.scored.is_(True),
    ConversationAnalysis.delegation_score.is_not(None),
)


async def analysis_coverage(
    session: AsyncSession,
    *,
    analysed: int,
    awaiting: int,
    not_validated: int = 0,
    not_validated_languages: list[str] | None = None,
) -> dict[str, Any]:
    """Whether the scores on a report rest on all the work, or on part of it.

    A figure that silently averages a tenth of the work reads exactly like one
    that averages all of it, so a page carrying Brief scores says what they rest
    on (``docs/consolidation.md`` → *Collection and analysis volume*). Four
    things narrow it, and they stack:

    * the analysis scope is a sample from each person rather than everything;
    * a backfill was told to analyse fewer days than it collected, so the older
      history is counted but not scored;
    * the last analysis run ended owing a backlog, because the Azure OpenAI
      deployment is rate limited or out of quota;
    * some briefs were not written in English, and the Brief score framework has
      only been checked in English (:mod:`shared.language`).

    The last one is different in kind from the other three: nothing is owed on
    those tasks and no later run will score them, so they are not a backlog. It
    still narrows what the average rests on, which is the question this answers.

    ``complete`` is the only field a page has to read: false means say so on
    screen rather than presenting the average as the whole picture.
    """
    cfg = await session.get(AppConfig, 1)
    scope = (cfg.analysis_scope if cfg else None) or "everything"
    sample_per_week = (cfg.analysis_sample_per_week if cfg else None) or 10
    analysis_days = cfg.analysis_backfill_days if cfg else None
    # The most recent analysis run of any origin — scheduled, manual or backfill
    # — because a backlog is a backlog whichever run left it. Organisation-wide
    # and unaffected by the report's filter, so it is read once per request: a
    # page that reports three groups asked the question three times (issue #93).
    last = await request_cache.once("last_analysis_run", lambda: session.scalar(
        select(JobRun)
        .where(JobRun.job_name.like("%analysis"))
        .order_by(JobRun.started_at.desc())
        .limit(1)
    ))
    stats = (last.stats if last else None) or {}
    backlog = int(stats.get("backlog") or 0)
    total = analysed + awaiting
    return {
        "analysed": int(analysed),
        "awaiting": int(awaiting),
        "pct": _round(100 * analysed / total) if total else None,
        "scope": scope,
        # Only meaningful in sample mode; None rather than the stored number so
        # the page cannot show a sample size that isn't being applied.
        "sample_per_week": sample_per_week if scope == "sample" else None,
        "analysis_backfill_days": analysis_days,
        "backlog": backlog,
        "waiting_for_quota": int(stats.get("waiting_for_quota") or 0),
        "not_validated": int(not_validated),
        # The languages we could name, named. A writing system several languages
        # share (Cyrillic, Arabic script) proves the brief is not English without
        # naming what it is, so it is counted above and absent here rather than
        # attributed to the biggest language that uses it.
        "not_validated_languages": sorted(not_validated_languages or []),
        "complete": (
            scope == "everything"
            and analysis_days is None
            and not backlog
            and not awaiting
            and not not_validated
        ),
    }


async def analysis_report(session: AsyncSession, *, f: TaskFilter) -> dict[str, Any]:
    """What the analysis found across the filtered tasks.

    Scores come only from briefs people typed; classification covers every
    analysed conversation, including one run per schedule.

    Since phase 7c the filter decides the population rather than this function:
    ``/metrics/analysis`` asks for every Copilot app, so the scores, the levers,
    the people and the departments here are all about prompts typed anywhere.

    **The outcome tally and ``completed_pct`` are both answered null now, on
    every row and on the report itself.** How a task turned out was the judge's
    reading of Copilot's reply, and no reply is stored
    (``docs/specs/prompts-only-retention.md``). They are not 0%, not an empty
    chart and not "unclear": an empty tally reads as "no work completed" and
    "unclear" is a judgement nobody made. The keys stay so that a screen can
    tell *not measured* from a figure of nothing.
    """
    # Every analysed row in the selection, and only the columns something below
    # reads off an individual row. Eleven more used to come along: the seven
    # lever ratings, the framework stamp and its date, the conversation id and
    # the date — all of which were only ever added up, averaged or maximised, so
    # they are now counted by the database in the three queries that follow
    # (issue #93). What keeps this fetch here at all is named at the bottom of
    # this function: ``use_cases`` and ``people`` each pick a most-common value,
    # and a tie in one of those is settled by whichever row came back first.
    rows = (
        await session.execute(
            _task_query(
                f,
                Conversation.user_id,
                EntraUser.display_name.label("name"),
                EntraUser.department.label("department"),
                ConversationInsight.kind,
                ConversationAnalysis.scored,
                ConversationAnalysis.delegation_score.label("score"),
                ConversationAnalysis.weakest_lever,
                ConversationAnalysis.task_type,
                ConversationAnalysis.business_function,
                ConversationAnalysis.use_case,
            ).where(ConversationAnalysis.conversation_id.is_not(None))
        )
    ).all()
    # Split into two counts the database adds together, the same way and for
    # the same reason as the Administration page's awaiting count
    # (``api/routers/admin.py``). An ``EXISTS`` underneath an ``OR`` is one
    # PostgreSQL will not turn into a semi-join: it stays a sub-plan hanging off
    # a row filter. Split out, it becomes a semi-join against
    # ``ix_messages_typed_prompt``.
    #
    # **A smaller win here than there, and said plainly because the figure is
    # the point.** On the 25,000-person load test this count went from 4.63 s to
    # 3.67 s by the database's own measurement of it. It is not the 5.5 s to
    # 1.5 s the Administration page got, because there the old wording missed the
    # index altogether; here it already matched. Both shapes probe the index
    # 631,132 times — once per conversation — so the remaining cost is the
    # per-conversation loop itself, which is still the slowest thing on this
    # page and is still open on issue #93. The page's own wall time does not
    # visibly change yet: another query on it costs about the same.
    #
    # The two halves are a setup conversation and everything else — the kind is
    # coalesced, so it is never NULL and exactly one half is true of every row.
    # The sum is the same number the single statement gave, not an estimate of
    # it: both returned 637,267 on the load test. A setup conversation needs no
    # typed-prompt test at all — its words are Cowork's and it is classified
    # rather than scored, which is why it was the other side of the ``OR``.
    _kind = func.coalesce(ConversationInsight.kind, "typed")
    _pending_base = _task_query(f, func.count()).where(
        ConversationAnalysis.conversation_id.is_(None),
        Conversation.first_prompt_id.is_not(None),
        # A brief held back for its language is not awaiting anything: no
        # run will score it until the framework is checked in that language.
        ~_GATED_BY_LANGUAGE,
    )
    pending = await session.scalar(
        select(
            _pending_base.where(_kind == "schedule_setup").scalar_subquery()
            + _pending_base.where(
                or_(
                    ConversationInsight.kind.is_(None),
                    ConversationInsight.kind.in_(("typed", "repeated")),
                ), HAS_TYPED_PROMPT
            ).scalar_subquery()
        )
    ) or 0
    # Counted separately, and by language, because "we haven't got to these yet"
    # and "these will never be scored as things stand" are different answers and
    # the page gives the second one in words.
    held = (
        await session.execute(
            _task_query(f, _Gate.language, func.count().label("tasks"))
            .join(
                _Gate,
                and_(
                    _Gate.conversation_id == Conversation.conversation_id,
                    _Gate.status == NOT_VALIDATED_STATUS,
                ),
            )
            .group_by(_Gate.language)
        )
    ).all()
    not_validated = sum(int(r.tasks or 0) for r in held)
    held_languages = sorted({language_name(r.language) for r in held if r.language})

    scored = [r for r in rows if r.scored and r.score is not None]
    scores = [r.score for r in scored]

    # Which framework version produced the scores in this report, measured off
    # the rows (``AGENTS.md`` → *Measured, not invented*). Only a scored row
    # carries a version — a scheduled run is classified and never scored, so
    # ``worker/analysis.py`` stamps it NULL — which is why this reads the stamp
    # rather than counting analysed rows.
    #
    # One row per version present, rather than the stamp and its date on every
    # analysed row: there are at most a handful of versions, and the answer is
    # the set of them plus the newest one. The front end had been living with a
    # hardcoded 1 in a React page, which goes on claiming version 1 after
    # version 2 ships while every stored row says otherwise.
    #
    # Two fields, because one integer cannot honestly describe a report. A date
    # range straddling a framework change holds rows scored under both, and a
    # single number would have to pick one and pretend the rest agreed with it:
    # the page would then put "version 1" under an average that is half version
    # 2. So ``framework_version`` is the version of the newest analysis in
    # scope — what the scoring is doing *now* — and ``framework_versions`` is
    # every distinct version present, so a screen can say "versions 1 and 2"
    # and let the reader distrust the trend line as much as it deserves.
    #
    # Newest by ``analysed_at`` rather than by the highest version number. They
    # agree while versions only ever go up, and they disagree exactly when a
    # framework has been rolled back — the one case where reporting the largest
    # number would name a version nothing is being scored under any more.
    stamped = (
        await session.execute(
            _task_query(
                f,
                ConversationAnalysis.framework_version,
                func.max(ConversationAnalysis.analysed_at).label("analysed_at"),
            )
            .where(ConversationAnalysis.framework_version.is_not(None))
            .group_by(ConversationAnalysis.framework_version)
        )
    ).all()
    newest = max(
        stamped,
        # ``analysed_at`` is NOT NULL in the schema, but a row written by hand —
        # a fixture, a backfill script — can still arrive without one, and those
        # sort last. The leading boolean is what keeps them there: a sentinel
        # date would have to be compared against the column's own values, and
        # SQLite hands those back naive where PostgreSQL hands them back
        # aware, so the comparison raises on one database and not the other.
        #
        # Grouping first does not change which version wins. The greatest
        # ``(dated, analysed_at, version)`` across all the rows is held by the
        # version whose own newest analysis is the newest of all, and the tie
        # between two versions analysed at the same instant is broken by the
        # higher version number either way round.
        key=lambda r: (r.analysed_at is not None, r.analysed_at, r.framework_version),
        default=None,
    )

    def avg_score(group: list[Any]) -> float | None:
        return _mean([r.score for r in group if r.scored and r.score is not None])

    def most_common(values: list[str | None]) -> str | None:
        # Why the row fetch above still exists. ``Counter.most_common`` breaks a
        # tie by what it saw first, which here is whichever row the database
        # handed back first — unspecified, and not reproducible from a ``GROUP
        # BY key, value`` count. So the three figures that use this (a person's
        # weakest lever, a use case's task type and its business function) are
        # the last rollups in this report that cannot be pushed into SQL without
        # changing a value somebody reads, and they hold every other rollup over
        # these rows here with them. Giving the tie a stated rule — highest
        # count, then alphabetical — would free all of it, and is a decision
        # about what the screen says rather than about how it is computed.
        counted = Counter(v for v in values if v)
        return counted.most_common(1)[0][0] if counted else None

    # The levers, counted in SQL. Twenty-one numbers come out of this — a total,
    # a count and a weakest-lever tally per lever — and they used to be worked
    # out by carrying seven nullable ratings on every analysed row in the
    # selection back into Python. One row of sums instead, over the scored rows,
    # which is the same population ``scored`` above is.
    #
    # Totals and counts rather than SQL's ``AVG``, deliberately: ``AVG`` over an
    # integer column comes back as a Decimal from PostgreSQL and a float from
    # SQLite, and rounding those to one place does not always agree — a mean of
    # exactly 1.05 rounds to 1.1 as a float and to 1.0 as a Decimal. Dividing
    # two integers here is the arithmetic ``_mean`` was already doing, on both
    # databases, so the figure on screen cannot move.
    lever_sums: list[Any] = []
    for lever in LEVERS:
        col = getattr(ConversationAnalysis, lever)
        lever_sums += [
            func.sum(case((col.is_not(None), col), else_=0)).label(f"{lever}_total"),
            func.sum(case((col.is_not(None), 1), else_=0)).label(f"{lever}_needed"),
            func.sum(
                case((ConversationAnalysis.weakest_lever == lever, 1), else_=0)
            ).label(f"{lever}_weakest"),
        ]
    lever_row = (
        await session.execute(_task_query(f, *lever_sums).where(_SCORED_BRIEF))
    ).one()
    levers = []
    for lever in LEVERS:
        needed = int(getattr(lever_row, f"{lever}_needed") or 0)
        total = int(getattr(lever_row, f"{lever}_total") or 0)
        levers.append({
            "lever": lever,
            "average": round(total / needed, 1) if needed else None,
            "needed_pct": _pct(needed, len(scored)),
            "weakest": int(getattr(lever_row, f"{lever}_weakest") or 0),
        })

    def tally(attr: str) -> list[dict[str, Any]]:
        # The ``over`` argument this used to take existed for one tally whose
        # population was narrower than the report's — outcomes — and that tally
        # is no longer produced at all.
        groups: dict[str, list[Any]] = defaultdict(list)
        for r in rows:
            groups[getattr(r, attr) or "other"].append(r)
        return sorted(
            (
                {
                    "key": key,
                    "tasks": len(g),
                    "people": len({r.user_id for r in g}),
                    "average_score": avg_score(g),
                    # Not measured, for the reason in this function's docstring.
                    "completed_pct": None,
                }
                for key, g in groups.items()
            ),
            key=lambda x: (-x["tasks"], x["key"]),
        )

    use_groups: dict[str, list[Any]] = defaultdict(list)
    for r in rows:
        if r.use_case:
            use_groups[r.use_case].append(r)
    use_cases = sorted(
        (
            {
                "use_case": uc,
                "tasks": len(g),
                "people": len({r.user_id for r in g}),
                "departments": sorted({r.department for r in g if r.department}),
                "task_type": most_common([r.task_type for r in g]),
                "business_function": most_common([r.business_function for r in g]),
                "average_score": avg_score(g),
                "completed_pct": None,
                "scheduled": any((r.kind or "typed") in _SCHEDULE_KINDS for r in g),
            }
            for uc, g in use_groups.items()
        ),
        key=lambda x: (-x["people"], -x["tasks"], x["use_case"]),
    )

    by_person: dict[str, list[Any]] = defaultdict(list)
    for r in rows:
        by_person[r.user_id].append(r)
    people = sorted(
        (
            {
                "user_id": uid,
                "name": g[0].name or uid,
                "department": g[0].department,
                "analysed": len(g),
                "scored": sum(1 for r in g if r.scored and r.score is not None),
                "average_score": avg_score(g),
                "weakest_lever": most_common([r.weakest_lever for r in g if r.scored]),
                "completed_pct": None,
            }
            for uid, g in by_person.items()
        ),
        key=lambda x: (x["average_score"] is None, -(x["average_score"] or 0), x["name"]),
    )

    by_dept: dict[str, list[Any]] = defaultdict(list)
    for r in rows:
        by_dept[r.department or "Unknown"].append(r)
    departments = sorted(
        (
            {
                "department": d,
                "people": len({r.user_id for r in g}),
                "analysed": len(g),
                "scored": sum(1 for r in g if r.scored and r.score is not None),
                "average_score": avg_score(g),
                "completed_pct": None,
            }
            for d, g in by_dept.items()
        ),
        key=lambda x: (-x["analysed"], x["department"]),
    )

    # Per day, from the database; folded into weeks here. One row per day the
    # selection covers rather than one per scored task, and the day-to-Monday
    # arithmetic stays in Python on purpose: PostgreSQL has ``date_trunc('week',
    # …)`` and SQLite has nothing that agrees with it, so a week boundary
    # computed in SQL would be a figure that depends on which database answered.
    # Summing the days of a week gives the same total and the same count as
    # averaging that week's scores one by one.
    week_rows = (
        await session.execute(
            _task_query(
                f,
                Conversation.conversation_date,
                func.count().label("tasks"),
                func.sum(ConversationAnalysis.delegation_score).label("total"),
            )
            .where(_SCORED_BRIEF, Conversation.conversation_date.is_not(None))
            .group_by(Conversation.conversation_date)
        )
    ).all()
    weekly: dict[date, list[int]] = {}
    for r in week_rows:
        d = r.conversation_date
        week = weekly.setdefault(d - timedelta(days=d.weekday()), [0, 0])
        week[0] += int(r.tasks or 0)
        week[1] += int(r.total or 0)

    return {
        "population": "Collected content only",
        "analysed": len(rows),
        "scored": len(scored),
        "pending": int(pending),
        # What these scores rest on. The page states it whenever it isn't
        # everything, so an average over a sample is never read as an average
        # over the organisation.
        "coverage": await analysis_coverage(
            session,
            analysed=len(rows),
            awaiting=int(pending),
            not_validated=not_validated,
            not_validated_languages=held_languages,
        ),
        # None, not a number, when nothing in scope has been scored: an empty
        # report is a real state — a fresh installation, or a filter that
        # matches nobody — and a version printed over no figures at all is a
        # claim about scoring that never happened.
        "framework_version": newest.framework_version if newest is not None else None,
        "framework_versions": sorted({r.framework_version for r in stamped}),
        "average_score": _mean(scores),
        "median_score": statistics.median(scores) if scores else None,
        "strong_pct": _pct(sum(1 for s in scores if s >= 8), len(scores)),
        "weak_pct": _pct(sum(1 for s in scores if s <= 5), len(scores)),
        "completed_pct": None,
        "score_distribution": [
            {"score": s, "tasks": sum(1 for x in scores if x == s)} for s in range(1, 11)
        ],
        "levers": levers,
        # Null rather than an empty list, deliberately. An empty chart reads as
        # "none of the work completed" — a figure — where null is the absence of
        # one, and absence is the true answer: the outcome was the judge's
        # reading of a reply nobody keeps
        # (``docs/specs/prompts-only-retention.md``).
        "outcomes": None,
        "task_types": tally("task_type"),
        "business_functions": tally("business_function"),
        "use_cases": use_cases,
        "people": people,
        "departments": departments,
        "weekly": [
            {
                "week": _iso(w),
                "tasks": tasks,
                "average_score": round(total / tasks, 1) if tasks else None,
            }
            for w, (tasks, total) in sorted(weekly.items())
        ],
    }


async def _quality_baseline(session: AsyncSession, *, f: TaskFilter) -> dict[str, Any]:
    """Only the scores and levers a comparison displays.

    The same analysed population as analysis_report(), not its pending count,
    framework history, named people or weekly series. Organisation baselines on
    a person's page used to compute all of those and discard them; the pending
    count alone probes messages once per conversation (issue #93).

    Keep the reference report's arithmetic in Python: fmean and rounding must
    agree on SQLite and PostgreSQL, including NULL ratings and zero ratings.

    ``completed_pct`` is still a key and is always null, matching
    :func:`analysis_report`, because the comparison this feeds puts a group's
    figure beside the viewer's own and both have to read *not measured* rather
    than one of them reading 0%.
    """
    rows = (await session.execute(
        _task_query(
            f, ConversationAnalysis.scored,
            ConversationAnalysis.delegation_score.label("score"),
            *(getattr(ConversationAnalysis, lever) for lever in LEVERS),
        ).where(ConversationAnalysis.conversation_id.is_not(None))
    )).all()
    scored = [r for r in rows if r.scored and r.score is not None]
    return {
        "average_score": _mean([r.score for r in scored]),
        "completed_pct": None,
        "levers": [
            {"lever": lever, "average": _mean([
                getattr(r, lever) for r in scored if getattr(r, lever) is not None
            ])}
            for lever in LEVERS
        ],
    }


async def _department_scores(session: AsyncSession, *, f: TaskFilter) -> dict[str, float | None]:
    """Each department's average Brief score, and nothing else.

    **Patterns** shows one number out of :func:`analysis_report` — a
    department's average score — and used to compute the entire report to get
    it, then discard the use cases, the people, the levers, the framework
    history, the weekly series and the coverage count. The discarded part
    includes the pending count, which probes ``messages`` once per conversation
    and is the slowest statement in the product (issue #93); Patterns is scoped
    to every Copilot app, so it drove that probe over the widest population
    there is.

    The arithmetic stays in Python for the same reason it does in
    :func:`_quality_baseline`: ``fmean`` and the rounding have to give the same
    answer on SQLite and on PostgreSQL, and a database ``avg()`` does not
    promise that. A department with nothing scored in it is absent from the
    result rather than present with a zero, so the page says *not measured*.
    """
    rows = (await session.execute(
        _task_query(
            f, EntraUser.department,
            ConversationAnalysis.delegation_score.label("score"),
        )
        .where(ConversationAnalysis.conversation_id.is_not(None))
        .where(_SCORED_BRIEF)
    )).all()
    by_dept: dict[str, list[float]] = defaultdict(list)
    for r in rows:
        by_dept[r.department or "Unknown"].append(r.score)
    return {d: _mean(scores) for d, scores in by_dept.items()}


async def _activity_baseline(session: AsyncSession, *, f: TaskFilter) -> dict[str, Any]:
    """The three activity ratios comparisons read, without unused medians."""
    if not f.cowork_only and await observed_usage.active(session):
        r = await _observed_summary(session, f)
        return {key: r[key] for key in ("tasks_per_person", "prompts_per_task", "follow_up_pct")}
    row = (await session.execute(_task_query(
        f, func.count().label("tasks"),
        func.coalesce(func.sum(Conversation.prompt_count), 0).label("prompts"),
        func.count(distinct(Conversation.user_id)).label("people"),
        func.sum(case((Conversation.prompt_count > 1, 1), else_=0)).label("follow_up"),
    ))).one()
    tasks, prompts, people = int(row.tasks), int(row.prompts), int(row.people)
    return {
        "tasks_per_person": _round(tasks / people) if people else None,
        "prompts_per_task": _round(prompts / tasks) if tasks else None,
        "follow_up_pct": _round(100 * int(row.follow_up or 0) / tasks) if tasks else None,
    }


async def _credit_baseline(session: AsyncSession, *, f: TaskFilter) -> dict[str, Any]:
    """Cost ratios from the same costed rows, without building unused tables.

    Sum the values just as cost_report() does: SQL SUM of floating-point values
    can round differently. No catalogue, schedule, Azure spend or headroom is
    needed for these two ratios, and absence remains None rather than zero.
    """
    rows = (await session.execute(
        _task_query(f, Conversation.user_id, ConversationCredit.credits)
        .where(ConversationCredit.conversation_id.is_not(None))
    )).all()
    total = sum(r.credits or 0 for r in rows)
    people = len({r.user_id for r in rows})
    return {
        "credits_per_task": round(total / len(rows), 2) if rows else None,
        "credits_per_person": round(total / people, 1) if people else None,
    }


async def personal_analysis(session: AsyncSession, user_id: str) -> dict[str, Any]:
    """One person's prompt-quality coaching, with organisation averages alongside.

    Every Copilot app since phase 7c, which is why this is no longer described
    as delegation coaching: a question somebody typed into Copilot Chat is a
    brief they wrote and can be coached on, judged on the four levers a chat
    prompt can have rather than the seven a delegation needs
    (``docs/brief-quality.md``). The levers a chat prompt was never asked for
    come back NULL and are left out of its score, so a chat score and a Cowork
    score are both "how well was this briefed" and sit on one axis honestly.

    The organisation figures are aggregates only — never anyone else's tasks.
    """
    mine = await analysis_report(session, f=TaskFilter(users=[user_id], cowork_only=False))
    org = await _quality_baseline(session, f=TaskFilter(cowork_only=False))
    shared = await _shared_use_cases(session, user_id)
    # The lever to work on: lowest average among those this person's tasks
    # actually needed, ignoring ones seen only once.
    candidates = [
        lv for lv in mine["levers"]
        if lv["average"] is not None and (lv["needed_pct"] or 0) * mine["scored"] >= 200
    ] or [lv for lv in mine["levers"] if lv["average"] is not None]
    focus = min(candidates, key=lambda lv: lv["average"]) if candidates else None
    recent = (
        await session.execute(
            _task_query(
                TaskFilter(users=[user_id], cowork_only=False),
                Conversation.conversation_id,
                Conversation.started_at,
                func.substr(_First.text, 1, TITLE_CHARS).label("title"),
                Conversation.prompt_count,
                _TASK_WORDS.label("word_count"),
                ConversationAnalysis.delegation_score,
                ConversationAnalysis.weakest_lever,
                ConversationAnalysis.use_case,
                ConversationAnalysis.coaching_tip,
                ConversationAnalysis.better_prompt,
                # Same marker as the task page publishes: a tip written while
                # Copilot's reply was visible to the judge says so, rather than
                # sitting in this list indistinguishable from one written from
                # the brief alone.
                ConversationAnalysis.legacy_basis,
            )
            .outerjoin(
                _First,
                and_(_First.conversation_id == Conversation.conversation_id, _First.message_id == Conversation.first_prompt_id),
            )
            .where(
                # Every Copilot app, with no clause here narrowing it to Cowork.
                # The coached conversations under *Your coaching* have to be the
                # same population the figures above them are averaged over, and
                # those come from ``analysis_report`` with ``cowork_only=False``
                # a few lines up: a Cowork-only list beneath an every-app
                # average would show somebody a score they cannot find the work
                # behind. *Your coaching* and the organisation Prompt quality
                # page widened in the same phase for the same reason — one of
                # them on its own would have a person's own page and the page
                # their manager reads disagree about what is being coached
                # (``docs/specs/phase-7-every-app.md``).
                Conversation.user_id == user_id,
                ConversationAnalysis.scored.is_(True),
                func.coalesce(ConversationInsight.excluded, False).is_(False),
            )
            .order_by(Conversation.started_at.desc())
            .limit(8)
        )
    ).all()
    return {
        "user_id": user_id,
        "analysed": mine["analysed"],
        "scored": mine["scored"],
        "pending": mine["pending"],
        # Held back for their language, and which languages. Without these a
        # person every one of whose briefs was held back is told coaching
        # "appears once you've typed a brief" — false, and a dead end, because
        # a held-back brief is never re-tried while the framework stands.
        "not_validated": mine["coverage"]["not_validated"],
        "not_validated_languages": mine["coverage"]["not_validated_languages"],
        "average_score": mine["average_score"],
        "org_average_score": org["average_score"],
        "completed_pct": mine["completed_pct"],
        "org_completed_pct": org["completed_pct"],
        # This person's own rows, not the organisation's: the figures on their
        # coaching page are theirs, so the version labelling them has to be the
        # one that scored *their* briefs. Somebody whose last brief was scored
        # months ago is told the version it was scored under, not the version
        # their colleagues are being scored under this week — and ``mine`` holds
        # both the newest version and every distinct version among them, so a
        # person coached across a framework change is told that too rather than
        # shown one number over a mixed average.
        "framework_version": mine["framework_version"],
        "framework_versions": mine["framework_versions"],
        # Levers are rated 0-3, so 2.5 is the line between "usually adequate"
        # and "usually specific and actionable". Above it there is nothing
        # worth singling out, and the page says so rather than inventing a
        # weakness. The None check is explicit on purpose: 0 is a real rating
        # — the lever was needed and the brief had nothing — and "or" would
        # have read the worst possible lever as nothing to work on.
        "focus_lever": (
            focus["lever"]
            if focus and focus["average"] is not None and focus["average"] < FOCUS_BELOW
            else None
        ),
        "levers": [
            {**lv, "org_average": next((o["average"] for o in org["levers"] if o["lever"] == lv["lever"]), None)}
            for lv in mine["levers"]
        ],
        "outcomes": mine["outcomes"],
        "use_cases": mine["use_cases"],
        "shared_use_cases": shared,
        "weekly": mine["weekly"],
        "recent": [
            {
                "conversation_id": r.conversation_id,
                "started_at": _iso(r.started_at),
                "title": r.title,
                # Beside a title that may be withheld, the size of what is.
                "prompt_count": int(r.prompt_count or 0),
                "word_count": int(r.word_count or 0),
                "score": r.delegation_score,
                "weakest_lever": r.weakest_lever,
                "use_case": r.use_case,
                "coaching_tip": r.coaching_tip if _prompt_only_analysis(r) else None,
                "better_prompt": r.better_prompt if _prompt_only_analysis(r) else None,
                "coaching_tip_withheld": not _prompt_only_analysis(r) and bool(r.coaching_tip),
                "legacy_basis": r.legacy_basis,
            }
            for r in recent
        ],
    }


# --- personal ------------------------------------------------------------
async def personal(session: AsyncSession, user_id: str) -> dict[str, Any]:
    """One person's Cowork activity, with the organisation's figures alongside."""
    mine, org = await gather_reads(
        session,
        lambda s: summary(s, f=TaskFilter(users=[user_id])),
        lambda s: _activity_baseline(s, f=TaskFilter()),
    )
    name = await session.scalar(
        select(EntraUser.display_name).where(EntraUser.user_id == user_id)
    )
    first_last = (
        await session.execute(
            select(func.min(Conversation.started_at), func.max(Conversation.started_at)).where(
                Conversation.user_id == user_id
            )
        )
    ).one()
    return {
        "user_id": user_id,
        "name": name or user_id,
        "tasks": mine["tasks"],
        "prompts": mine["prompts"],
        "active_days": mine["active_days"],
        "prompts_per_task": mine["prompts_per_task"],
        "follow_up_pct": mine["follow_up_pct"],
        "median_elapsed_minutes": mine["median_elapsed_minutes"],
        "median_active_minutes": mine["median_active_minutes"],
        "scheduled_tasks": mine["scheduled_tasks"],
        "typed_tasks": mine["typed_tasks"],
        "first_task_at": _iso(first_last[0]),
        "last_task_at": _iso(first_last[1]),
        "org_tasks_per_person": org["tasks_per_person"],
        "org_prompts_per_task": org["prompts_per_task"],
        "org_follow_up_pct": org["follow_up_pct"],
    }


async def people(session: AsyncSession) -> list[dict[str, Any]]:
    """People with Cowork tasks, with directory attributes (person picker)."""
    return await by_person(session, f=TaskFilter(), limit=10_000)


# --- cost and credits ------------------------------------------------------------
def _money(credits: float | None, price: float | None) -> float | None:
    return round(credits * price, 2) if credits is not None and price else None


#: How a billing month was funded, in the order the Cost page lists it, with the
#: words a reader gets. Shown as four rows and **never as one total**: overage is
#: money owed and the other three are not, and non-billable use must never be
#: subtracted from a paid pool (``docs/specs/phase-8-cost-and-value.md`` →
#: *Screens* → *Cost*).
FUNDING_CLASSES: list[tuple[str, str, str]] = [
    ("prepaid", "Prepaid credits", "Drawn from credits bought up front."),
    ("payAsYouGo", "Pay-as-you-go", "Billed as it was used, through Azure."),
    ("overage", "Overage", "Used beyond what was prepaid — owed on top."),
    (
        "nonBillable",
        "Not billed",
        "Use nobody was charged for. Never taken off a paid pool.",
    ),
]

#: Microsoft's two billing methods, in words. An unmeasured third is shown under
#: the name Microsoft gave it rather than mapped onto one of these.
BALANCE_LABELS = {
    "prepaidCredits": "Prepaid credits",
    "payAsYouGo": "Pay-as-you-go",
}

#: The daily report that answers "has Microsoft finished reporting this day?".
_USER_REPORT = "user"

BETA_SOURCE_NOTE = (
    "Credit figures come from Microsoft's Copilot cost management API, which is a preview "
    "release. Microsoft can change it without notice, and what it reports can change with it."
)


async def _credits_source(session: AsyncSession, *, f: TaskFilter) -> dict[str, Any]:
    """Where the credit figures came from, and how current Microsoft says they are.

    Three things a total cannot say and a reader needs. **How the month was
    funded**, as four separate rows. **What Microsoft's own balance is**, carrying
    the watermark *Microsoft* put on it and not the time this product fetched it —
    the balance refreshes less often than the collector runs, so "read 2 minutes
    ago" would be true about the request and a lie about the figure. And **how
    many per-task figures were measured** rather than shared out, because a
    reader who cannot tell those apart cannot tell a measurement from an
    estimate (8c.1, 8c.2).

    Everything here is read from the Graph tables, so an empty answer means
    nothing has been collected — never that nothing was spent.
    """
    month = await session.scalar(select(func.max(CreditFundingMonth.period_month)))
    funding_rows: list[CreditFundingMonth] = []
    if month:
        funding_rows = list(
            (
                await session.execute(
                    select(CreditFundingMonth).where(
                        CreditFundingMonth.period_month == month
                    )
                )
            ).scalars()
        )
    by_class = {row.funding_class: row for row in funding_rows}
    funding: list[dict[str, Any]] = []
    for key, label, detail in FUNDING_CLASSES:
        row = by_class.get(key)
        funding.append({
            "funding_class": key,
            "label": label,
            "detail": detail,
            "credits": _round(row.consumed_quantity, 1) if row else None,
            "unit": row.unit if row else None,
            "reported": row is not None,
            "partial": bool(row.partial) if row else False,
            "note": row.note if row else None,
        })
    known = {key for key, _, _ in FUNDING_CLASSES}
    for row in sorted(funding_rows, key=lambda r: r.funding_class):
        # A funding class Microsoft has started reporting and this product has
        # not seen is shown under the name Microsoft gave it: never folded into
        # one of the four above, and never dropped
        # (``docs/sources/copilot-credits.md`` → *Rule 9*).
        if row.funding_class in known:
            continue
        funding.append({
            "funding_class": row.funding_class,
            "label": row.funding_class,
            "detail": "A funding class this product has not seen before, named as Microsoft named it.",
            "credits": _round(row.consumed_quantity, 1),
            "unit": row.unit,
            "reported": True,
            "partial": bool(row.partial),
            "note": row.note,
        })

    balances = list(
        (
            await session.execute(
                select(CreditBalance).order_by(CreditBalance.billing_method)
            )
        ).scalars()
    )
    balance = [{
        "billing_method": row.billing_method,
        "label": BALANCE_LABELS.get(row.billing_method, row.billing_method),
        "purchased": _round(row.purchased_quantity, 1),
        "consumed": _round(row.consumed_quantity, 1),
        "remaining": _round(row.remaining_quantity, 1),
        "unit": row.unit,
        "as_of": _iso(row.provider_as_of),
        "partial": bool(row.partial),
        "note": row.note,
    } for row in balances]

    through = await session.scalar(
        select(func.max(CreditDayStatus.usage_date)).where(
            CreditDayStatus.report == _USER_REPORT, CreditDayStatus.complete.is_(True)
        )
    )
    failed = await session.scalar(
        select(func.count())
        .select_from(CreditDayStatus)
        .where(CreditDayStatus.error.is_not(None))
    )

    # The per-task figures for *this selection*, split by what they stand on.
    basis_rows = (
        await session.execute(
            _task_query(
                f,
                ConversationCredit.basis,
                func.count(),
                func.sum(ConversationCredit.credits),
                func.min(ConversationCredit.unit),
            )
            # ``_task_query`` already joins the measured table, LEFT; the
            # not-null test is what makes this count the tasks that have a
            # figure, without joining the same table a second time.
            .where(ConversationCredit.conversation_id.is_not(None))
            .group_by(ConversationCredit.basis)
        )
    ).all()
    # Two groups, where there used to be *matched* and *estimated*. Nothing is
    # matched to a billing session any more and nothing claims to be
    # (:mod:`worker.taskcredits`), so the keys that counted matches are gone
    # rather than sent as zero: "0 of 400 matched" reads as a run that tried and
    # failed, and no run tried. What is left is this product's own estimate and
    # the rows written before it stopped storing Copilot's replies, which are
    # still in the table until a day of theirs is rebuilt.
    estimated_tasks = legacy_tasks = 0
    estimated_credits = legacy_credits = 0.0
    unit: str | None = None
    for basis, count, credits, row_unit in basis_rows:
        unit = unit or row_unit
        if basis in HISTORICAL_BASES:
            legacy_tasks += int(count or 0)
            legacy_credits += float(credits or 0)
        else:
            estimated_tasks += int(count or 0)
            estimated_credits += float(credits or 0)

    return {
        "collected": bool(funding_rows or balances or through is not None),
        "note": BETA_SOURCE_NOTE,
        "month": month,
        "funding": funding,
        # Microsoft's own watermark on the funding report, never our fetch time.
        "funding_as_of": _iso(
            max((row.provider_as_of for row in funding_rows if row.provider_as_of), default=None)
        ),
        "balance": balance,
        "balance_as_of": _iso(
            max((row.provider_as_of for row in balances if row.provider_as_of), default=None)
        ),
        "through": _iso(through),
        "failed_reads": int(failed or 0),
        "task_basis": {
            "estimated_tasks": estimated_tasks,
            "estimated_credits": round(estimated_credits, 1),
            # Rows still carrying one of the two old bases. Published under
            # their own name so a screen can say the figure is historical
            # instead of showing it beside today's estimates as though the two
            # were worked out the same way.
            "legacy_tasks": legacy_tasks,
            "legacy_credits": round(legacy_credits, 1),
            "legacy_estimate": bool(legacy_tasks),
            "unit": unit,
        },
    }


def _headroom_payload(h: headroom_mod.Headroom) -> dict[str, Any]:
    """One person's remaining credits, in the shape a screen reads.

    ``estimate`` is sent even though it is always true. Every screen showing one
    of these figures has to say so (8c.7), and a flag the screen reads cannot be
    forgotten the way a convention can.
    """
    return {
        "credits": h.remaining,
        "unit": h.unit,
        "binds": h.binds,
        "estimate": h.estimate,
        "detail": h.detail,
        "period_start": _iso(h.period_start),
        "through": _iso(h.through),
        "notes": list(h.notes),
        "policy": {
            "basis": h.policy.basis,
            "ambiguous": h.policy.ambiguous,
            "detail": h.policy.detail,
        },
        "limbs": [{
            "kind": limb.kind,
            "label": limb.label,
            "limit": limb.limit,
            "used": limb.used,
            "headroom": limb.headroom,
            "unit": limb.unit,
            "as_of": _iso(limb.as_of),
            "inferred": limb.inferred,
            "absent": limb.absent,
            "unreadable": limb.unreadable,
            "detail": limb.detail,
        } for limb in h.limbs],
    }


async def _azure_daily_costs(session: AsyncSession) -> list[AzureDailyCost]:
    """Azure's daily spend, oldest first — the whole table, and no filter on it.

    Separate from :func:`cost_report` only so that the request cache has
    something to memoise; the query is the one that was inline there.
    """
    return list(
        (await session.execute(select(AzureDailyCost).order_by(AzureDailyCost.cost_date))).scalars()
    )


async def cost_report(
    session: AsyncSession, *, f: TaskFilter, with_headroom: bool = True
) -> dict[str, Any]:
    """Copilot Credits and Azure spend, with the per-task figures rolled up.

    The per-task figures come from ``conversation_credits``: Microsoft's own
    billing sessions, shared **equally** across a person's tasks for the day,
    because nothing records which task a session paid for and the figures that
    used to weight the share were read from Copilot's replies
    (:mod:`worker.taskcredits`). Every per-task figure here is therefore an
    estimate, and ``credits_source.task_basis`` says how many rows are still
    carrying an older basis instead.

    **What a scheduled run found is not reported here.** Credits spent on runs
    that came back with nothing was a figure read from the reply, so
    ``empty_run_credits`` is answered *unavailable* rather than as £0 of waste
    (``docs/specs/prompts-only-retention.md``). Azure spend and the export's
    service totals are organisation-wide and aren't sliced by the filters.

    ``with_headroom`` is on for the Cost page, which shows what each person has
    left, and off for the callers that only want this report's totals. Working
    out a remaining figure is cheap per person but not free, and the callers
    below ask for the whole organisation's report to read two numbers off it —
    so on a large tenant leaving it on would make a personal page pay for
    everybody's limits and then throw them away.
    """
    # Three lookups that are the same for every group on a page, memoised for
    # the request: the credit price, the catalogue's label map and each
    # schedule's use case are organisation-wide and none of them is sliced by
    # ``f``. *How you compare* asks for three group reports in one request, so
    # this is three reads instead of nine (issue #93, :mod:`shared.request_cache`).
    price = await request_cache.once("credit_price", lambda: costs_mod.credit_price(session))
    p = price["price"]
    rows = (await session.execute(
        _task_query(
            f, Conversation.conversation_id, Conversation.user_id, Conversation.conversation_date, EntraUser.display_name.label("name"),
            EntraUser.department, ConversationInsight.kind, ConversationInsight.schedule_id,
            ConversationInsight.off_hours, ConversationCredit.credits,
        ).where(ConversationCredit.conversation_id.is_not(None))
    )).all()
    total = sum(r.credits or 0 for r in rows)

    by_person: dict[str, dict[str, Any]] = {}
    by_dept: dict[str, dict[str, Any]] = defaultdict(lambda: {"credits": 0.0, "tasks": 0, "people": set()})
    by_kind: dict[str, float] = defaultdict(float)
    monthly: dict[str, float] = defaultdict(float)
    off_hours = 0.0
    for r in rows:
        c = r.credits or 0
        kind = r.kind or "typed"
        pr = by_person.setdefault(r.user_id, {
            "user_id": r.user_id, "name": r.name or r.user_id, "department": r.department,
            "credits": 0.0, "tasks": 0, "scheduled_credits": 0.0,
        })
        pr["credits"] += c
        pr["tasks"] += 1
        if kind in ("scheduled", "likely_scheduled"):
            pr["scheduled_credits"] += c
        d = by_dept[r.department or "Unknown"]
        d["credits"] += c
        d["tasks"] += 1
        d["people"].add(r.user_id)
        by_kind[kind] += c
        if r.conversation_date is not None:
            monthly[r.conversation_date.strftime("%Y-%m")] += c
        # Off-hours still counts: when a run happened is read from its own
        # timestamp. What it came back with was read from the reply, so there is
        # no "found nothing" total to add up here any more.
        if r.off_hours and kind in ("scheduled", "likely_scheduled"):
            off_hours += c

    people_rows = sorted(
        (
            {
                **x,
                "credits": round(x["credits"], 1),
                "credits_per_task": round(x["credits"] / x["tasks"], 2) if x["tasks"] else None,
                "scheduled_pct": _pct(x["scheduled_credits"], x["credits"]) if x["credits"] else None,
                "cost": _money(x["credits"], p),
            }
            for x in by_person.values()
        ),
        key=lambda x: -x["credits"],
    )
    for x in people_rows:
        x.pop("scheduled_credits", None)

    # What each person has left, asked for the whole table in one go rather than
    # once per person, and an estimate wherever it is shown (8c.4). ``binds``
    # names which of the three limits runs out first: a figure without that
    # sentence means something different depending on the answer.
    left = (
        await headroom_mod.headroom_for_users(
            session, [x["user_id"] for x in people_rows]
        )
        if with_headroom
        else {}
    )
    for x in people_rows:
        head = left.get(x["user_id"])
        binding = next(
            (limb for limb in head.limbs if limb.kind == head.binds), None
        ) if head else None
        x["remaining"] = head.remaining if head else None
        x["remaining_unit"] = head.unit if head else None
        x["binds"] = head.binds if head else None
        x["remaining_inferred"] = bool(binding.inferred) if binding else False

    # Use cases, via the same resolution the catalogue uses.
    labels = await request_cache.once("use_case_label_map", lambda: catalogue_mod.label_map(session))
    sched = await request_cache.once("schedule_use_cases", lambda: opp_mod.schedule_labels(session))
    use = opp_mod.aggregate(await opp_mod.fetch_rows(session, f.conditions()), labels, sched)
    names = {uid: entry.name for uid, entry in (await _use_case_entries(session)).items()}
    use_cases = sorted(
        (
            {
                "use_case_id": uid, "name": names.get(uid, uid), "people": len(u["people"]),
                "tasks": u["costed"], "credits": round(u["credits"], 1),
                "credits_per_month": opp_mod.credits_per_month(u),
                # Credits spent on runs that found nothing: unavailable, because
                # "it found nothing" was read from the reply.
                "empty_credits": None, "cost": _money(u["credits"], p),
            }
            for uid, u in use.items() if u["costed"]
        ),
        key=lambda x: -x["credits"],
    )

    # Schedules ranked by what they cost. The part of that cost which bought
    # nothing is no longer among the figures: ``empty_pct`` comes through as
    # unavailable, and the credits behind it are not published at all rather
    # than as a zero that would read as "none of this was wasted".
    sched_rows = await schedules_list(session, f=f, include_repeated=False)
    schedules = sorted(
        (
            {k: s[k] for k in ("schedule_id", "user_name", "cadence_label", "brief", "runs", "empty_pct",
                               "credits")}
            | {"cost": _money(s["credits"], p)}
            for s in sched_rows if s.get("credits")
        ),
        key=lambda x: -(x["credits"] or 0),
    )[:15]

    # Organisation-wide: Azure spend.
    source = await _credits_source(session, f=f)
    cfg = await session.get(AppConfig, 1)
    # Azure's whole daily spend, which is organisation-wide and never sliced by
    # ``f`` — so three group reports on one page used to be three scans of it.
    costs = await request_cache.once("azure_daily_costs", lambda: _azure_daily_costs(session))
    azure_daily: dict[str, dict[str, float]] = defaultdict(lambda: {"copilot": 0.0, "other": 0.0})
    azure_groups: dict[tuple[str, str], dict[str, Any]] = {}
    azure_monthly: dict[str, dict[str, float]] = defaultdict(lambda: {"copilot": 0.0, "other": 0.0})
    for c in costs:
        is_cp = costs_mod.is_copilot_cost(c, cfg)
        bucket = "copilot" if is_cp else "other"
        azure_daily[_iso(c.cost_date)][bucket] += c.cost or 0
        azure_monthly[c.cost_date.strftime("%Y-%m")][bucket] += c.cost or 0
        g = azure_groups.setdefault((c.resource_group, c.meter_category), {
            "resource_group": c.resource_group or "—", "meter_category": c.meter_category or "—",
            "cost": 0.0, "copilot": is_cp,
        })
        g["cost"] += c.cost or 0

    months = sorted(set(monthly) | set(azure_monthly))
    return {
        "price": price,
        "credits": round(total, 1),
        "cost": _money(total, p),
        "tasks": len(rows),
        "people": len(by_person),
        "credits_per_task": round(total / len(rows), 2) if rows else None,
        "credits_per_person": round(total / len(by_person), 1) if by_person else None,
        # Unavailable, never 0.0: whether a run came back with anything was read
        # from Copilot's reply, and nothing is stored to read it from now.
        "empty_run_credits": None,
        "off_hours_credits": round(off_hours, 1),
        "by_kind": {k: round(v, 1) for k, v in by_kind.items()},
        "people_rows": people_rows,
        "departments": sorted(
            ({"department": k, "credits": round(v["credits"], 1), "tasks": v["tasks"], "people": len(v["people"]),
              "credits_per_person": round(v["credits"] / len(v["people"]), 1) if v["people"] else None,
              "cost": _money(v["credits"], p)}
             for k, v in by_dept.items()),
            key=lambda x: -x["credits"],
        ),
        "use_cases": use_cases[:25],
        "schedules": schedules,
        "monthly": [
            {"month": m, "credits": round(monthly.get(m, 0), 1),
             "azure_copilot": round(azure_monthly[m]["copilot"], 2) if m in azure_monthly else None,
             "azure_other": round(azure_monthly[m]["other"], 2) if m in azure_monthly else None}
            for m in months
        ],
        "credits_source": source,
        "azure": {
            "currency": next((c.currency for c in costs if c.currency), None),
            "from": _iso(costs[0].cost_date) if costs else None,
            "to": _iso(costs[-1].cost_date) if costs else None,
            "copilot_total": round(sum(v["copilot"] for v in azure_daily.values()), 2),
            "other_total": round(sum(v["other"] for v in azure_daily.values()), 2),
            "daily": [{"date": d, "copilot": round(v["copilot"], 2), "other": round(v["other"], 2)}
                      for d, v in sorted(azure_daily.items())],
            "groups": sorted(
                ({**g, "cost": round(g["cost"], 2)} for g in azure_groups.values()),
                key=lambda g: -g["cost"],
            ),
            "configured": bool(cfg and cfg.azure_subscription_ids),
        },
    }


async def personal_costs(session: AsyncSession, user_id: str) -> dict[str, Any]:
    """This person's estimated credits, with the organisation's per person."""
    # Neither report's per-person table is returned from here, so neither needs
    # a remaining figure worked out for it; this page needs exactly one, below.
    mine = await cost_report(session, f=TaskFilter(users=[user_id]), with_headroom=False)
    org = await _credit_baseline(session, f=TaskFilter())
    left = await headroom_mod.headroom_for_user(session, user_id)
    return {
        "remaining": _headroom_payload(left),
        "credits_source": mine["credits_source"],
        "credits": mine["credits"],
        "cost": mine["cost"],
        "tasks": mine["tasks"],
        "credits_per_task": mine["credits_per_task"],
        "org_credits_per_person": org["credits_per_person"],
        "org_credits_per_task": org["credits_per_task"],
        "empty_run_credits": mine["empty_run_credits"],
        "schedules": mine["schedules"],
        "use_cases": mine["use_cases"][:8],
        "price": mine["price"],
    }


# --- use cases, opportunities and patterns -----------------------------------------
_DAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]


def _use_summary(uid: str, u: dict[str, Any], entry: UseCase | None) -> dict[str, Any]:
    """One use case's figures, from the usage sweep in :mod:`worker.opportunities`.

    Three of them are answered *unavailable* and none of them is answered zero:
    how a task turned out, how often a scheduled run found nothing, and what
    those runs cost all came from Copilot's reply, and no reply is stored
    (``docs/specs/prompts-only-retention.md``). The keys stay in the payload so
    a screen can tell *not measured* from a figure of nothing — a use case
    reporting 0% completed would read as a use case that never works.
    """
    runs = u["scheduled_runs"]
    return {
        "use_case_id": uid,
        "name": entry.name if entry else uid,
        "description": entry.description if entry else None,
        "task_type": (entry.task_type if entry else None) or (u["types"].most_common(1)[0][0] if u["types"] else None),
        "business_function": (entry.business_function if entry else None)
        or (u["functions"].most_common(1)[0][0] if u["functions"] else None),
        "people": len(u["people"]),
        "departments": sorted(u["departments"]),
        # Which Copilot apps the use case happens in, commonest first, and how
        # many of its conversations were handed over to Cowork. The page shows
        # both so that "scheduled runs: 0" reads as "nobody delegates this"
        # rather than as a gap in the figures.
        "apps": [k for k, _ in (u.get("apps") or Counter()).most_common(5)],
        "cowork_tasks": u.get("cowork_tasks", 0),
        "tasks": u["tasks"],
        "typed": u["typed"],
        "scheduled_runs": runs,
        "schedules": len(u["schedules"]),
        "empty_run_pct": None,
        "average_score": _mean(u["scores"]),
        "completed_pct": None,
        "sources": [k for k, _ in u["sources"].most_common(5)],
        "destinations": [k for k, _ in u["destinations"].most_common(4)],
        "trend": u["trend"],
        "first_seen": _iso(u["first"]),
        "last_seen": _iso(u["last"]),
        "credits": _round(u["credits"], 1) if u.get("costed") else None,
        "credits_per_month": opp_mod.credits_per_month(u),
        "empty_credits": None,
    }


async def _min_people(session: AsyncSession) -> int:
    cfg = await session.get(AppConfig, 1)
    return (cfg.opportunity_min_people if cfg else None) or 3


async def _use_case_entries(session: AsyncSession) -> dict[str, UseCase]:
    """The use-case catalogue, by id — read once per request.

    Four surfaces turn a use-case id into its name and task type, and a single
    page view asks for the same catalogue repeatedly: *How you compare* builds a
    team board and an organisation board, and each group's cost report needs the
    names too (issue #93).

    Memoised for the request and not for the process, like everything in
    :mod:`shared.request_cache`: an entry renamed or merged in Settings has to
    read correctly on the very next page view, and a process-wide cache would
    show the old name until the container restarted. Outside a request — the
    worker, a test calling this module directly — there is no cache and this is
    the query it always was.
    """
    async def fetch() -> dict[str, UseCase]:
        return {u.use_case_id: u for u in (await session.execute(select(UseCase))).scalars()}

    return await request_cache.once("use_case_entries", fetch)


#: Cache key for the tenant-wide use-case sweep — the one
#: :func:`worker.opportunities.usage` performs when it is given no conditions at
#: all, which is every conversation in the tenant, every app, excluded ones
#: left out. A named constant rather than a string at the call site so that the
#: sweep inside :func:`worker.opportunities.candidate_ids` can be put on the
#: same entry in one line the next time that module is open.
_TENANT_USAGE_KEY = "opportunity_usage:tenant:every-app"


async def _tenant_usage(session: AsyncSession) -> dict[str, dict[str, Any]]:
    """Every use case's usage across the whole tenant, worked out once per request.

    The sweep behind this reads every conversation the organisation has, so two
    of them in one request is the whole tenant read twice.

    Keyed by the population it is over and by nothing else, which is the only
    key that is safe here. The sweeps that are narrowed by the filter bar —
    :func:`use_case_catalogue`, :func:`_shared_use_cases`,
    :func:`_use_case_board` — deliberately do **not** come through this
    function: their key would have to spell out every slicer on the filter, and
    a key that missed one would serve one page's figures to another.

    Nothing mutates the answer. Every caller reads ``people``, ``typed``,
    ``summaries`` and the id lists out of it and copies before sorting or
    slicing, so one shared mapping per request is safe to hand out.
    """
    return await request_cache.once(_TENANT_USAGE_KEY, lambda: opp_mod.usage(session))


async def use_case_catalogue(session: AsyncSession, *, f: TaskFilter) -> dict[str, Any]:
    """Every catalogue entry with its usage in the selection."""
    use = await opp_mod.usage(session, f.conditions())
    entries = await _use_case_entries(session)
    opps = {o.use_case_id: o for o in (await session.execute(select(Opportunity))).scalars()}
    min_people = await _min_people(session)
    # Analysed tasks whose label hasn't been placed in the catalogue yet.
    labels = await catalogue_mod.label_map(session)
    unplaced = {
        catalogue_mod.label_key(l) for l in (await session.execute(
            select(ConversationAnalysis.use_case).where(ConversationAnalysis.status == "ok", ConversationAnalysis.use_case.is_not(None)).distinct()
        )).scalars()
    } - set(labels)
    rows = []
    for uid, u in use.items():
        row = _use_summary(uid, u, entries.get(uid))
        o = opps.get(uid)
        row["candidate"] = row["people"] >= min_people and row["task_type"] != "test_or_demo"
        row["route"] = o.route if o and o.status == "ok" else None
        row["decision"] = o.decision if o else None
        rows.append(row)
    rows.sort(key=lambda r: (-r["people"], -r["tasks"], r["name"]))
    sources = {e.source for e in entries.values()}
    return {
        "min_people": min_people,
        "catalogue": "model" if sources == {"model"} else "fallback" if sources == {"fallback"} else "mixed" if sources else "empty",
        "unplaced_labels": len(unplaced),
        "use_cases": rows,
    }


async def use_case_detail(session: AsyncSession, use_case_id: str, *, f: TaskFilter) -> dict[str, Any] | None:
    """One catalogue entry: its labels, people, weekly use, recent tasks and any opportunity."""
    entry = await session.get(UseCase, use_case_id)
    if entry is None:
        return None
    labels = await catalogue_mod.label_map(session)
    sched = await opp_mod.schedule_labels(session)
    rows = [r for r in await opp_mod.fetch_rows(session, f.conditions())
            if opp_mod.resolve(r, labels, sched) == use_case_id]
    use = opp_mod.aggregate(rows, labels, sched).get(use_case_id)
    names = dict((await session.execute(select(EntraUser.user_id, EntraUser.display_name))).all())
    per_person: dict[str, dict[str, Any]] = {}
    weekly: dict[date, dict[str, Any]] = defaultdict(lambda: {"tasks": 0, "people": set()})
    for r in rows:
        p = per_person.setdefault(r.user_id, {
            "user_id": r.user_id, "name": names.get(r.user_id) or r.user_id,
            "department": r.department, "typed": 0, "scheduled_runs": 0, "last_task_at": None,
        })
        if (r.kind or "typed") in opp_mod.SCHEDULED_KINDS:
            p["scheduled_runs"] += 1
        else:
            p["typed"] += 1
        if r.started_at and (p["last_task_at"] is None or r.started_at > p["last_task_at"]):
            p["last_task_at"] = r.started_at
        if r.conversation_date is not None:
            w = weekly[r.conversation_date - timedelta(days=r.conversation_date.weekday())]
            w["tasks"] += 1
            w["people"].add(r.user_id)
    recent_ids = [r.conversation_id for r in sorted(
        rows, key=lambda r: r.started_at or datetime.min.replace(tzinfo=timezone.utc), reverse=True
    )[:12]]
    recent = (
        await tasks_table(
            session,
            # The ids are already the selection's own rows, so this filter is only
            # here to fetch them — but it still has to match the caller's scope, or
            # a chat conversation listed on a widened page is dropped on the way
            # back out and the panel shows fewer rows than it counted.
            f=TaskFilter(include_excluded=True, cowork_only=f.cowork_only),
            conversation_ids=recent_ids,
        )
        if recent_ids else []
    )
    o = await session.get(Opportunity, use_case_id)
    head = _use_summary(use_case_id, use, entry) if use else {
        "use_case_id": use_case_id, "name": entry.name, "description": entry.description,
        "people": 0, "tasks": 0,
        # An entry nothing in this selection falls under still answers with the
        # app fields, empty: the page reads them unconditionally, and "no apps"
        # is the true answer here rather than a missing one.
        "apps": [], "cowork_tasks": 0,
    }
    return {
        **head,
        "labels": sorted(
            l for l, in (await session.execute(
                select(UseCaseLabel.label).where(UseCaseLabel.use_case_id == use_case_id)
            )).all()
        ),
        "people_list": sorted(
            ({**p, "last_task_at": _iso(p["last_task_at"])} for p in per_person.values()),
            key=lambda p: (-(p["typed"] + p["scheduled_runs"]), p["name"]),
        ),
        "weekly": [
            {"week": _iso(w), "tasks": v["tasks"], "people": len(v["people"])}
            for w, v in sorted(weekly.items())
        ],
        "recent_tasks": recent,
        "opportunity": _opportunity_dict(o) if o else None,
    }


def _opportunity_dict(o: Opportunity) -> dict[str, Any]:
    return {
        "status": o.status,
        "error": o.error if o.status == "failed" else None,
        "analysed_at": _iso(o.analysed_at) if o.status != "pending" else None,
        "model": o.model,
        "route": o.route,
        "route_reason": o.route_reason,
        "alternative_route": o.alternative_route,
        "alternative_reason": o.alternative_reason,
        "headline": o.title,
        "proposal": o.proposal,
        "shared_part": o.shared_part,
        "personal_part": o.personal_part,
        "existing_feature": o.existing_feature,
        "benefit": o.benefit,
        "effort": o.effort,
        "confidence": o.confidence,
        "evidence": o.evidence,
        "decision": o.decision,
        "decision_note": o.decision_note,
        "decided_by": o.decided_by,
        "decided_at": _iso(o.decided_at),
    }


async def opportunities_list(session: AsyncSession, *, include_dismissed: bool = False) -> dict[str, Any]:
    """Use cases worth delivering once, across the whole organisation.

    Candidates are worked out now, from today's usage and threshold; a
    recommendation may be pending until the next assessment. Anything an
    administrator has decided on stays listed even below the threshold.
    """
    min_people = await _min_people(session)
    # One sweep of the tenant, not two.
    #
    # ``candidate_ids`` asked with no threshold answers with the usage of every
    # catalogued, non-demo use case — the worker's own selection rule, which
    # stays in the worker because ``fetch_rows`` exists to keep the candidate
    # set it builds identical to the one this page shows. The threshold is then
    # applied here, which is where ``below_threshold`` is decided anyway.
    #
    # Before this, the threshold went into that call and the rows were swept a
    # second time to get the usage of anything decided below it: the same
    # aggregate over every conversation in the organisation, twice in one
    # request (issue #93). ``tests/test_page_queries.py`` pins the two forms of
    # ``picked`` equal, so a change to that rule fails there rather than
    # quietly listing different use cases here.
    usable, entries = await opp_mod.candidate_ids(session, 0)
    picked = {uid: u for uid, u in usable.items() if len(u["people"]) >= min_people}
    opps = {o.use_case_id: o for o in (await session.execute(select(Opportunity))).scalars()}
    use = None
    decided = [uid for uid, o in opps.items() if o.decision != "open" and uid not in picked and uid in entries]
    # One case still pays for a second sweep: a use case an administrator has
    # decided on whose catalogue entry is classified ``test_or_demo``. The
    # worker's rule leaves those out of ``usable`` altogether, and a decision
    # taken on one still has to be listed with its real figures rather than
    # silently dropped off the page.
    if any(uid not in usable for uid in decided):
        use = await _tenant_usage(session)
    items = []
    for uid in list(picked) + decided:
        u = picked.get(uid) or usable.get(uid) or (use or {}).get(uid)
        if u is None:
            continue
        o = opps.get(uid)
        if o and o.decision == "dismissed" and not include_dismissed:
            continue
        row = _use_summary(uid, u, entries.get(uid))
        row["below_threshold"] = uid not in picked
        row["opportunity"] = _opportunity_dict(o) if o else None
        items.append(row)
    items.sort(key=lambda r: (
        {"planned": 0, "considering": 1, "open": 2, "dismissed": 3}.get(
            (r["opportunity"] or {}).get("decision") or "open", 2),
        -r["people"], -r["tasks"],
    ))
    routes = Counter(
        (r["opportunity"] or {}).get("route") for r in items
        if (r["opportunity"] or {}).get("status") == "ok"
    )
    dismissed = sum(1 for o in opps.values() if o.decision == "dismissed")
    return {
        "min_people": min_people,
        "routes": dict(routes),
        "dismissed": dismissed,
        "items": items,
    }


async def patterns(
    session: AsyncSession, *, f: TaskFilter, trend_min_people: int = 0
) -> dict[str, Any]:
    """When people use Copilot, how departments compare, and which uses are moving.

    Every app since phase 7b (``docs/parity.md`` row 86), so the hour-of-day and
    day-of-week shapes are about Copilot use rather than about handed-over work.

    ``trend_min_people`` drops use cases done by fewer people from the trends
    before they're cut to ten, so a high minimum doesn't leave the lists empty.
    """
    async def when_used(s: AsyncSession) -> list[Any]:
        return (
            await s.execute(
                _task_query(f, ConversationInsight.local_started_at, ConversationInsight.kind, Conversation.user_id, EntraUser.department)
            )
        ).all()

    async def licence_counts(s: AsyncSession) -> dict[str, int]:
        # Licensed people per department, narrowed by the same person slicers as
        # every other licence count (:func:`_people_conditions`). The join is
        # INNER here, unlike :func:`licensed_count`: the row is keyed by the
        # department, so a licence holder with no directory entry has no
        # department to be counted under.
        dq = (
            select(EntraUser.department, func.count(distinct(EntraUser.user_id)))
            .select_from(LicensedUser)
            .join(EntraUser, EntraUser.user_id == LicensedUser.user_id)
        )
        people_conds = _people_conditions(f)
        if people_conds:
            dq = dq.where(and_(*people_conds))
        return {(d or "Unknown"): int(n) for d, n in (await s.execute(dq.group_by(EntraUser.department))).all()}

    # Four questions, none of which needs another's answer, so the page takes
    # the longest rather than the sum of them (:func:`shared.db.gather_reads`,
    # issue #93). None of these four writes, which is what makes it allowed.
    rows, licensed, scores, catalogue = await gather_reads(
        session,
        when_used,
        licence_counts,
        lambda s: _department_scores(s, f=f),
        lambda s: use_case_catalogue(s, f=f),
    )
    cells: dict[tuple[int, int], dict[str, int]] = defaultdict(lambda: {"typed": 0, "scheduled": 0})
    active: dict[str, set[str]] = defaultdict(set)
    tasks_by_dept: Counter = Counter()
    for local, kind, uid, dept in rows:
        key = dept or "Unknown"
        active[key].add(uid)
        tasks_by_dept[key] += 1
        if not local:
            continue
        try:
            when = datetime.strptime(local, "%Y-%m-%d %H:%M")
        except ValueError:
            continue
        cell = cells[(when.weekday(), when.hour)]
        cell["scheduled" if (kind or "typed") in opp_mod.SCHEDULED_KINDS else "typed"] += 1
    heatmap = [
        {"day": d, "day_label": _DAYS[d], "hour": h, **cells.get((d, h), {"typed": 0, "scheduled": 0})}
        for d in range(7) for h in range(24)
    ]

    if not f.cowork_only and await observed_usage.active(session):
        p = observed_usage.prompt_population(f, usage_rules=False)
        department = func.coalesce(p.c.department, "Unknown")
        counts = (await session.execute(select(department,
            func.count(distinct(p.c.conversation_id)), func.count(distinct(p.c.user_id)))
            .group_by(department))).all()
        tasks_by_dept = Counter({d: n for d, n, _ in counts})
        active_counts = {d: n for d, _, n in counts}
    else:
        active_counts = {d: len(users) for d, users in active.items()}
    departments = sorted(
        (
            {
                "department": d,
                "licensed": licensed.get(d, 0),
                "active": active_counts.get(d, 0),
                "adoption_pct": _pct(active_counts.get(d, 0), licensed.get(d, 0)) if licensed.get(d) else None,
                "tasks": tasks_by_dept.get(d, 0),
                "average_score": scores.get(d),
            }
            for d in set(licensed) | set(active_counts)
        ),
        key=lambda x: (-(x["licensed"] or 0), -x["active"], x["department"]),
    )

    moving = {
        t: [
            {k: r[k] for k in ("use_case_id", "name", "people", "tasks", "first_seen", "last_seen")}
            for r in catalogue["use_cases"]
            if r["trend"] == t and (r.get("people") or 0) >= trend_min_people
        ][:10]
        for t in ("new", "growing", "declining")
    }
    return {"heatmap": heatmap, "departments": departments, "trends": moving}


async def _shared_use_cases(session: AsyncSession, user_id: str) -> list[dict[str, Any]]:
    """This person's use cases, with how many others across the organisation do
    the same. Counts only — never who.

    The two halves are pinned to the **same** population as each other, which
    was always the real reason they were spelled out rather than left to a
    default: ``my_tasks`` and ``others`` sit on one line on screen, so widening
    one half alone would put two populations side by side and read as though
    nobody else does what you do. That population is every Copilot app since
    phase 7c, in step with the rest of *Your coaching* — somebody whose use case
    is a question they type into Copilot Chat has colleagues doing the same, and
    a Cowork-only count said they had none.
    """
    org = await opp_mod.usage(session, TaskFilter(cowork_only=False).conditions())
    mine = await opp_mod.usage(
        session, TaskFilter(users=[user_id], cowork_only=False).conditions()
    )
    entries = await _use_case_entries(session)
    opps = {o.use_case_id: o for o in (await session.execute(select(Opportunity))).scalars()}
    out = []
    for uid, u in mine.items():
        others = len(org.get(uid, {}).get("people", set()) - {user_id})
        o = opps.get(uid)
        entry = entries.get(uid)
        if entry is None or entry.task_type == "test_or_demo":
            continue
        out.append({
            "use_case_id": uid,
            "name": entry.name,
            "my_tasks": u["typed"],
            "my_runs": u["scheduled_runs"],
            "others": others,
            # Only something the organisation has chosen to pursue is shown.
            "planned": bool(o and o.decision in ("considering", "planned") and o.status == "ok"),
            "route": o.route if o and o.decision in ("considering", "planned") and o.status == "ok" else None,
            "headline": o.title if o and o.decision in ("considering", "planned") and o.status == "ok" else None,
        })
    out.sort(key=lambda x: (-x["others"], -(x["my_tasks"] + x["my_runs"]), x["name"]))
    return out


# --- you, your team and your organisation ------------------------------------------
# A team series is only shown when the team holds at least the minimum group
# size in people besides the viewer, and the same floor applies to the
# organisation: below it, the group's average plus the viewer's own figure gives
# an individual away. The suite-wide rule
# (docs/specs/comparisons-and-timelines.md in the siblings).
#
# The number is an administrator setting rather than a constant, because
# organisations draw that line differently (issue #19,
# docs/specs/access-model.md). It is read once per request and threaded through,
# never re-read per row.
async def min_group_size(session: AsyncSession) -> int:
    """The smallest group we'll report on (Settings, five by default)."""
    cfg = await session.get(AppConfig, 1)
    return (cfg.min_group_size if cfg else None) or 5


#: Has this directory user any Copilot conversation at all, in any app?
#:
#: Asked of the database about each candidate rather than answered in Python
#: from every id in ``conversations``: the set of active people is the whole
#: tenant, so building it cost a distinct scan of 650,000 rows and 25,000 ids in
#: memory to decide a question about the dozen people in somebody's department
#: (issue #93). An EXISTS stops at the first conversation per person and uses
#: ``ix_conversations_user_id``.
#:
#: Correlated by hand for safety. ``conversations`` is not in the FROM of the
#: queries below — they select from ``entra_users`` — so nothing would
#: auto-correlate away, but the explicit call is what keeps that true if a
#: caller ever joins the two.
#:
#: Used by :func:`_team_of` below and by :func:`filter_options` above it, which
#: asks the same question of the whole directory to fill the filter bar. Defined
#: here, where the reasoning is, rather than copied to both.
_HAS_ANY_CONVERSATION = (
    select(Conversation.conversation_id)
    .where(Conversation.user_id == EntraUser.user_id)
    .correlate(EntraUser)
    .exists()
)


async def _team_of(
    session: AsyncSession, user_id: str, *, min_peers: int
) -> tuple[list[str], str | None, str]:
    """The viewer's team — their department, falling back to people who share
    their manager — counting people with any Copilot conversation. Returns the
    peers (excluding the viewer), a label, and why it is or isn't shown.

    Counting Cowork alone was right while the comparison was a comparison of
    delegation. Since phase 7c it compares prompt quality across every Copilot
    app, so somebody who only ever uses Copilot Chat genuinely belongs in the
    group: their prompts are judged on the same scale, they appear on the same
    coaching pages, and leaving them out would both understate the team and hold
    back an average that is in fact safe to show.
    """
    me = await session.get(EntraUser, user_id)
    # People with any Copilot conversation, tested per candidate by
    # :data:`_HAS_ANY_CONVERSATION`. This count sets the disclosure floor for the
    # comparison, so it has to be the population the comparison is actually over
    # — no narrower, or a group would be withheld from a reader when there are
    # plenty of people in it, and no wider, because somebody with a licence and
    # nothing recorded contributes no figure to average.
    dept = ((me.department if me else None) or "").strip()
    peers: list[str] = []
    label: str | None = None
    known = False
    if dept:
        known = True
        peers = list((await session.execute(
            select(EntraUser.user_id).where(
                EntraUser.department == dept,
                EntraUser.user_id != user_id,
                _HAS_ANY_CONVERSATION,
            )
        )).scalars())
        label = dept
    if len(peers) < min_peers and me is not None and me.manager_id:
        known = True
        mgr = list((await session.execute(
            select(EntraUser.user_id).where(
                EntraUser.manager_id == me.manager_id,
                EntraUser.user_id != user_id,
                _HAS_ANY_CONVERSATION,
            )
        )).scalars())
        if len(mgr) > len(peers):
            peers = mgr
            name = await session.scalar(select(EntraUser.display_name).where(EntraUser.user_id == me.manager_id))
            label = f"{name}'s team" if name else "your manager's team"
    state = "shown" if len(peers) >= min_peers else ("too_small" if known else "unknown")
    return peers, label, state


def _group_figures(analysis: dict[str, Any], costs: dict[str, Any], summ: dict[str, Any]) -> dict[str, Any]:
    """One group's row on *How you compare*, from three reports it is handed.

    The three are not all over the same population, and that is the point of
    taking them as arguments rather than running them here: since phase 7c the
    analysis is every Copilot app, because prompt quality is a question about
    every app, while the credits and the task count come from Cowork reports
    because a credit is charged to a handed-over task and nothing else charges
    one. ``completed_pct`` arrives from the analysis but is a Cowork answer
    inside it (:func:`analysis_report`), so it stays comparable between groups
    however much chat each group's people did. The caller is
    :func:`personal_comparison`, which spells both filters out.
    """
    return {
        "average_score": analysis["average_score"],
        "completed_pct": analysis["completed_pct"],
        "levers": {lv["lever"]: lv["average"] for lv in analysis["levers"]},
        "tasks_per_person": summ.get("tasks_per_person"),
        "credits_per_task": costs["credits_per_task"],
    }


async def _use_case_board(
    session: AsyncSession, people: list[str] | None, user_id: str, limit: int = 8
) -> list[dict[str, Any]]:
    """The top use cases for a group, by how many people do them, with whether
    the viewer does too. Counts only. ``people`` None means the organisation.

    Both branches are pinned to the **same** population as each other, which is
    the reason the filter is spelled out rather than left to a default: the team
    board and the organisation board are shown together on *How you compare*, so
    a board counting one population beside a board counting another would invite
    a reader to compare two numbers that are not comparable. That population is
    every Copilot app since phase 7c, matching the figures beside it and
    :func:`_shared_use_cases` on the page below.
    """
    conds = (
        TaskFilter(users=people, cowork_only=False).conditions()
        if people is not None
        else TaskFilter(cowork_only=False).conditions()
    )
    use = await opp_mod.usage(session, conds)
    entries = await _use_case_entries(session)
    rows = []
    for uid, u in use.items():
        entry = entries.get(uid)
        if entry is None or entry.task_type == "test_or_demo":
            continue
        rows.append({
            "use_case_id": uid,
            "name": entry.name,
            "people": len(u["people"]),
            "tasks": u["tasks"],
            "you": user_id in u["people"],
        })
    rows.sort(key=lambda x: (-x["people"], -x["tasks"], x["name"]))
    return rows[:limit]


async def personal_comparison(session: AsyncSession, user_id: str) -> dict[str, Any]:
    """You, your team and your organisation on the same measures, plus what each
    group uses every Copilot app for. Aggregates only, and each group is withheld
    below the disclosure floor rather than shown from a handful of people.

    The two populations here — the team and the organisation — are every Copilot
    app since phase 7c, and so are the use-case boards. The comparison is a
    comparison of prompt quality now, which is a question about every app, so a
    colleague who only uses Copilot Chat is somebody the viewer is genuinely
    being compared with rather than a stranger padding the count.

    Each group's **figures** are a mixture, spelled out in :func:`figures`
    below and in :func:`_group_figures`: the brief score and the levers count
    every app, so that one person's score reads the same here as it does in the
    coaching above it, while ``credits_per_task`` and ``tasks_per_person`` stay
    Cowork figures because a credit is charged to a handed-over task and nothing
    else charges one. Which row is which is a distinction the page has to draw
    in words (``frontend/src/components/Comparison.tsx``), because nothing in
    the numbers themselves says so."""
    floor = await min_group_size(session)
    peers, team_label, team_state = await _team_of(session, user_id, min_peers=floor)
    # How many people besides the viewer have any Copilot conversation, like the
    # team count in :func:`_team_of` and for the same reason: this is a
    # comparison across every app, so somebody who has only used Copilot Chat is
    # a colleague the viewer is genuinely being compared with and does help the
    # organisation clear the disclosure floor.
    #
    # Counted by the database, and the ids are never fetched. The organisation
    # group is expressed below as "everybody except me"
    # (``TaskFilter.exclude_users``) rather than as a list of everybody else's
    # ids: on the 25,000-person run that list was a 25,000-parameter ``IN``
    # clause on three queries per group report, and this page is the slowest in
    # the product because of it (issue #93).
    org_peers = int(await session.scalar(
        select(func.count(distinct(Conversation.user_id))).where(
            Conversation.user_id != user_id
        )
    ) or 0)
    org_state = "shown" if org_peers >= floor else "too_small"

    async def figures(
        own: AsyncSession,
        users: list[str] | None = None, *, without: list[str] | None = None
    ) -> dict[str, Any]:
        # Two filters over the same group, because the rows on this page are not
        # all answers to the same kind of question. The brief score and the
        # levers are prompt quality, which is now every Copilot app: anything
        # narrower and the one score on *Your coaching* would disagree with the
        # one on *How you compare* directly below it, on the same screen, for
        # the same person. Credits per task and tasks per person are about work
        # somebody handed over, so they stay Cowork — the credit pot is scaled
        # to the Cowork service total before it is shared out, and a wider
        # denominator would thin every group's figure by however much chat its
        # people did.
        #
        # ``users`` picks a group by naming it; ``without`` picks one by naming
        # who is left out, which is how the organisation group is asked for.
        # Both filters below carry whichever was given, so the two rows of a
        # group are always over the same people.
        quality = TaskFilter(users=users or [], exclude_users=without or [], cowork_only=False)
        cowork = TaskFilter(users=users or [], exclude_users=without or [])
        return _group_figures(
            await _quality_baseline(own, f=quality),
            await _credit_baseline(own, f=cowork),
            await _activity_baseline(own, f=cowork),
        )

    async def team_figures(own):
        return await figures(own, peers) if team_state == "shown" else None

    async def org_figures(own):
        return await figures(own, without=[user_id]) if org_state == "shown" else None

    async def team_board(own):
        return await _use_case_board(own, peers + [user_id], user_id) if team_state == "shown" else []

    async def org_board(own):
        return await _use_case_board(own, None, user_id) if org_state == "shown" else []

    # Peers only, and every result fully consumed before its own session closes.
    # The two boards share read-only catalogue entries through request_cache.
    mine, team, org, team_use_cases, org_use_cases = await gather_reads(
        session, lambda own: figures(own, [user_id]),
        team_figures, org_figures, team_board, org_board,
    )
    return {
        "mine": mine,
        "team": team,
        "team_label": team_label if team_state == "shown" else (team_label if team_state == "too_small" else None),
        "team_state": team_state,
        "team_peers": len(peers),
        "organisation": org,
        "organisation_state": org_state,
        "org_peers": org_peers,
        "min_team_peers": floor,
        "team_use_cases": team_use_cases,
        "org_use_cases": org_use_cases,
    }


async def freshness(session: AsyncSession) -> dict[str, Any]:
    # Cowork only (``COWORK_ONLY``), and staying that way. The About page labels
    # these "Cowork tasks" and dates them "earliest task", so what it says has to
    # be true of the Cowork figures it sits beside. How much the collection holds
    # across all the apps is the administrator's own page
    # (``api.routers.admin.overview``), which counts every app on purpose — phase
    # 7a widened that one, and the two now answer different questions rather than
    # the same question twice.
    _cowork_tasks = select(Conversation.conversation_id).where(COWORK_ONLY).scalar_subquery()
    tasks = await session.scalar(
        select(func.count()).select_from(Conversation).where(COWORK_ONLY)
    ) or 0
    messages = (
        await session.scalar(
            select(func.count())
            .select_from(Message)
            .where(Message.conversation_id.in_(_cowork_tasks))
        )
        or 0
    )
    prompts = (
        await session.scalar(
            select(func.count())
            .select_from(Message)
            .where(Message.kind == "prompt", Message.conversation_id.in_(_cowork_tasks))
        )
        or 0
    )
    users = (
        await session.scalar(
            select(func.count(distinct(Conversation.user_id))).where(COWORK_ONLY)
        )
        or 0
    )
    earliest = await session.scalar(select(func.min(Conversation.conversation_date)).where(COWORK_ONLY))
    latest = await session.scalar(select(func.max(Conversation.conversation_date)).where(COWORK_ONLY))
    last_run = await session.scalar(
        select(JobRun).order_by(JobRun.started_at.desc()).limit(1)
    )
    return {
        "tasks": int(tasks),
        "messages": int(messages),
        "prompts": int(prompts),
        "users": int(users),
        "earliest": _iso(earliest),
        "latest": _iso(latest),
        "last_run_at": _iso(last_run.started_at) if last_run else None,
        "last_run_status": (
            JOB_STATUS_STATE.get(last_run.status, last_run.status) if last_run else None
        ),
    }


# --- suggested prompt for a use case --------------------------------------------------
_PROMPT_CACHE: dict[tuple[str, int], dict[str, Any]] = {}

_PROMPT_SCHEMA = {
    "type": "object",
    "additionalProperties": False,
    "required": ["prompt", "tips"],
    "properties": {
        "prompt": {"type": "string"},
        "tips": {"type": "array", "items": {"type": "string"}},
    },
}

_PROMPT_SYSTEM = (
    "You write reusable briefs for Microsoft Copilot Cowork, an agent that carries out "
    "multi-step work across email, Teams, files and calendar. From several people's briefs "
    "and task summaries for the same kind of work, write ONE brief anyone could reuse. "
    "Cover the seven levers of a good delegation: goal, context, sources, expectation, "
    "deliverable, guardrails and done criteria. Use [square-bracket placeholders] for anything "
    "person-specific. Never include names, email addresses, clients, projects, dates or any "
    "other detail from the examples — generalise them. Keep it under 180 words, in plain "
    "second person. Also give up to three short tips for adapting it. "
    + NO_IDENTIFIERS
)


async def suggested_prompt(session: AsyncSession, use_case_id: str) -> dict[str, Any] | None:
    """One amalgamated, de-identified brief for a use case, written by Azure
    OpenAI from the best briefs people have given it. Cached per use case until
    its task count changes. None when the use case is unknown.

    Every app, by taking :func:`worker.opportunities.fetch_rows`' default — it has
    to match the widened Use cases page that offers the button, or a use case
    whose activity is all Copilot Chat would be listed and then answer nothing.
    """
    entry = await session.get(UseCase, use_case_id)
    if entry is None:
        return None
    u = (await _tenant_usage(session)).get(use_case_id)
    if not u:
        return None
    key = (use_case_id, len(u["conversation_ids"]))
    if key in _PROMPT_CACHE:
        return _PROMPT_CACHE[key]
    # Typed briefs first (they score), then the improved brief for any scheduled run.
    # ``typed_ids`` holds ``(started_at, user_id, conversation_id)`` triples rather than bare
    # ids (``worker/opportunities.py``), so take the id out of each one: passing the
    # triples straight into ``in_()`` bound tuples as parameters and answered 500.
    typed = [
        tid
        for _started, _uid, tid in sorted(
            u.get("typed_ids") or [], key=lambda x: (x[0] is None, x[0])
        )
    ]
    ids = list(dict.fromkeys(typed + list(u["conversation_ids"])))[:1000]
    briefs = (
        await session.execute(
            select(ConversationAnalysis.better_prompt)
            .where(ConversationAnalysis.conversation_id.in_(ids), ConversationAnalysis.better_prompt.is_not(None),
                   ConversationAnalysis.legacy_basis.is_(None))
            .order_by(ConversationAnalysis.delegation_score.desc().nulls_last())
            .limit(8)
        )
    ).scalars().all()
    from worker import aoai

    cfg = await session.get(AppConfig, 1)
    try:
        provider = aoai.build_provider(cfg)
    except Exception as exc:  # noqa: BLE001
        raise RuntimeError("Azure OpenAI isn't configured, so a prompt can't be suggested.") from exc
    examples = "\n\n".join(f"Brief {i + 1}:\n{b[:1200]}" for i, b in enumerate(briefs))
    safe_summaries = (await session.scalars(select(ConversationAnalysis.summary).where(
        ConversationAnalysis.conversation_id.in_(ids), ConversationAnalysis.legacy_basis.is_(None),
        ConversationAnalysis.summary.is_not(None)).limit(6))).all()
    summaries = "\n".join(f"- {text}" for text in safe_summaries)
    user = (
        f"Use case: {entry.name}\n\n"
        f"Prompt-only analysis examples:\n{summaries or '(none)'}\n\n"
        f"Example briefs:\n{examples or '(none — write from the use case alone)'}"
    )
    result = await provider.complete_json(
        system=_PROMPT_SYSTEM, user=user, schema=_PROMPT_SCHEMA, schema_name="suggested_prompt"
    )
    out = {
        "use_case_id": use_case_id,
        "name": entry.name,
        "prompt": str(result.get("prompt") or "").strip(),
        "tips": [str(t) for t in (result.get("tips") or [])][:3],
        "people": len(u["people"]),
        "based_on": len(briefs),
    }
    _PROMPT_CACHE[key] = out
    return out


# --------------------------------------------------------------------------- #
# Executive pages: totals and trends for senior leaders, with nobody named.
#
# Everything here is built from the organisation reports above and then cut
# back: no names, prompts, answers, coaching or schedules; departments smaller
# than the configured minimum group size folded together; scores only where
# enough people are behind them; use cases only when at least the executive
# use-case minimum (Settings, five by default) do them. The person,
# department, manager and country slicers are ignored, so a filter can't narrow
# a total down to one person.
# --------------------------------------------------------------------------- #
SMALLER_DEPARTMENTS = "Smaller departments"


async def exec_use_case_min(session: AsyncSession) -> int:
    """How many people must do a use case before an executive page names it."""
    cfg = await session.get(AppConfig, 1)
    return (cfg.exec_use_case_min_people if cfg else None) or 5


def exec_filter(f: TaskFilter) -> TaskFilter:
    """The slicers an executive page honours: dates, task type, test activity.

    Person slicers are dropped on purpose — an executive page reports on the
    organisation, not on a selection of people. The app slicer goes with them, and
    the default ``cowork_only=True`` is kept deliberately: the executive pages are
    about hours given back and credits spent, which only a handed-over task has
    (``docs/parity.md``, the executive rows). Widening them would change what the
    headline hours mean, which is a decision for its own phase.
    """
    return TaskFilter(
        date_from=f.date_from,
        date_to=f.date_to,
        kinds=list(f.kinds),
        include_excluded=f.include_excluded,
    )


def _fold_small(
    rows: list[dict[str, Any]], *, size_key: str, sum_keys: tuple[str, ...], min_group: int
) -> tuple[list[dict[str, Any]], dict[str, Any] | None]:
    """Keep departments of at least ``min_group`` people; total the rest.

    The figure is passed in rather than read here: this runs over every
    department row, and the setting is one read per request.
    """
    kept = [r for r in rows if (r.get(size_key) or 0) >= min_group and r["department"] != "Unknown"]
    small = [r for r in rows if r not in kept]
    if not small:
        return kept, None
    folded: dict[str, Any] = {"department": SMALLER_DEPARTMENTS, "departments": len(small)}
    for k in sum_keys:
        folded[k] = round(sum(r.get(k) or 0 for r in small), 2)
    return kept, folded


async def exec_adoption(session: AsyncSession, *, f: TaskFilter) -> dict[str, Any]:
    """Who is using Cowork, over time and by department."""
    uc_min = await exec_use_case_min(session)
    min_group = await min_group_size(session)
    rows = (
        await session.execute(_task_query(f, Conversation.conversation_date, Conversation.user_id, ConversationInsight.kind))
    ).all()
    weeks: dict[date, dict[str, Any]] = defaultdict(lambda: {"people": set(), "typed": 0, "scheduled": 0})
    for d, uid, kind in rows:
        if d is None:
            continue
        w = weeks[d - timedelta(days=d.weekday())]
        w["people"].add(uid)
        w["scheduled" if (kind or "typed") in opp_mod.SCHEDULED_KINDS else "typed"] += 1
    # Through the same helper as every other licence count. An executive page's
    # filter has already had the person slicers stripped (:func:`exec_filter`),
    # so today this is the whole tenant's licence count either way — but that is
    # a fact about the caller, not about this figure, and a number that is only
    # right because of what somebody else did is one refactor from being wrong.
    licensed = await licensed_count(session, f)
    weekly = [
        {
            "week": wk.isoformat(),
            "people": len(v["people"]),
            "typed": v["typed"],
            "scheduled": v["scheduled"],
            "adoption_pct": _pct(len(v["people"]), licensed) if licensed else None,
        }
        for wk, v in sorted(weeks.items())
    ]

    pat = await patterns(session, f=f, trend_min_people=uc_min)
    depts = [
        {
            "department": d["department"],
            "licensed": d["licensed"],
            "active": d["active"],
            "tasks": d["tasks"],
            "adoption_pct": d["adoption_pct"],
            # An average of fewer than the minimum group size people's scores
            # says too much about each of them.
            "average_score": d["average_score"] if d["active"] >= min_group else None,
        }
        for d in pat["departments"]
    ]
    kept, folded = _fold_small(
        depts, size_key="licensed", sum_keys=("licensed", "active", "tasks"), min_group=min_group
    )
    if folded:
        folded["adoption_pct"] = _pct(folded["active"], folded["licensed"]) if folded["licensed"] else None
        folded["average_score"] = None
        kept.append(folded)

    trends = {
        t: [{k: r[k] for k in ("name", "people", "tasks")} for r in items]
        for t, items in pat["trends"].items()
    }
    return {
        "licensed_users": int(licensed),
        "weekly": weekly,
        "departments": kept,
        "trends": trends,
        "min_group": min_group,
        "use_case_min_people": uc_min,
    }


async def exec_costs(session: AsyncSession, *, f: TaskFilter) -> dict[str, Any]:
    """What Cowork costs, by month, department and use case. Nobody named."""
    r = await cost_report(session, f=f, with_headroom=False)
    uc_min = await exec_use_case_min(session)
    min_group = await min_group_size(session)
    depts, folded = _fold_small(
        r["departments"], size_key="people", sum_keys=("credits", "tasks", "people", "cost"),
        min_group=min_group,
    )
    if folded:
        folded["credits_per_person"] = (
            round(folded["credits"] / folded["people"], 1) if folded["people"] else None
        )
        depts.append(folded)
    azure = {k: v for k, v in r["azure"].items() if k != "daily"}
    return {
        **{k: r[k] for k in (
            "price", "credits", "cost", "tasks", "people", "credits_per_task", "credits_per_person",
            "empty_run_credits", "off_hours_credits", "by_kind", "monthly",
        )},
        "departments": depts,
        "use_cases": [
            {k: u[k] for k in ("name", "people", "tasks", "credits", "cost", "credits_per_month")}
            for u in r["use_cases"] if (u.get("people") or 0) >= uc_min
        ],
        "azure": azure,
        "min_group": min_group,
        "use_case_min_people": uc_min,
    }


async def breakdown(session: AsyncSession, *, f: TaskFilter, anonymous: bool) -> dict[str, Any]:
    """How Cowork use splits up: for the Overview's charts.

    Conversation types, kinds of work, business functions, the seven levers,
    the busiest use cases and departments, with tasks and estimated credits.
    ``outcomes`` is answered null: how a task turned out was read from Copilot's
    reply, and no reply is stored.
    ``anonymous`` is the executive cut: no people list, departments under the
    configured minimum group size folded together, use cases only when at least
    the executive use-case minimum of people do them.
    """
    uc_min = await exec_use_case_min(session) if anonymous else 0
    # Read even on the named cut, which does no folding: ``min_group`` is in the
    # response either way, and the figure the client shows must be the real one.
    min_group = await min_group_size(session)
    rows = (
        await session.execute(
            _task_query(
                f, Conversation.user_id, EntraUser.display_name, EntraUser.department,
                ConversationInsight.kind, ConversationCredit.credits,
            )
        )
    ).all()
    kinds: Counter = Counter()
    depts: dict[str, dict[str, Any]] = defaultdict(lambda: {"tasks": 0, "people": set(), "credits": 0.0})
    people: dict[str, dict[str, Any]] = {}
    for uid, name, dept, kind, credits in rows:
        kinds[kind or "typed"] += 1
        d = depts[dept or "Unknown"]
        d["tasks"] += 1
        d["people"].add(uid)
        d["credits"] += credits or 0
        if not anonymous:
            pr = people.setdefault(uid, {"user_id": uid, "name": name or uid, "department": dept, "tasks": 0, "credits": 0.0})
            pr["tasks"] += 1
            pr["credits"] += credits or 0
    has_credits = any(c for *_, c in rows)

    dept_rows = [
        {"department": k, "tasks": v["tasks"], "people": len(v["people"]), "credits": round(v["credits"], 1)}
        for k, v in depts.items()
    ]
    if anonymous:
        dept_rows, folded = _fold_small(
            dept_rows, size_key="people", sum_keys=("tasks", "people", "credits"), min_group=min_group
        )
        if folded:
            dept_rows.append(folded)
    dept_rows.sort(key=lambda x: -x["tasks"])

    report = await analysis_report(session, f=f)
    use_cases = [
        {"name": u["use_case"], "tasks": u["tasks"], "people": u["people"]}
        for u in report.get("use_cases", [])
        if (u.get("people") or 0) >= uc_min
    ]
    use_cases.sort(key=lambda x: -(x["tasks"] or 0))

    def slim(tallies: list[dict[str, Any]]) -> list[dict[str, Any]]:
        return [{"key": t["key"], "tasks": t["tasks"]} for t in tallies]

    out: dict[str, Any] = {
        "kinds": [{"key": k, "tasks": n} for k, n in kinds.most_common()],
        # Null, not an empty chart: how a task turned out was read from
        # Copilot's reply (:func:`analysis_report`). A chart with no bars in it
        # says the work came to nothing, which is a claim nobody is in a
        # position to make.
        "outcomes": None,
        "task_types": slim(report["task_types"]),
        "business_functions": slim(report["business_functions"]),
        "levers": [{"lever": lv["lever"], "average": lv["average"]} for lv in report["levers"]],
        "scored": report["scored"],
        "use_cases": use_cases[:8],
        "departments": dept_rows,
        "has_credits": has_credits,
        "min_group": min_group,
    }
    if anonymous:
        out["use_case_min_people"] = uc_min
    if not anonymous:
        top = sorted(people.values(), key=lambda x: -x["tasks"])
        for x in top:
            x["credits"] = round(x["credits"], 1)
        out["people"] = top[:25]
    return out
