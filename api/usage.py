"""Usage figures across every Microsoft Copilot app.

These pages count **every** Copilot app, with Cowork as one app among them,
because that is the only way a question like "which Copilot do people actually
use" has an answer (``docs/consolidation.md``, the page map). They have never
been able to carry the Cowork clause, which is why they have their own filter
rather than sharing :class:`api.metrics.TaskFilter`.

Since phase 7b that filter can be widened too, so the two are no longer
"Cowork's filter and the other one". The difference that remains is the
*default*: :class:`AppFilter` is every app and cannot be narrowed to Cowork
alone except by choosing Cowork in the app slicer, while
:class:`api.metrics.TaskFilter` is Cowork unless a route asks for every app.
Everything else — dates, person, department, manager, country, task type, test
activity, and the app slicer itself — is the same on both.

Nothing in here reads a prompt's wording, so none of it goes through
:mod:`api.redact`: the rows are counts, app names and directory attributes.
"""
from __future__ import annotations

import csv
import io
from collections.abc import Iterable, Iterator, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from typing import Any, Literal

from sqlalchemy import Text, and_, case, cast, distinct, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

# Shared with the Cowork metrics on purpose: the small helpers and the
# disclosure floor must behave identically on both sides, and a second copy of
# "what counts as a small department" is a second thing to get wrong.
from api.metrics import (
    _clean,
    _fold_small,
    _iso,
    _pct,
    _people_conditions,
    _round,
    licensed_count,
    min_group_size,
)
from api.collection_coverage import monthly_coverage
from shared.copilot_apps import report_app_name, surface_name
from shared.db import gather_reads
from shared.models import (
    APP_LABEL,
    UNKNOWN_APP,
    Conversation,
    ConversationInsight,
    EntraUser,
    LicensedUser,
    Message,
)

#: ``2026-11`` from a conversation's UTC day. Done in SQL rather than Python so
#: the distinct count of people in a month is the database's job: rolled up from
#: day rows, "people" would count the same person once per day.
#: ``CAST(date AS TEXT)`` is ISO in both SQLite and PostgreSQL.
MONTH = func.substr(cast(Conversation.conversation_date, Text), 1, 7)

#: Who wrote the prompt, and which department the person is in: the two rollups
#: on these pages that fold a missing value into a word.
#:
#: Each is **one expression object**, selected and grouped by the same name,
#: because PostgreSQL matches ``GROUP BY`` to the select list by expression and a
#: second ``func.coalesce`` built from the same arguments is not the same
#: expression — it carries its own bind parameter. Grouping by a rebuilt copy
#: fails with *column must appear in the GROUP BY clause*. SQLite accepts it
#: happily, which is why the test suite never saw it and the scale run against a
#: real PostgreSQL did, on the Usage page, in one request.
PROMPT_ORIGIN = func.coalesce(Message.prompt_origin, "typed")
DEPARTMENT = func.coalesce(EntraUser.department, "Unknown")

#: How busy each person was, in bands. The lowest band is people who hold a
#: licence and used nothing at all, which is the band the Laggards page is for
#: and the one an engagement chart without it quietly hides.
NONE_BUCKET = "None"
BUCKETS: tuple[tuple[int, int | None, str], ...] = (
    (1, 4, "1–4"),
    (5, 9, "5–9"),
    (10, 19, "10–19"),
    (20, 49, "20–49"),
    (50, None, "50 or more"),
)


@dataclass
class AppFilter:
    """The Usage pages' slicers. Every Copilot app, never just Cowork.

    ``kinds`` (Cowork's typed-or-scheduled task type) comes from
    ``conversation_insights``, which only Cowork conversations have, so it is
    applied through a ``coalesce`` to ``typed``: choosing "typed" keeps every
    other app's conversations, and choosing "scheduled" narrows to Cowork's
    scheduled runs, which are the only scheduled runs there are.
    """

    date_from: date | None = None
    date_to: date | None = None
    users: list[str] = field(default_factory=list)
    # Carried so that this filter and :class:`api.metrics.TaskFilter` stay the
    # twins the module docstring says they are, and so the shared
    # :func:`api.metrics._people_conditions` can narrow a licence count the same
    # way on both sides. No Usage page sets it: only *How you compare* asks for
    # "everybody except me" (``api.metrics.TaskFilter.exclude_users``).
    exclude_users: list[str] = field(default_factory=list)
    departments: list[str] = field(default_factory=list)
    managers: list[str] = field(default_factory=list)
    countries: list[str] = field(default_factory=list)
    kinds: list[str] = field(default_factory=list)
    apps: list[str] = field(default_factory=list)
    offices: list[str] = field(default_factory=list)
    chat_types: list[str] = field(default_factory=list)
    include_excluded: bool = False

    def conditions(self) -> list[Any]:
        conds: list[Any] = []
        if not self.include_excluded:
            # Same NULL-or-false population, visible to the planner rather
            # than hidden behind coalesce (measured on issue #93).
            conds.append(or_(ConversationInsight.excluded.is_(None), ConversationInsight.excluded.is_(False)))
        if _clean(self.kinds):
            conds.append(
                func.coalesce(ConversationInsight.kind, "typed").in_(_clean(self.kinds))
            )
        if _clean(self.apps):
            from api.observed_usage import prompt_population
            p = prompt_population(self, usage_rules=False, anonymous=True)
            matching = select(p.c.prompt_id).where(
                p.c.history_conversation_id == Conversation.conversation_id,
                p.c.user_id == Conversation.user_id,
            ).correlate(Conversation).exists()
            conds.append(or_(APP_LABEL.in_([report_app_name(v) for v in _clean(self.apps)]), matching))
        if self.date_from is not None:
            conds.append(Conversation.conversation_date >= self.date_from)
        if self.date_to is not None:
            conds.append(Conversation.conversation_date <= self.date_to)
        if _clean(self.users):
            conds.append(Conversation.user_id.in_(_clean(self.users)))
        if _clean(self.exclude_users):
            # Same two clauses as ``TaskFilter``, including the blank owner: a
            # conversation nobody owns is not somebody else's.
            conds.append(Conversation.user_id.not_in(_clean(self.exclude_users)))
            conds.append(Conversation.user_id != "")
        if _clean(self.departments):
            conds.append(EntraUser.department.in_(_clean(self.departments)))
        if _clean(self.managers):
            conds.append(EntraUser.manager_id.in_(_clean(self.managers)))
        if _clean(self.countries):
            conds.append(EntraUser.country.in_(_clean(self.countries)))
        if _clean(self.offices):
            conds.append(EntraUser.office_location.in_(_clean(self.offices)))
        if _clean(self.chat_types):
            conds.append(Conversation.conversation_type.in_(_clean(self.chat_types)))
        return conds


