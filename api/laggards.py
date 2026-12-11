"""Licence holders who used nothing, and quiet people matched with a colleague.

One page, two reports: *Laggards & pairs*, a single entry under Adoption in the
approved navigation (``docs/consolidation.md`` → *Navigation*), from the Usage
Reporter's two pages of the same names (``docs/parity.md``, issue #13).

Both are organisation-view only, so the routes are on the gated router. Neither
reads a word anybody wrote: the rows are counts, dates and directory
attributes.

Five things here are deliberately **not** what the Usage Reporter did, because
copying them across would have carried four quiet faults and a magic number
into this product.

**There is no thirty-day window.** The old page hardcoded one, so "inactive"
meant "nothing in the last thirty days" whatever the reader had selected. Here
inactive means *nothing in the dates the page is showing* — the shared slicers
and nothing else. With no dates chosen that is the whole collected history,
which is the harsher and more useful question: a licence nobody has ever used.
The page says which of the two it is currently answering.

**Nobody is labelled a laggard.** The navigation keeps the word, because that
is the name of the report and the word the people who asked for it use; no
person's row ever carries it. Coaching is for adoption and self-improvement and
explicitly not for performance management
(``docs/implementation/07-privacy-and-data.md`` → P3), and a table that stamps
the word on a named colleague is the first step towards the opposite.

**A group too small to have an average is not paired.** The old page had no
floor at all, so a department of two produced a pair naming both people — one
as the example and one as the problem. Pairing here needs at least the
administrator's minimum group size (Settings, five by default). That setting is
a disclosure floor everywhere else and this is not a disclosure argument: the
reader of this page can already see every person by name on Usage. It is that a
group of two has no meaningful average to be half of. One knob rather than two
definitions of "too small to say anything about", and the page reports how many
groups it withheld and why.

**One colleague is never suggested as everyone's coach.** The old pairing
cycled the leaders with a modulo, so a team with one active person and twenty
quiet ones produced twenty pairs all naming that one person, which is not a
suggestion anybody can act on. A coach here takes at most
:data:`MAX_PER_COACH` people, and anybody left over is counted and said rather
than paired.

**The gates are this product's, which fail closed.** Nothing here decides who
may read it; the router dependency does (``api/routers/metrics.py``).
"""
from __future__ import annotations

from datetime import date, datetime
from typing import Any, Literal

from sqlalchemy import case, func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from api.leaderboards import NO_MANAGER, NO_OFFICE
from api.metrics import _iso, _pct, _people_conditions, _round, licensed_count, min_group_size

# Private helpers borrowed from the Usage module on purpose, the same way
# ``api/usage.py`` borrows from ``api/metrics.py``: these two reports must build
# their population and apply the slicers exactly as every other all-app page
# does, and a second copy of "who is in this selection" is a second thing to get
# wrong.
from api.usage import (
    AppFilter,
    _app_query,
    never_blank,
    rollup,
)
from shared.db import gather_reads
from shared.models import Conversation, ConversationInsight, EntraUser, LicensedUser

#: How a quiet person is picked out: under half of their group's average use.
#: Named, sent to the page in the payload, and said on the page in words —
#: a threshold the reader cannot see is a threshold they cannot argue with.
QUIET_SHARE_OF_AVG = 0.5

#: The most people one suggested coach is matched with.
MAX_PER_COACH = 3

#: How many of a group's busiest people are offered as coaches.
TOP_COACHES = 3

#: What the pairs report may be grouped by. Department first: it is the one
#: every directory fills in.
GROUPINGS = ("department", "manager", "office")

#: Where each grouping puts somebody the directory says nothing about.
#:
#: Those buckets are never paired. Everywhere else in the product they are one
#: honest row — a leaderboard that ranks them is ranking a real group of people
#: whose department is blank. Pairing is the one thing that cannot treat them
#: that way: a pair claims the two people are colleagues, and two people who
#: share only an empty field are strangers in different buildings. The page
#: counts them and says so instead.
UNGROUPED = {"department": "Unknown", "manager": NO_MANAGER, "office": NO_OFFICE}