def exec_app_filter(f: AppFilter) -> AppFilter:
    """The slicers an executive page honours: dates, app, task type, test activity.

    Person, department, manager and country are dropped, the same way
    :func:`api.metrics.exec_filter` drops them: an executive view that can be
    narrowed to one person is a view of that person.
    """
    return AppFilter(
        date_from=f.date_from,
        date_to=f.date_to,
        kinds=list(f.kinds),
        apps=list(f.apps),
        include_excluded=f.include_excluded,
    )


def _app_query(f: AppFilter, *columns: Any):
    """``SELECT columns FROM conversations`` across every app, filters applied.

    The directory join is LEFT so a conversation whose owner has left the
    directory still counts, unless a directory filter is applied.
    """
    q = (
        select(*columns)
        .select_from(Conversation)
        .outerjoin(EntraUser, EntraUser.user_id == Conversation.user_id)
        .outerjoin(
            ConversationInsight,
            ConversationInsight.conversation_id == Conversation.conversation_id,
        )
    )
    conds = f.conditions()
    return q.where(and_(*conds)) if conds else q


def _message_query(f: AppFilter, *columns: Any):
    """The same selection, one row per message rather than per conversation."""
    q = (
        select(*columns)
        .select_from(Message)
        .join(Conversation, Conversation.conversation_id == Message.conversation_id)
        .outerjoin(EntraUser, EntraUser.user_id == Conversation.user_id)
        .outerjoin(
            ConversationInsight,
            ConversationInsight.conversation_id == Conversation.conversation_id,
        )
    )
    conds = f.conditions()
    return q.where(and_(*conds)) if conds else q


async def _licensed(session: AsyncSession, f: AppFilter) -> tuple[int, int]:
    """People holding a Copilot licence today, and how many of them were active.

    Adoption counts only people who hold a licence now, the same way
    :func:`api.metrics.summary` does it: somebody who used Copilot and has since
    had their licence taken away is activity, not adoption.

    Both halves are narrowed by the *person* slicers, so they describe one
    population. Narrow the page to Finance and the pair reads "8 of the 31
    people in Finance who hold a licence", not 8 of the whole tenant — which is
    what an unnarrowed denominator would say, and it would say it loudest in
    the engagement chart, where the band for people who used nothing is drawn
    against the bands that *are* narrowed.
    """
    licensed = await licensed_count(session, f)
    active = (
        await session.scalar(
            _app_query(f, func.count(distinct(Conversation.user_id))).where(
                Conversation.user_id.in_(select(LicensedUser.user_id))
            )
        )
        or 0
    )
    return licensed, int(active)


# --- rolling up by one directory attribute --------------------------------
# Several pages ask the same question of a different column: how much Copilot
# does each department / office / country / manager's team use, and how much of
# that group holds a licence. One helper rather than five near-copies, because
# the subtle parts — a group that holds licences and used nothing, and an
# adoption numerator that counts only licence holders — are exactly the parts
# that get quietly dropped on the fifth copy.


def never_blank(column: Any, *, unknown: str = "Unknown") -> Any:
    """A directory attribute as a label that is never null and never empty.

    A directory export has plenty of both, and to somebody reading the page
    they are the same thing — so without this a tenant gets a row of blanks
    next to a row called Unknown, which is one group shown as two.
    """
    return func.coalesce(func.nullif(func.trim(column), ""), unknown)


def _with_join(q: Any, join: tuple[Any, Any] | None) -> Any:
    """One more LEFT JOIN on a query that already has its FROM and its WHERE."""
    return q if join is None else q.outerjoin(*join)


# --- counting distinct people without sorting the whole tenant -------------
# Every rollup on these pages carries at least one ``COUNT(DISTINCT …)`` — how
# many *people* a group is, not how many conversations — and that one word
# decides how the statement runs. PostgreSQL cannot hash-aggregate a query with
# a DISTINCT aggregate in it, so it sorts every raw row by (group key, distinct
# key) first.
#
# Measured on the 25,000-person load test, 637,607 conversations (issue #93):
# that sort was 1.4-2.9 s of a 1.8-3.5 s statement and spilled 33-52 MB to
# disk, while the scan and the joins underneath it took 0.2-0.45 s. Raising the
# database's ``work_mem`` to 256 MB does **not** fix *this statement* —
# measured, and it made the worst of the three slower, because the cost is the
# sort and not the spill. Turning JIT off changed nothing either. So the fix had
# to be in the statement.
#
# **Do not read that as "work_mem does not matter here", because a later
# measurement contradicts it.** Measured again on 2026-11-23, timing whole pages
# instead of one statement at a time: with the database container given a 1 GB
# ``/dev/shm`` and ``work_mem`` at 64 MB, *Where it's used* went from 3.39 s to
# 1.84 s and five of the eight over-target page passes came back under their
# three-second target. The two findings are not in conflict, they answer
# different questions. One statement given more memory on its own re-plans
# without parallel workers and loses more to that than it gains; five statements
# running side by side keep their workers and stop contending for the disk they
# were all spilling to.
#
# The trap is in between, and it is the reason this paragraph exists: raising
# ``work_mem`` while the container still has Docker's default 64 MB ``/dev/shm``
# made three of these pages fail outright — *could not resize shared memory
# segment … No space left on device* — because the planner chose a Parallel Hash
# Join it then had nowhere to put. Measured at 16 MB, 32 MB and 64 MB, all three
# the same. The two settings move together or not at all.
#
# Each of these is now counted in two passes. The first groups by the label
# *and* by every column a DISTINCT is taken over, which is a plain aggregate a
# hash can do without sorting anything; the second rolls that much smaller
# relation up. One row per (group, person, app) instead of one per
# conversation, which is bounded by the size of the directory however much
# Copilot anybody used.
#
# The answers are identical by construction, and the reasoning is worth writing
# down because it is what makes this a speed change rather than a figure
# change:
#
# * a set of distinct values is the same set whether you dedupe it in one pass
#   or two, so long as the first pass groups by the column being deduped;
# * a sum of sums is the sum, and a maximum of maxima is the maximum;
# * the licence-holder test depends only on ``user_id``, which the first pass
#   groups by, so it cannot move between passes.
#
# ``tests/test_two_stage_rollups.py`` holds the product to that rather than
# leaving it as an argument. It builds one fixture out of the overlaps that
# could break the folding — somebody in three apps and two surfaces, two people
# sharing a department and an office, a licence holder missing from the
# directory, a blank office beside a null one, two languages written in part by
# the same person — and asserts figures worked out by hand from it rather than
# read back from the code.
#
# The headline summary now counts its population per person and reads distinct
# apps and days separately, so it need not multiply its first grain by dates.
# usage_people still counts apps and days in one pass; directory display fields
# are joined after that aggregate to keep the raw-row sort narrow.


async def _licensed_by(
    session: AsyncSession,
    f: AppFilter,
    label: Any,
    *,
    display: Any | None = None,
    join: tuple[Any, Any] | None = None,
) -> dict[str, dict[str, Any]]:
    """How many licence holders each group has — that group's denominator.

    Narrowed by the *person* slicers only, like :func:`_licensed`: the date and
    app slicers pick activity, and a population is not activity.
    """
    cols: list[Any] = [label.label("label"), func.count().label("licensed")]
    if display is not None:
        cols.append(func.max(display).label("display"))
    q = _with_join(
        select(*cols)
        .select_from(LicensedUser)
        .outerjoin(EntraUser, EntraUser.user_id == LicensedUser.user_id),
        join,
    )
    conds = _people_conditions(f)
    if conds:
        q = q.where(and_(*conds))
    rows = (await session.execute(q.group_by(label))).all()
    return {
        str(r.label): {
            "licensed": int(r.licensed or 0),
            "display": str(r.display) if display is not None and r.display else None,
        }
        for r in rows
    }


async def rollup(
    session: AsyncSession,
    f: AppFilter,
    label: Any,
    *,
    display: Any | None = None,
    join: tuple[Any, Any] | None = None,
    key: str = "label",
    id_key: str | None = None,
) -> list[dict[str, Any]]:
    """Copilot use grouped by one attribute, with that group's own adoption.

    ``label`` is both the grouping and the name shown, unless ``display`` is
    given: then the grouping is ``label`` (an identifier) and the name is
    ``display``. Managers need that — two people in a tenant can share a name,
    and grouping by the name would merge their teams into one row.

    The rows are the **union** of two populations: groups with activity, and
    groups holding a licence. A department holding twelve licences that used
    nothing has to appear with a zero in it, because that is the row somebody
    came to this page to find; dropped for having no conversations, its wasted
    licences would be invisible on every page that rolls up this way.

    Nothing here is folded for disclosure. Every page that uses it is behind
    the organisation-view gate, where the reader may already see each person by
    name — an executive cut would need :func:`api.metrics._fold_small`, which
    is why these pages are organisation-only
    (``docs/consolidation.md`` → *Leaderboards*).
    """
    from api.observed_usage import active
    if await active(session):
        from api.observed_reports import rollup as observed
        return await observed(session, f, label, display=display, join=join, key=key, id_key=id_key)
    licence_holders = select(LicensedUser.user_id)
    # One row per (group, person, app): the label, plus every column a DISTINCT
    # below is taken over. See *counting distinct people without sorting the
    # whole tenant* above for why this pass exists and why it cannot move a
    # figure.
    per_person: list[Any] = [
        label.label("label"),
        Conversation.user_id.label("user_id"),
        APP_LABEL.label("app_label"),
        func.count().label("conversations"),
        func.coalesce(func.sum(Conversation.prompt_count), 0).label("prompts"),
        func.max(Conversation.last_activity_at).label("last_used_at"),
    ]
    if display is not None:
        per_person.append(func.max(display).label("display"))
    grain = (
        _with_join(_app_query(f, *per_person), join)
        .group_by(label, Conversation.user_id, APP_LABEL)
        .subquery()
    )
    cols: list[Any] = [
        grain.c.label,
        func.sum(grain.c.conversations).label("conversations"),
        func.coalesce(func.sum(grain.c.prompts), 0).label("prompts"),
        func.count(distinct(grain.c.user_id)).label("people"),
        # Adoption's numerator counts licence holders only, so that it is the
        # same population as the denominator beside it. Somebody active whose
        # licence has since been taken away is activity, never adoption.
        func.count(
            distinct(case((grain.c.user_id.in_(licence_holders), grain.c.user_id)))
        ).label("licensed_active"),
        func.count(distinct(grain.c.app_label)).label("apps_used"),
        func.max(grain.c.last_used_at).label("last_used_at"),
    ]
    if display is not None:
        cols.append(func.max(grain.c.display).label("display"))
    rows = (
        await session.execute(
            select(*cols).select_from(grain).group_by(grain.c.label)
        )
    ).all()
    licensed = await _licensed_by(session, f, label, display=display, join=join)

    def row(
        name: str,
        *,
        shown: str | None,
        conversations: int,
        prompts: int,
        people: int,
        licensed_active: int,
        apps_used: int,
        last_used_at: Any,
    ) -> dict[str, Any]:
        held = licensed.get(name, {}).get("licensed", 0)
        out = {
            key: shown or name,
            "conversations": conversations,
            "prompts": prompts,
            "people": people,
            "apps_used": apps_used,
            "licensed": held,
            "licensed_active": licensed_active,
            "adoption_pct": _pct(licensed_active, held),
            "conversations_per_person": (
                _round(conversations / people) if people else None
            ),
            "last_used_at": _iso(last_used_at),
        }
        if id_key:
            out[id_key] = name
        return out

    out: list[dict[str, Any]] = []
    seen: set[str] = set()
    for r in rows:
        name = str(r.label)
        seen.add(name)
        out.append(
            row(
                name,
                shown=str(r.display) if display is not None and r.display else None,
                conversations=int(r.conversations or 0),
                prompts=int(r.prompts or 0),
                people=int(r.people or 0),
                licensed_active=int(r.licensed_active or 0),
                apps_used=int(r.apps_used or 0),
                last_used_at=r.last_used_at,
            )
        )
    for name, held in licensed.items():
        if name in seen:
            continue
        out.append(
            row(
                name,
                shown=held.get("display"),
                conversations=0,
                prompts=0,
                people=0,
                licensed_active=0,
                apps_used=0,
                last_used_at=None,
            )
        )
    out.sort(key=lambda x: (-x["conversations"], str(x[key])))
    return out