def _days_since(last: datetime | None, *, today: date | None = None) -> int | None:
    """Whole days since a person's last recorded use, or ``None`` if never."""
    if last is None:
        return None
    return ((today or date.today()) - last.date()).days


def _ever_query(f: AppFilter) -> Any:
    """Every person's last recorded use and how much they have ever had.

    Deliberately unfiltered by the slicers that pick *activity* — no dates, no
    apps, no task types. Somebody on the laggards list has no activity *in the
    selection* by definition, so a last use narrowed by the same selection would
    always be blank and the column would be a row of dashes. "The last time we
    have any record of them using any Copilot app" is the only version of that
    figure worth printing, and the page says so.

    One thing here *is* honoured: the test-activity switch. Excluded
    conversations are not activity anywhere else in the product
    (:meth:`api.usage.AppFilter.conditions`), so a person whose only
    conversations were a pilot marked as test is on this list — and their last
    use has to be blank too, or two adjacent columns contradict each other and
    the "never used it once" count quietly loses them.

    A subquery rather than a dictionary. It used to be fetched whole — one row
    for every person in the tenant who has ever used any Copilot app — and
    joined to the licence list in a Python loop, which on a 25,000-person tenant
    is 25,000 rows built to look up a few hundred (issue #93). The database does
    the join now and the figures are the same two: ``max(last_activity_at)``
    and ``count(*)`` over the same rows, with the same test-activity rule.
    """
    q = select(
        Conversation.user_id.label("user_id"),
        func.max(Conversation.last_activity_at).label("last_used_at"),
        func.count().label("conversations"),
    ).select_from(Conversation)
    if not f.include_excluded:
        q = q.outerjoin(
            ConversationInsight,
            ConversationInsight.conversation_id == Conversation.conversation_id,
        ).where(func.coalesce(ConversationInsight.excluded, False).is_(False))
    return q.group_by(Conversation.user_id).subquery()


def _unused_query(f: AppFilter, ever: Any, *columns: Any) -> Any:
    """``columns`` for every licence holder with no activity in the selection.

    One builder for the two things this page asks of that population — the rows
    themselves, and a count of them — so that "who is on the unused list" is
    defined once. Two copies of the population is how a page comes to show a
    total that disagrees with the list under it.
    """
    # ``correlate(None)`` because this subquery joins the directory and so does
    # the query it sits inside: left to itself SQLAlchemy would quietly correlate
    # the two, and "licence holders with no activity" would become "licence
    # holders with no activity of their own", which is every row in the table.
    from api.observed_usage import event_activity_users, prompt_population, selected_revision
    p = prompt_population(f, usage_rules=False)
    legacy = _app_query(f, Conversation.user_id).where(selected_revision().is_(None)).distinct().correlate(None)
    canonical_users = select(p.c.user_id).where(selected_revision().is_not(None))
    active = legacy.union(canonical_users)
    q = (
        select(*columns)
        .select_from(LicensedUser)
        .outerjoin(EntraUser, EntraUser.user_id == LicensedUser.user_id)
        # LEFT, and on the licence holder rather than the conversation: somebody
        # who has never used any Copilot app has no row in ``ever`` at all, and
        # they are the entire point of this report.
        .outerjoin(ever, ever.c.user_id == LicensedUser.user_id)
        .where(LicensedUser.user_id.not_in(active), LicensedUser.user_id.not_in(event_activity_users(f)))
    )
    people_conds = _people_conditions(f)
    return q.where(*people_conds) if people_conds else q