async def _summary(session: AsyncSession, f: AppFilter) -> dict[str, Any]:
    from api.observed_usage import active
    if await active(session):
        from api.observed_reports import summary as observed
        return await observed(session, f)
    async def head(s):
        per_person = _app_query(
            f, Conversation.user_id.label("user_id"),
            func.count().label("conversations"),
            func.coalesce(func.sum(Conversation.prompt_count), 0).label("prompts"),
            func.coalesce(func.sum(case((Conversation.is_cowork.is_(True), 1), else_=0)), 0)
            .label("cowork"),
        ).group_by(Conversation.user_id).subquery()
        return (await s.execute(select(
            func.coalesce(func.sum(per_person.c.conversations), 0).label("conversations"),
            func.coalesce(func.sum(per_person.c.prompts), 0).label("prompts"),
            func.count().label("people"),
            func.coalesce(func.sum(per_person.c.cowork), 0).label("cowork"),
            func.coalesce(func.sum(case((
                per_person.c.user_id.in_(select(LicensedUser.user_id)), 1
            ), else_=0)), 0).label("licensed_active"),
        ))).one()

    async def dimensions(s):
        return (await s.execute(_app_query(
            f, func.count(distinct(APP_LABEL)).label("apps_used"),
            func.count(distinct(Conversation.conversation_date)).label("active_days"),
        ))).one()

    async def origins_read(s):
        # All prompts, including system, empty and NULL text: not the narrower
        # HAS_TYPED_PROMPT eligibility population. Covered by migration 0027.
        return dict((await s.execute(_message_query(
            f, PROMPT_ORIGIN.label("origin"), func.count().label("n"),
        ).where(Message.kind == "prompt").group_by(PROMPT_ORIGIN))).all())

    row, licensed, origins, dims = await gather_reads(
        session, head, lambda s: licensed_count(s, f), origins_read, dimensions,
    )
    conversations = int(row.conversations or 0)
    prompts = int(row.prompts or 0)
    people = int(row.people or 0)
    cowork = int(row.cowork or 0)
    licensed_active = int(row.licensed_active)
    return {
        "conversations": conversations,
        "prompts": prompts,
        "people": people,
        "apps_used": int(dims.apps_used or 0),
        "active_days": int(dims.active_days or 0),
        "licensed_users": licensed,
        "licensed_active": licensed_active,
        "adoption_pct": _pct(licensed_active, licensed),
        "conversations_per_person": _round(conversations / people) if people else None,
        "prompts_per_conversation": _round(prompts / conversations) if conversations else None,
        "cowork_conversations": cowork,
        "cowork_pct": _pct(cowork, conversations),
        "typed_prompts": int(origins.get("typed", 0) or 0),
        "system_prompts": int(origins.get("system", 0) or 0),
    }


async def _apps(session: AsyncSession, f: AppFilter, total: int) -> list[dict[str, Any]]:
    from api.observed_usage import active
    if await active(session):
        from api.observed_reports import apps as observed
        return await observed(session, f, total)
    grain = (
        _app_query(
            f,
            APP_LABEL.label("app_name"),
            Conversation.user_id.label("user_id"),
            func.count().label("conversations"),
            func.coalesce(func.sum(Conversation.prompt_count), 0).label("prompts"),
            func.min(Conversation.conversation_date).label("first_date"),
            func.max(Conversation.conversation_date).label("last_date"),
        )
        .group_by(APP_LABEL, Conversation.user_id)
        .subquery()
    )
    rows = (
        await session.execute(
            select(
                grain.c.app_name,
                func.sum(grain.c.conversations).label("conversations"),
                func.coalesce(func.sum(grain.c.prompts), 0).label("prompts"),
                func.count().label("people"),
                func.min(grain.c.first_date).label("first_date"),
                func.max(grain.c.last_date).label("last_date"),
            )
            .select_from(grain)
            .group_by(grain.c.app_name)
        )
    ).all()
    out = [
        {
            "app_name": r.app_name or UNKNOWN_APP,
            "conversations": int(r.conversations or 0),
            "prompts": int(r.prompts or 0),
            "people": int(r.people or 0),
            "share_pct": _pct(int(r.conversations or 0), total),
            "first_date": _iso(r.first_date),
            "last_date": _iso(r.last_date),
        }
        for r in rows
    ]
    out.sort(key=lambda x: -x["conversations"])
    return out


def _month_keys(f: AppFilter, observed: Sequence[str], *, today: date | None = None) -> list[str]:
    """Calendar slots without an additional tenant scan or database date arithmetic.

    Explicit dates win. An open lower bound starts at the earliest selected
    activity, or the end month when empty. An open upper bound reaches the
    current UTC month, exposing trailing gaps. No activity value is inferred.
    """
    end = f.date_to or today or datetime.now(timezone.utc).date()
    start = f.date_from or (date.fromisoformat(min(observed) + "-01") if observed else end)
    if start > end:
        return []
    month, last = start.replace(day=1), end.replace(day=1)
    keys = []
    while month <= last:
        keys.append(month.strftime("%Y-%m"))
        if month == last:
            break
        month = date(month.year + (month.month == 12), month.month % 12 + 1, 1)
    return keys


def _month_of(value: date | str) -> str:
    """``2026-11`` from a date, naming the same slot :data:`MONTH` would.

    :data:`MONTH` is ``substr(CAST(date AS TEXT), 1, 7)``, and
    :meth:`datetime.date.isoformat` produces exactly the zero-padded ISO text
    that cast produces on both databases — so a date formatted here lands on
    the slot the pivot's own ``GROUP BY`` puts the same date in, character for
    character. ``strftime("%Y-%m")`` would *not* be safe to substitute: most C
    libraries leave ``%Y`` unpadded below the year 1000, while both
    ``isoformat`` and SQLAlchemy's SQLite date storage pad it, so the two sides
    would name different slots for a date no real tenant has. The point is not
    that such a date is plausible; it is that the formatting must not be a
    second place the two month lists could disagree.

    The ``isinstance`` branch exists because this function's only caller hands
    it the result of ``func.min(Conversation.conversation_date)``, which carries
    no ``cast(...)`` at all: SQLAlchemy applies the column's own ``Date`` result
    processor and the value arrives as a Python :class:`date` on both SQLite and
    PostgreSQL. So the string branch is belt-and-braces rather than a path this
    caller has ever been shown to take, and it would be wrong if it ever fired on
    text that was not zero-padded ISO.
    """
    return (value if isinstance(value, str) else value.isoformat())[:7]


# --- the calendar both halves of the chart are drawn on --------------------
# The monthly chart is two things laid over each other: the pivot from
# :func:`_monthly` (how much activity each month had) and the evidence from
# :func:`api.collection_coverage.monthly_coverage` (whether we actually read
# each month, so a zero can be read as a zero rather than as silence). They are
# rendered slot for slot, so **they must agree on the slots**, and before this
# they agreed the easy way: ``usage_report`` ran the pivot, took the months out
# of its rows, and handed that list to the coverage check afterwards.
#
# That made the coverage check the one serial step left on the measured
# critical path of these pages — 0.85-1.05 s of a page whose budget is three
# seconds, on the 620,709-conversation load test, waiting on a pivot it does
# not actually need. Everything else the page asks for already goes through
# :func:`shared.db.gather_reads` side by side (issue #93).
#
# It does not need the pivot because of what :func:`_month_keys` does with it.
# ``_monthly`` ends by returning one row per key from ``_month_keys(f, observed
# months)``, so the list handed on was never the pivot's rows — it was
# ``_month_keys``'s output. And ``_month_keys`` reads ``observed`` in exactly
# one place: ``min(observed)``, used only when ``f.date_from`` is None.
# Everything else in it comes from the filter's own two dates and today's date.
# So the whole dependency is one scalar — the earliest month with activity in
# the current selection — which :func:`_selected_months` reads in a single
# ``MIN`` instead of a two-pass pivot over every conversation, and does not
# read at all when ``f.date_from`` is set and the scalar cannot matter.
#
# Why the two lists cannot drift, which is the part that makes this a speed
# change and not a figure change:
#
# * **Same population.** ``_selected_months`` applies :func:`_app_query` with
#   the same filter and the same ``conversation_date IS NOT NULL`` guard that
#   ``_monthly``'s own queries apply, so both see the identical set of rows.
#   A grouped query returns a group whenever that set is non-empty and none
#   when it is empty, so "no months observed" means the same thing on both
#   sides and the ``observed`` list is empty on both or non-empty on both.
# * **Same earliest month.** ``_monthly`` takes the string minimum of the month
#   labels; this takes the month label of the date minimum. Mapping a date to
#   ``YYYY-MM`` is monotonic and zero-padded ISO text sorts in date order, so
#   the smallest label is always the label of the smallest date. See
#   :func:`_month_of` for why the formatting is spelled the way it is.
# * **Same clock.** ``_month_keys`` reaches for the current UTC month when
#   ``f.date_to`` is None, and two concurrent jobs each reading their own clock
#   could straddle a month boundary and disagree by one slot. That window is
#   tiny and opens once a month, which is exactly the kind of fault nobody
#   would ever reproduce — so ``usage_report`` reads the clock once and passes
#   the same ``today`` to both jobs, and neither consults it again.
#
# ``tests/test_coverage_month_slots.py`` holds the product to the agreement
# rather than leaving it as this argument, across every shape of date selection
# and against an empty database.