async def laggards(
    session: AsyncSession, *, f: AppFilter, limit: int | None = 1000
) -> dict[str, Any]:
    """Licence holders with nothing recorded in the selection.

    The population is licence holders, narrowed by the *person* slicers only —
    the same denominator every adoption figure in the product uses
    (``api/usage.py::_licensed``). Activity is narrowed by all of them. So
    narrowing the page to Finance asks "which of Finance's licence holders used
    nothing", never "which of them used nothing in Finance".

    ``limit`` caps the rows sent to the page, like
    :func:`api.usage.usage_people`; the count in the summary is always the whole
    number of them, and ``limit=None`` — what the export asks for — returns
    every row. ``limit=0`` is the Wastage route, which wants the counts and
    draws no list: the rows are not built at all there, which is the difference
    between two queries and a quarter of a million rows on a large tenant.
    """
    ever = _ever_query(f)

    # The unused-licence question is two different queries depending on whether
    # anybody will read a row of it, so it is built here and run below with the
    # other three. Building it does not touch the database — ``_unused_query``
    # only returns a ``Select`` — so doing it before the gather changes nothing
    # about what runs concurrently.
    if limit == 0:
        # Nobody will read the list, so count the population instead of
        # listing it. "Never used it once" is still *last use is blank*, not
        # *has no conversations*: ``last_activity_at`` is nullable, so a person
        # whose every conversation has no activity timestamp has conversations
        # and no last use, and they belong in this count exactly as they do in
        # the row loop below. The two paths therefore ask the same question of
        # the same column.
        unused_query = _unused_query(
            f,
            ever,
            func.count().label("unused"),
            func.coalesce(
                func.sum(case((ever.c.last_used_at.is_(None), 1), else_=0)), 0
            ).label("never_used"),
        )
    else:
        cols = [
            LicensedUser.user_id.label("user_id"),
            EntraUser.display_name.label("name"),
            EntraUser.department.label("department"),
            EntraUser.office_location.label("office"),
            EntraUser.job_title.label("job_title"),
            EntraUser.country.label("country"),
            func.coalesce(ever.c.conversations, 0).label("conversations_ever"),
            ever.c.last_used_at.label("last_used_at"),
        ]
        unused_query = _unused_query(f, ever, *cols)

    async def unused_licences(s: AsyncSession) -> Any:
        """The unused-licence answer, read all the way out inside its own job.

        Handing the ``Result`` itself back would be the bug this helper exists
        to avoid: :func:`shared.db.gather_reads` closes each job's session as
        soon as the job returns, and a cursor is not something to walk
        afterwards. The row or rows are therefore fetched here, where the
        connection is still open, and only the finished data crosses back.
        """
        result = await s.execute(unused_query)
        return result.one() if limit == 0 else result.all()

    # Four questions, none needing another's answer, so the page waits for the
    # slowest of them rather than the sum of all four (issue #93): the licence
    # denominator — the same count every other adoption figure in the product
    # uses (:func:`api.metrics.licensed_count`), not a copy of it, so a slicer
    # applied here and nowhere else can't make this page disagree with the
    # Overview about how many licences exist — the unused-licence totals or
    # rows built above, and the department and office rollups below. All four
    # are read-only, and none of them calls ``shared.request_cache.once`` (the
    # one case :func:`gather_reads` cannot safely fan out), so handing each its
    # own session on PostgreSQL changes nothing about what gets cached or
    # committed, only how long the page waits.
    licensed, unused_answer, departments_rows, offices_rows = await gather_reads(
        session,
        lambda s: licensed_count(s, f),
        unused_licences,
        lambda s: rollup(s, f, never_blank(EntraUser.department), key="department"),
        lambda s: rollup(
            s, f, never_blank(EntraUser.office_location, unknown=NO_OFFICE), key="office"
        ),
    )

    people: list[dict[str, Any]] = []
    if limit == 0:
        totals = unused_answer
        unused = int(totals.unused or 0)
        never_used = int(totals.never_used or 0)
    else:
        rows = unused_answer
        never_used = 0
        for r in rows:
            last = r.last_used_at
            if last is None:
                never_used += 1
            people.append(
                {
                    "user_id": r.user_id,
                    "name": r.name or r.user_id,
                    "department": r.department,
                    "office": r.office,
                    "job_title": r.job_title,
                    "country": r.country,
                    "conversations_ever": int(r.conversations_ever or 0),
                    "last_used_at": _iso(last),
                    "days_since_last": _days_since(last),
                }
            )
        unused = len(people)
        # Longest-quiet first, and people who have never used it at all above the
        # ones who have lapsed: a licence bought and never once opened is the row
        # somebody came here to find.
        people.sort(
            key=lambda p: (
                0 if p["days_since_last"] is None else 1,
                -(p["days_since_last"] or 0),
                str(p["name"]),
            )
        )

    departments = _with_unused(departments_rows, key="department")
    offices = _with_unused(offices_rows, key="office")

    summary = {
        "licensed": licensed,
        "unused": unused,
        "unused_pct": _pct(unused, licensed),
        "never_used": never_used,
        "lapsed": unused - never_used,
    }
    return {
        "summary": summary,
        "people": people if limit is None else people[:limit],
        "departments": departments,
        "offices": offices,
        # What "used nothing" means on this page right now, so the page can say
        # it in the reader's own words rather than implying a window it has not
        # been given.
        "window": {
            "date_from": _iso(f.date_from),
            "date_to": _iso(f.date_to),
            "all_time": f.date_from is None and f.date_to is None,
        },
    }