async def _selected_months(
    session: AsyncSession, f: AppFilter, *, today: date | None = None
) -> list[str]:
    """The chart's calendar slots, from one scalar rather than the whole pivot.

    The same list :func:`_monthly` derives, obtained without the pivot: see
    *the calendar both halves of the chart are drawn on* above for why one
    ``MIN`` is enough and why the two cannot drift apart.

    A selection that names its own lower bound costs **no** query at all.
    :func:`_month_keys` reads ``observed`` only to fill in an open lower bound,
    so with ``date_from`` set the earliest month with activity cannot affect
    the answer and asking for it would be a scan whose result is discarded —
    which is the common case on these pages, where the date slicer is the one
    people reach for first.
    """
    if f.date_from is not None:
        return _month_keys(f, (), today=today)
    from api.observed_usage import active
    if await active(session):
        from api.observed_reports import selected_months as observed
        return await observed(session, f, today=today)
    earliest = await session.scalar(
        _app_query(f, func.min(Conversation.conversation_date)).where(
            Conversation.conversation_date.is_not(None)
        )
    )
    observed = [] if earliest is None else [_month_of(earliest)]
    return _month_keys(f, observed, today=today)


async def _coverage(
    session: AsyncSession, f: AppFilter, *, today: date | None = None
) -> list[dict[str, Any]]:
    """Collection evidence for every selected month, as one fan-out job.

    The two reads inside are sequential because the second needs the first's
    months — but they are sequential *within this job*, on this job's own
    session, so the whole pair runs beside the six rollups instead of after
    them.
    """
    return await monthly_coverage(
        session,
        f,
        await _selected_months(session, f, today=today),
        _app_query(f, Conversation.user_id).distinct(),
    )


async def _app_month_counts(session: AsyncSession, f: AppFilter) -> list[dict[str, Any]]:
    from api.observed_usage import active
    if await active(session):
        from api.observed_reports import month_counts as observed
        return await observed(session, f)
    rows = await session.execute(
        _app_query(
            f,
            MONTH.label("month"),
            APP_LABEL.label("app_name"),
            func.count().label("conversations"),
            func.coalesce(func.sum(Conversation.prompt_count), 0).label("prompts"),
        )
        .where(Conversation.conversation_date.is_not(None))
        .group_by(MONTH, APP_LABEL)
        .order_by(MONTH, APP_LABEL)
    )
    return [dict(row) for row in rows.mappings()]


async def app_trend_options(session: AsyncSession) -> dict[str, Any]:
    offices = await session.scalars(
        select(EntraUser.office_location).where(EntraUser.office_location.is_not(None)).distinct()
    )
    chats = await session.scalars(
        select(Conversation.conversation_type).where(Conversation.conversation_type.is_not(None)).distinct()
    )
    return {
        "offices": sorted(office for office in offices if office),
        "chat_types": sorted(
            ({"value": chat, "label": surface_name(chat)} for chat in chats if chat),
            key=lambda option: option["label"],
        ),
    }


async def app_trends(session: AsyncSession, *, f: AppFilter) -> dict[str, Any]:
    """Monthly counts by app and collection evidence, without the Usage tables."""
    today = datetime.now(timezone.utc).date()
    rows, coverage = await gather_reads(
        session,
        lambda s: _app_month_counts(s, f),
        lambda s: _coverage(s, f, today=today),
    )
    return {"rows": rows, "monthly_coverage": coverage}


async def _monthly(
    session: AsyncSession, f: AppFilter, apps: Sequence[str], *, today: date | None = None
) -> list[dict[str, Any]]:
    """One row a month, a column an app, so the chart can stack them.

    Pivoted here rather than in the client because the client never aggregates
    (``api/metrics.py``'s rule), and because the series are the app names the
    apps table already agreed on.

    ``today`` is the clock reading the calendar's open upper bound is resolved
    against. Passed in rather than read here so that this and
    :func:`_selected_months` cannot land on different months when they run side
    by side across a month boundary.
    """
    from api.observed_usage import active
    if await active(session):
        from api.observed_reports import monthly as observed
        return await observed(session, f, apps, today=today)
    per_app = (
        await session.execute(
            _app_query(
                f,
                MONTH.label("month"),
                APP_LABEL.label("app_name"),
                func.count().label("conversations"),
            )
            .where(Conversation.conversation_date.is_not(None))
            .group_by(MONTH, APP_LABEL)
        )
    ).all()
    month_grain = (
        _app_query(
            f,
            MONTH.label("month"),
            Conversation.user_id.label("user_id"),
            func.count().label("conversations"),
        )
        .where(Conversation.conversation_date.is_not(None))
        .group_by(MONTH, Conversation.user_id)
        .subquery()
    )
    totals = (
        await session.execute(
            select(
                month_grain.c.month,
                func.sum(month_grain.c.conversations).label("conversations"),
                func.count().label("people"),
            )
            .select_from(month_grain)
            .group_by(month_grain.c.month)
        )
    ).all()

    months: dict[str, dict[str, Any]] = {}
    for r in totals:
        months[r.month] = {
            "month": r.month,
            "conversations": int(r.conversations or 0),
            "people": int(r.people or 0),
            **{a: 0 for a in apps},
        }
    for r in per_app:
        row = months.get(r.month)
        if row is not None:
            row[r.app_name or UNKNOWN_APP] = int(r.conversations or 0)
    # These are zero STORED rows, not proof of zero activity. The caller passes
    # every slot to monthly_coverage; the UI may claim zero only when complete.
    return [months.get(m, {
        "month": m, "conversations": 0, "people": 0, **{a: 0 for a in apps},
    }) for m in _month_keys(f, list(months), today=today)]


def _band(n: Any) -> Any:
    """Which :data:`BUCKETS` band a person's conversation count falls in.

    The bands are tried in order and the first match wins, which is what the
    Python loop this replaced did with its ``break``. ``else_`` is NULL rather
    than a word: a count that matched no band is not a band, and a row with a
    NULL label is one the caller can drop rather than one that quietly becomes
    "1–4". Nothing can reach it today — a person only has a row here because
    they have at least one conversation — so it is a guard, not a case.
    """
    return case(
        *[
            ((and_(n >= low, n <= high) if high is not None else n >= low), label)
            for low, high, label in BUCKETS
        ],
        else_=None,
    )


async def _engagement(
    session: AsyncSession, f: AppFilter, *, licensed: int, licensed_active: int
) -> list[dict[str, Any]]:
    """How many people used Copilot how much, in bands.

    Two levels of aggregation, both in the database: count each person's
    conversations, then count the people in each band and total their
    conversations. Before this the inner level came back to Python as one row
    per *person* and the banding was a loop — 25,000 rows fetched and thrown
    away to produce six (issue #93). The figures are the same ones: the band
    boundaries are :data:`BUCKETS` either way, and the first matching band still
    wins.

    The ``CASE`` is **one expression object**, selected and grouped by the same
    name, for the reason recorded on :data:`PROMPT_ORIGIN`: PostgreSQL matches
    ``GROUP BY`` to the select list by expression, and a rebuilt copy carries
    its own bind parameters and is refused.

    A band with nobody in it gets no row from the database, and this chart is
    one where an empty band is a reading — "nobody at all is in 50 or more" is
    the sentence somebody came for — so every band is seeded here first, the
    way the Python tally it replaced was.
    """
    from api.observed_usage import active
    if await active(session):
        from api.observed_reports import engagement as observed
        return await observed(session, f, licensed=licensed, licensed_active=licensed_active)
    per_person = (
        _app_query(f, Conversation.user_id.label("user_id"), func.count().label("n"))
        .group_by(Conversation.user_id)
        .subquery()
    )
    band = _band(per_person.c.n)
    rows = (
        await session.execute(
            select(
                band.label("bucket"),
                func.count().label("people"),
                func.coalesce(func.sum(per_person.c.n), 0).label("conversations"),
            )
            .select_from(per_person)
            .group_by(band)
        )
    ).all()
    tally = {label: {"people": 0, "conversations": 0} for *_, label in BUCKETS}
    for r in rows:
        if r.bucket in tally:
            tally[str(r.bucket)] = {
                "people": int(r.people or 0),
                "conversations": int(r.conversations or 0),
            }
    out = []
    if licensed:
        out.append(
            {
                "bucket": NONE_BUCKET,
                "people": max(licensed - licensed_active, 0),
                "conversations": 0,
            }
        )
    out += [{"bucket": label, **tally[label]} for *_, label in BUCKETS]
    return out


async def _departments(
    session: AsyncSession, f: AppFilter, *, min_group: int, anonymous: bool
) -> list[dict[str, Any]]:
    from api.observed_usage import active
    if await active(session):
        from api.observed_reports import departments as observed
        return await observed(session, f, min_group=min_group, anonymous=anonymous)
    grain = (
        _app_query(
            f,
            # The literal, like every other department rollup in
            # ``api/metrics.py`` — not ``UNKNOWN_APP``, which happens to be
            # the same word about a different thing.
            DEPARTMENT.label("department"),
            Conversation.user_id.label("user_id"),
            APP_LABEL.label("app_label"),
            func.count().label("conversations"),
            func.coalesce(func.sum(Conversation.prompt_count), 0).label("prompts"),
        )
        .group_by(DEPARTMENT, Conversation.user_id, APP_LABEL)
        .subquery()
    )
    rows = (
        await session.execute(
            select(
                grain.c.department,
                func.sum(grain.c.conversations).label("conversations"),
                func.coalesce(func.sum(grain.c.prompts), 0).label("prompts"),
                func.count(distinct(grain.c.user_id)).label("people"),
                func.count(distinct(grain.c.app_label)).label("apps_used"),
            )
            .select_from(grain)
            .group_by(grain.c.department)
        )
    ).all()
    out = [
        {
            "department": r.department,
            "conversations": int(r.conversations or 0),
            "prompts": int(r.prompts or 0),
            "people": int(r.people or 0),
            "apps_used": int(r.apps_used or 0),
        }
        for r in rows
    ]
    if anonymous:
        out, folded = _fold_small(
            out,
            size_key="people",
            sum_keys=("conversations", "prompts", "people"),
            min_group=min_group,
        )
        if folded:
            out.append(folded)
    out.sort(key=lambda x: -x["conversations"])
    return out


async def _app_names(session: AsyncSession) -> list[str]:
    """Every app ever collected, for the app slicer's choices.

    Deliberately unfiltered. Built from the current selection instead, the
    slicer would offer only the apps that selection happens to contain — narrow
    the page to a department that has only used Word and Word is the only choice
    left, with no way back to the others from inside the control. A choice that
    returns nothing is recoverable; a choice that has vanished is not.
    """
    from api.observed_usage import active, prompt_population
    if await active(session):
        prompts = prompt_population(AppFilter(include_excluded=True), usage_rules=False)
        return list((await session.scalars(select(prompts.c.app).distinct().order_by(prompts.c.app))).all())
    rows = (
        await session.execute(
            select(APP_LABEL.label("app_name")).select_from(Conversation).distinct()
        )
    ).scalars().all()
    names = {str(r) for r in rows if r}
    p = prompt_population(AppFilter(include_excluded=True), usage_rules=False)
    if await session.scalar(select(p.c.app).where(p.c.app == "Researcher").limit(1)):
        names = set((await session.scalars(select(p.c.app).distinct())).all())
    return sorted(names)