def _with_unused(rows: list[dict[str, Any]], *, key: str) -> list[dict[str, Any]]:
    """A rollup re-sorted to put the most unused licences at the top.

    The rollup already knows each group's licence holders and how many of them
    used anything (``api/usage.py::rollup``), so the figure this page is for is
    a subtraction rather than another query. Ranked by it, because a department
    ranked by its adoption percentage puts a two-person department with one
    unused licence above a 300-person one with ninety.
    """
    out = []
    for r in rows:
        unused = max(int(r["licensed"] or 0) - int(r["licensed_active"] or 0) - int(r.get("activity_recorded", 0)), 0)
        out.append({**r, "unused": unused, "unused_pct": _pct(unused, r["licensed"] or 0)})
    out.sort(key=lambda r: (-r["unused"], -(r["licensed"] or 0), str(r[key])))
    return out


LAGGARD_COLUMNS = [
    "Person",
    "Job title",
    "Department",
    "Office",
    "Country",
    "Last used (any app, ever)",
    "Days since",
    "Conversations ever",
]


def laggards_csv(report: dict[str, Any]) -> tuple[list[str], list[list]]:
    """The people with unused licences, as a spreadsheet."""
    return LAGGARD_COLUMNS, [
        [
            p["name"],
            p["job_title"],
            p["department"],
            p["office"],
            p["country"],
            p["last_used_at"],
            p["days_since_last"],
            p["conversations_ever"],
        ]
        for p in report["people"]
    ]


UNUSED_GROUP_COLUMNS = [
    "Licence holders",
    "Used nothing",
    "Share of the group",
    "People who used Copilot",
    "Adoption %",
    "Conversations",
]


def unused_group_csv(
    key: str, first_column: str, rows: list[dict[str, Any]]
) -> tuple[list[str], list[list]]:
    """Unused licences by department or office, as a spreadsheet."""
    return [first_column, *UNUSED_GROUP_COLUMNS], [
        [
            r[key],
            r["licensed"],
            r["unused"],
            r["unused_pct"],
            r["people"],
            r["adoption_pct"],
            r["conversations"],
        ]
        for r in rows
    ]


# --- the one unused-licences finding on Wastage ---------------------------
# Wastage is a Cowork page and stays one: every finding stored in ``findings``
# is about a schedule, a run or an approval, and what wastage means in Copilot
# Chat is an open question (``docs/specs/phase-7-every-app.md`` → *Non-goals*).
# Unused licences is the one all-app answer there that is not a guess, so the
# page carries it as a finding alongside the Cowork ones.
#
# It is shaped from the report :func:`laggards` has already produced rather
# than from a second licence query — acceptance criterion 7d.1. So nothing
# below touches the database, and "counts every Copilot app" is true of it
# because it is true of the report it reads: the population is
# ``licensed_users`` and anybody with a conversation in any app is active
# (:func:`laggards`, and ``api/usage.py::_app_query`` under it).

#: What share of a selection's licences going unused makes this loud. Named
#: here and said on the page in words, like :data:`QUIET_SHARE_OF_AVG`: a
#: threshold the reader cannot see is a threshold they cannot argue with.
UNUSED_HIGH_PCT = 25.0
UNUSED_MEDIUM_PCT = 10.0

#: How many departments the finding names before it stops listing them.
TOP_UNUSED_GROUPS = 3

#: The kind this finding carries. Deliberately not one of the kinds in
#: ``findings``: no row of this kind is ever stored, because it is counted
#: from the licence list when the page asks for it rather than derived from
#: conversations on a schedule (``shared/models.py::Finding``).
UNUSED_LICENCES = "unused_licences"


def unused_licence_finding(report: dict[str, Any]) -> list[dict[str, Any]]:
    """Unused licences as a finding the Wastage page can draw, or nothing.

    Shaped from whatever selection :func:`laggards` was given, so it inherits
    it: narrow the page to Finance and this is Finance's unused licences.

    No names. The counts are here and the people are on *Laggards & pairs*,
    which is where somebody has been admitted to a page of named colleagues
    and told in the same breath what may and may not be done with it
    (``docs/implementation/07-privacy-and-data.md`` → P3). A finding card that
    named people would move that list onto a page with no such warning.

    A list of nought or one, so the route's shape matches
    ``/metrics/findings``: the page concatenates the two and groups them by
    kind, and one payload shape rather than two is one thing to get wrong.
    """
    s = report["summary"]
    unused = int(s["unused"] or 0)
    if not unused:
        # Nothing wasted is not a finding. Every other kind works the same way:
        # a card saying "0 licences unused" is a reader's eye spent on nothing.
        return []
    licensed = int(s["licensed"] or 0)
    never, lapsed = int(s["never_used"] or 0), int(s["lapsed"] or 0)
    share = float(s["unused_pct"] or 0.0)

    # The window this report answered over, in the reader's words rather than
    # as a pair of dates: with no dates chosen "unused" is the harsher and more
    # useful question, and the page should not imply a window it was not given
    # (the module docstring above, and ``laggards()``'s ``window``).
    where = (
        "in anything collected so far"
        if report["window"]["all_time"]
        else "in the dates this page is showing"
    )
    split = []
    if never:
        split.append(f"{never} {'has' if never == 1 else 'have'} never been used once")
    if lapsed:
        split.append(f"{lapsed} {'was' if lapsed == 1 else 'were'} used and went quiet")
    groups = [g for g in report["departments"] if g["unused"]][:TOP_UNUSED_GROUPS]

    detail = (
        f"{unused} of {licensed} Copilot {'licence' if licensed == 1 else 'licences'} "
        f"({share}%) had no Copilot use at all {where}"
        + (f" — {'; '.join(split)}" if split else "")
        + ". Counted across every Microsoft Copilot app, not Cowork alone, so "
        "somebody who uses Copilot Chat every day and has never opened Cowork "
        "is not on this count."
    )
    if groups:
        detail += " Most are in " + ", ".join(
            f"{g['department']} ({g['unused']})" for g in groups
        ) + "."

    return [
        {
            # Stable, like the stored kinds' ids, and constant because there is
            # only ever one of these: the page can key a list on it.
            "finding_id": UNUSED_LICENCES,
            "kind": UNUSED_LICENCES,
            "severity": (
                "high"
                if share >= UNUSED_HIGH_PCT
                else "medium"
                if share >= UNUSED_MEDIUM_PCT
                else "low"
            ),
            # Nobody's finding, on purpose — see the no-names note above.
            "user_id": None,
            "user_name": None,
            "department": None,
            "schedule_id": None,
            "conversation_id": None,
            "headline": "Copilot licences nobody is using",
            "detail": detail,
            "suggestion": (
                "Open Laggards & pairs to see who holds them. Check before you "
                "take one back — somebody may be new, on leave, or doing a job "
                "Copilot does not help with — then either hand the licence to "
                "somebody waiting for one, or introduce a quiet person to the "
                "colleague beside them who is already getting something out of it."
            ),
            "weight": unused,
            "evidence": {
                "licensed": licensed,
                "unused": unused,
                "unused_pct": share,
                "never_used": never,
                "lapsed": lapsed,
                "high_pct": UNUSED_HIGH_PCT,
                "medium_pct": UNUSED_MEDIUM_PCT,
                "departments": [
                    {"department": g["department"], "unused": g["unused"]} for g in groups
                ],
                **report["window"],
            },
            # There is no credit cost to a licence nobody used: a licence is
            # billed by Microsoft per seat, not in Cowork credits, and putting
            # a credit figure here would read as "this many credits wasted".
            "credits": None,
        }
    ]