async def usage_report(
    session: AsyncSession, *, f: AppFilter, anonymous: bool = False
) -> dict[str, Any]:
    """Everything the Usage page shows, for every Copilot app.

    ``anonymous`` is the executive cut: departments below the configured
    minimum group size are totalled together instead of named.
    """
    min_group = await min_group_size(session)
    # One clock reading, shared by the two jobs that lay out the monthly chart.
    # Both resolve an open upper bound to "the current UTC month", and reading
    # the clock twice is the only way the pivot and the coverage check could
    # choose different calendars — once a month, for a few microseconds. See
    # *the calendar both halves of the chart are drawn on* above.
    today = datetime.now(timezone.utc).date()
    summary, apps, names, monthly, engagement, departments, coverage = await gather_reads(
        session,
        lambda s: _summary(s, f),
        lambda s: _apps(s, f, 0),
        _app_names,
        lambda s: _monthly(s, f, [], today=today),
        lambda s: _engagement(s, f, licensed=0, licensed_active=0),
        lambda s: _departments(s, f, min_group=min_group, anonymous=anonymous),
        # The seventh job, and the reason this page no longer has a serial
        # tail: the coverage check used to run after the fan-out because it was
        # handed the pivot's months. It derives them itself now, from one MIN.
        lambda s: _coverage(s, f, today=today),
    )
    # The scans are independent. Only these display ratios and zero columns
    # depend on another result; fill them after the reads rather than making
    # the database wait for an unrelated count (issue #93).
    for a in apps:
        a["share_pct"] = _pct(a["conversations"], summary["conversations"])
    for month in monthly:
        for a in apps:
            month.setdefault(a["app_name"], 0)
    from api.observed_usage import active
    if await active(session):
        from api.observed_reports import engagement as observed_engagement
        engagement = await observed_engagement(session, f, licensed=summary["licensed_users"], licensed_active=summary["licensed_active"])
    elif summary["licensed_users"]:
        engagement.insert(0, {
            "bucket": NONE_BUCKET,
            "people": max(summary["licensed_users"] - summary["licensed_active"], 0),
            "conversations": 0,
        })
    return {
        "summary": summary, "apps": apps, "app_names": names,
        "monthly_coverage": coverage,
        "monthly": monthly, "engagement": engagement,
        "departments": departments, "min_group": min_group,
    }


async def usage_people(
    session: AsyncSession, *, f: AppFilter, limit: int | None = 1000, offset: int = 0,
    rank_by: Literal["conversations", "prompts"] = "conversations",
) -> dict[str, Any]:
    """Per-person use across every app, busiest first, with the row count.

    ``limit=None`` returns everyone, which is what the CSV export asks for: the
    page says the export has all of them, so a cap here would make that sentence
    false on a tenant large enough to hit it. One row per person is bounded by
    the size of the directory however much Copilot anyone used.
    """
    from api.observed_usage import active
    if await active(session):
        from api.observed_reports import people as observed
        return await observed(session, f, limit=limit, offset=offset, rank_by=rank_by)
    # Directory fields are constant per user. Add them after grouping rather
    # than sorting a name, department, title and country on every conversation.
    activity = _app_query(
        f,
        Conversation.user_id.label("user_id"),
        func.count().label("conversations"),
        func.coalesce(func.sum(Conversation.prompt_count), 0).label("prompts"),
        func.count(distinct(APP_LABEL)).label("apps_used"),
        func.count(distinct(Conversation.conversation_date)).label("active_days"),
        func.max(Conversation.last_activity_at).label("last_used_at"),
        func.coalesce(func.sum(case((Conversation.is_cowork.is_(True), 1), else_=0)), 0)
        .label("cowork_conversations"),
    ).group_by(Conversation.user_id).subquery()
    q = select(
        activity, EntraUser.display_name.label("name"), EntraUser.department,
        EntraUser.job_title, EntraUser.country,
        func.count().over().label("total"),
    ).outerjoin(EntraUser, EntraUser.user_id == activity.c.user_id)
    order = [activity.c[rank_by].desc()]
    if rank_by == "prompts":
        order.extend((activity.c.conversations.desc(), activity.c.user_id))
    q = q.order_by(*order).offset(offset)
    if limit is not None:
        q = q.limit(limit)
    rows = (await session.execute(q)).all()
    # OFFSET beyond the last person still reports the population; a window
    # count cannot arrive on an absent row. The normal page needs one query.
    total = rows[0].total if rows else (
        await session.scalar(_app_query(f, func.count(distinct(Conversation.user_id)))) or 0
    )
    return {
        "total": int(total),
        "rows": [
            {
                "user_id": r.user_id,
                "name": r.name or r.user_id,
                "department": r.department,
                "job_title": r.job_title,
                "country": r.country,
                "conversations": int(r.conversations or 0),
                "prompts": int(r.prompts or 0),
                "apps_used": int(r.apps_used or 0),
                "active_days": int(r.active_days or 0),
                "cowork_conversations": int(r.cowork_conversations or 0),
                "last_used_at": _iso(r.last_used_at),
            }
            for r in rows
        ],
    }


# --- CSV export ----------------------------------------------------------
# The first export in the product (issue #13). Written as an iterator over one
# shared buffer rather than one big string: a per-person export of a large
# tenant is tens of thousands of rows, and nothing is gained by holding all of
# it in memory at once.

#: Prepended so Excel opens a UTF-8 export as UTF-8. Without it, a name with an
#: accent in it arrives mangled, which is the whole point of an export of people.
BOM = "﻿"


def csv_rows(
    header: Sequence[str], rows: Iterable[Sequence[Any]]
) -> Iterator[str]:
    """``header`` then ``rows`` as CSV text, a line at a time."""
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\r\n")

    def flush() -> str:
        text = buffer.getvalue()
        buffer.seek(0)
        buffer.truncate(0)
        return text

    writer.writerow(header)
    yield BOM + flush()
    for row in rows:
        writer.writerow(["" if v is None else v for v in row])
        yield flush()