# --- coaching pairs -------------------------------------------------------

PairMeasure = Literal["prompts", "conversations"]


def _grouping(group_by: str) -> tuple[Any, Any, tuple[Any, Any] | None]:
    """The label to group on, the name to show, and any join it needs.

    Managers are grouped on the manager's **id** and labelled with their name,
    for the reason the leaderboards are: two people in a tenant can share a
    display name, and grouping on the name would merge two unrelated teams and
    then pair somebody with a colleague they have never met.
    """
    if group_by == "office":
        label = never_blank(EntraUser.office_location, unknown=NO_OFFICE)
        return label, label, None
    if group_by == "manager":
        manager = aliased(EntraUser)
        label = func.coalesce(manager.user_id, NO_MANAGER)
        display = func.coalesce(
            func.nullif(func.trim(manager.display_name), ""), NO_MANAGER
        )
        return label, display, (manager, manager.user_id == EntraUser.manager_id)
    label = never_blank(EntraUser.department)
    return label, label, None


async def _members(
    session: AsyncSession,
    f: AppFilter,
    group_by: str,
) -> list[dict[str, Any]]:
    """Every licence holder in the selection, with their use and their group.

    Built outwards from the licence list rather than from the conversations, so
    a licence holder who used nothing is a row with a zero in it. Joined the
    other way round they would simply be absent — and they are the entire point
    of this report.
    """
    label, display, join = _grouping(group_by)
    from api.observed_usage import event_activity_users
    recorded = LicensedUser.user_id.in_(event_activity_users(f))
    activity = (
        _app_query(
            f,
            Conversation.user_id.label("user_id"),
            func.count().label("conversations"),
            func.sum(Conversation.prompt_count).label("prompts"),
            func.max(Conversation.last_activity_at).label("last_used_at"),
        )
        .group_by(Conversation.user_id)
        .subquery()
    )
    from api.observed_usage import active, prompt_population
    if await active(session):
        p = prompt_population(f, usage_rules=False)
        activity = select(p.c.user_id, func.count(func.distinct(p.c.conversation_id)).label("conversations"),
            func.count().label("prompts"), func.max(p.c.report_at).label("last_used_at")) \
            .group_by(p.c.user_id).subquery()
    q = (
        select(
            LicensedUser.user_id.label("user_id"),
            EntraUser.display_name.label("name"),
            EntraUser.job_title.label("job_title"),
            EntraUser.department.label("department"),
            label.label("group_id"),
            display.label("group_name"),
            func.coalesce(activity.c.conversations, 0).label("conversations"),
            func.coalesce(activity.c.prompts, 0).label("prompts"),
            activity.c.last_used_at.label("last_used_at"),
            recorded.label("activity_recorded"),
        )
        .select_from(LicensedUser)
        .outerjoin(EntraUser, EntraUser.user_id == LicensedUser.user_id)
    )
    if join is not None:
        q = q.outerjoin(*join)
    q = q.outerjoin(activity, activity.c.user_id == LicensedUser.user_id)
    conds = _people_conditions(f)
    if conds:
        q = q.where(*conds)
    rows = (await session.execute(q)).all()
    return [
        {
            "user_id": str(r.user_id),
            "name": r.name or str(r.user_id),
            "job_title": r.job_title,
            "department": r.department,
            "group_id": str(r.group_id),
            "group_name": str(r.group_name or r.group_id),
            "conversations": int(r.conversations or 0),
            "prompts": int(r.prompts or 0),
            "last_used_at": _iso(r.last_used_at),
            "activity_recorded": bool(r.activity_recorded) and not r.conversations,
        }
        for r in rows
    ]


def _pair_group(members: list[dict[str, Any]], metric: PairMeasure) -> dict[str, Any]:
    """One group's coaches, its quiet people, and who to put with whom.

    A coach is one of the group's busiest people who used *something*; a quiet
    person is anybody below half the group's average, which includes everybody
    on nothing at all. Matching is a rotation through the coaches with a cap of
    :data:`MAX_PER_COACH` each, so a team with one active person does not
    produce twenty rows all naming them. Anybody left over after that is
    counted, not paired: "there is nobody spare in this team to show them" is a
    true thing worth saying and a fake pairing is not.
    """
    licensed = len(members)
    active = sum(m["conversations"] > 0 for m in members)
    total = sum(m[metric] for m in members)
    average = total / licensed if licensed else 0.0
    threshold = average * QUIET_SHARE_OF_AVG
    ranked = sorted(members, key=lambda m: (-m[metric], m["name"], m["user_id"]))
    coaches = [m for m in ranked if m[metric] > 0][:TOP_COACHES]
    coach_ids = {c["user_id"] for c in coaches}
    quiet = sorted(
        (
            m
            for m in ranked
            if m["user_id"] not in coach_ids and m[metric] < threshold and not m.get("activity_recorded", False)
        ),
        key=lambda m: (m[metric], m["name"], m["user_id"]),
    )

    room = {c["user_id"]: MAX_PER_COACH for c in coaches}
    pairs: list[dict[str, Any]] = []
    unpaired = 0
    turn = 0
    for learner in quiet:
        coach = None
        for _ in range(len(coaches)):
            candidate = coaches[turn % len(coaches)]
            turn += 1
            if room[candidate["user_id"]] > 0 and candidate[metric] > learner[metric]:
                room[candidate["user_id"]] -= 1
                coach = candidate
                break
        if coach is None:
            unpaired += 1
            continue
        pairs.append(
            {
                "user_id": learner["user_id"],
                "name": learner["name"],
                "job_title": learner["job_title"],
                "department": learner["department"],
                "conversations": learner["conversations"],
                "prompts": learner["prompts"],
                "last_used_at": learner["last_used_at"],
                "coach_user_id": coach["user_id"],
                "coach_name": coach["name"],
                "coach_job_title": coach["job_title"],
                "coach_department": coach["department"],
                "coach_conversations": coach["conversations"],
                "coach_prompts": coach["prompts"],
                "coach_last_used_at": coach["last_used_at"],
                "gap": coach[metric] - learner[metric],
            }
        )

    return {
        "group": members[0]["group_name"],
        "group_id": members[0]["group_id"],
        "licensed": licensed,
        "active": active,
        "adoption_pct": _pct(active, licensed),
        "conversations": sum(m["conversations"] for m in members),
        "prompts": sum(m["prompts"] for m in members),
        "average": _round(average),
        "threshold": _round(threshold),
        "coaches": [
            {
                "user_id": c["user_id"],
                "name": c["name"],
                "conversations": c["conversations"],
                "prompts": c["prompts"],
            }
            for c in coaches
        ],
        "pairs": pairs,
        "quiet": len(quiet),
        "unpaired": unpaired,
    }


async def coaching_pairs(
    session: AsyncSession,
    *,
    f: AppFilter,
    group_by: str = "department",
    metric: PairMeasure = "conversations",
    find_user: str = "",
) -> dict[str, Any]:
    """Quiet people matched with a busy colleague in the same group.

    ``group_by`` is a department, a manager's team or an office. Three kinds of
    bucket are not paired, each counted and said on the page rather than
    dropped: one below the administrator's minimum group size, one where nobody
    used anything — there is no colleague in it to learn from, and its place is
    the unused-licences table above — and the :data:`UNGROUPED` bucket, which is
    not a group of colleagues at all.
    """
    if group_by not in GROUPINGS:
        group_by = "department"
    min_group = await min_group_size(session)
    members = await _members(session, f, group_by)
    search = find_user.strip().casefold()

    buckets: dict[str, list[dict[str, Any]]] = {}
    for m in members:
        buckets.setdefault(m["group_id"], []).append(m)

    # Every bucket ends up in exactly one of these, so the figures under the
    # table account for all of them: a group silently missing from both the
    # table and the reasons is a department somebody will ask about.
    groups: list[dict[str, Any]] = []
    small_groups = 0
    groups_without_a_coach = 0
    groups_with_nobody_quiet = 0
    ungrouped = 0
    for group_id, rows in buckets.items():
        if group_id == UNGROUPED[group_by]:
            ungrouped = len(rows)
            continue
        if len(rows) < min_group:
            small_groups += 1
            continue
        if not any(r[metric] for r in rows):
            groups_without_a_coach += 1
            continue
        group = _pair_group(rows, metric)
        if not (group["pairs"] or group["quiet"]):
            groups_with_nobody_quiet += 1
            continue
        groups.append(group)
    # Most to act on first: the groups with the most pairs to make, then the
    # most quiet people, then the busiest.
    groups.sort(
        key=lambda g: (-len(g["pairs"]), -g["quiet"], -g[metric], g["group"], g["group_id"])
    )

    # Search finds a pair without reconstituting a smaller group from its names.
    visible_groups = groups
    if search:
        visible_groups = []
        for group in groups:
            matches = [
                p for p in group["pairs"]
                if search in p["name"].casefold() or search in p["coach_name"].casefold()
            ]
            if matches:
                visible_groups.append({**group, "pairs": matches})

    return {
        "group_by": group_by,
        "metric": metric,
        "min_group": min_group,
        "quiet_share_pct": QUIET_SHARE_OF_AVG * 100,
        "max_per_coach": MAX_PER_COACH,
        "summary": {
            "licensed": len(members),
            "groups": len(groups),
            "licensed_groups": len(buckets) - int(UNGROUPED[group_by] in buckets),
            "groups_with_pairs": sum(bool(g["pairs"]) for g in groups),
            "leaders": sum(len(g["coaches"]) for g in groups),
            "pairs": sum(len(g["pairs"]) for g in groups),
            "quiet": sum(g["quiet"] for g in groups),
            "unpaired": sum(g["unpaired"] for g in groups),
            "small_groups": small_groups,
            "groups_without_a_coach": groups_without_a_coach,
            "groups_with_nobody_quiet": groups_with_nobody_quiet,
            "ungrouped": ungrouped,
            "activity_recorded": sum(bool(m.get("activity_recorded")) for m in members),
        },
        "groups": visible_groups,
    }


#: What the group column is called, per grouping.
PAIR_GROUP_HEADER = {
    "department": "Department",
    "manager": "Team (manager)",
    "office": "Office",
}


def pairs_csv(report: dict[str, Any]) -> tuple[list[str], list[list]]:
    """Every pair, flat, one row each — the shape a spreadsheet can sort."""
    metric = report["metric"]
    header = [
        PAIR_GROUP_HEADER.get(report["group_by"], "Group"),
        "Person",
        f"Their {metric}",
        "Their last use",
        "Suggested colleague",
        f"Their colleague's {metric}",
        "Gap",
        "Group average",
        "Their job title",
        "Their department",
        "Their colleague's job title",
        "Their colleague's department",
        "Their colleague's last use",
    ]
    rows = [
        [
            g["group"],
            p["name"],
            p[metric],
            p["last_used_at"],
            p["coach_name"],
            p[f"coach_{metric}"],
            p["gap"],
            g["average"],
            p["job_title"],
            p["department"],
            p["coach_job_title"],
            p["coach_department"],
            p["coach_last_used_at"],
        ]
        for g in report["groups"]
        for p in g["pairs"]
    ]
    return header, rows
