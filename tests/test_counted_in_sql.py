"""Issue #93, wave 2: four pages that counted in Python now count in SQL.

Every test here is a pair. A **parity** test recomputes the figure the way the
old code did — in Python, from the rows it used to fetch — and asserts the new
answer is the same one, so that "no figure moves" is measured rather than
asserted. A **shape** test compiles the statement against the *PostgreSQL*
dialect and says what must and must not be in the SQL, each with a control that
fails the other way, because the parity tests pass just as well on the old code:
they are what proves nothing moved, and the shape tests are what proves the work
moved into the database.

The shape tests compile for PostgreSQL deliberately. Deployment is
``postgres:16`` and the suite is SQLite, and the two disagree about exactly the
thing being changed here — PostgreSQL matches ``GROUP BY`` to the select list by
expression object and refuses a rebuilt copy, where SQLite accepts it
(``api/usage.py::PROMPT_ORIGIN``). Compiling for the dialect that is strict is
the only way this suite can see that.

Statements are captured by handing the product function a passthrough recorder
instead of the session — ``execute``, ``scalar``, ``scalars`` and ``stream`` are
noted and everything else is delegated — so what is compiled is the statement
object the product actually built, not a copy of it written here.
"""
from __future__ import annotations

import importlib.util
import tracemalloc
from collections import Counter
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import func, or_, select
from sqlalchemy.dialects import postgresql

from api import laggards, usage
from api.metrics import _iso, _people_conditions
from api.routers import admin
from api.usage import AppFilter, _app_query
from shared.models import (
    Conversation,
    ConversationAnalysis,
    ConversationAudit,
    ConversationInsight,
    EntraUser,
    LicensedUser,
    Message,
)
from tests._payloads import BIZCHAT
from tests.test_usage import _conversation
from worker import opportunities

AT = datetime(2026, 10, 2, 9, 0, tzinfo=timezone.utc)
LONG_AGO = datetime(2026, 8, 5, 9, 0, tzinfo=timezone.utc)
SEPTEMBER = date(2026, 9, 1)


# --- capturing and compiling what the product asked ------------------------
class Recorder:
    """A session that remembers the statements it was given.

    A proxy rather than a monkeypatch of :class:`AsyncSession`: the product
    code is handed this object, so every statement captured is the one it built
    — and anything it does with the session that is not a query (``get``,
    ``commit``) still reaches the real one through ``__getattr__``.
    """

    def __init__(self, session) -> None:
        self._session = session
        self.calls: list[tuple[str, object]] = []

    @property
    def statements(self) -> list[object]:
        return [stmt for _kind, stmt in self.calls]

    @property
    def kinds(self) -> list[str]:
        return [kind for kind, _stmt in self.calls]

    async def execute(self, stmt, *args, **kwargs):
        self.calls.append(("execute", stmt))
        return await self._session.execute(stmt, *args, **kwargs)

    async def scalar(self, stmt, *args, **kwargs):
        self.calls.append(("scalar", stmt))
        return await self._session.scalar(stmt, *args, **kwargs)

    async def scalars(self, stmt, *args, **kwargs):
        self.calls.append(("scalars", stmt))
        return await self._session.scalars(stmt, *args, **kwargs)

    async def stream(self, stmt, *args, **kwargs):
        self.calls.append(("stream", stmt))
        return await self._session.stream(stmt, *args, **kwargs)

    def __getattr__(self, name):
        return getattr(self._session, name)


def pg(stmt) -> str:
    """One statement as the SQL PostgreSQL would be asked to plan."""
    return str(
        stmt.compile(dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True})
    )


def matching(recorder: Recorder, *needles: str) -> list[str]:
    """Every captured statement, as PostgreSQL SQL, containing all ``needles``."""
    return [s for s in (pg(st) for st in recorder.statements) if all(n in s for n in needles)]


def counts_of(recorder: Recorder, table: str) -> list[str]:
    """The captured ``count(*)`` statements whose own ``FROM`` is ``table``.

    By the first table named, not by a substring: the awaiting-analysis count
    mentions ``conversation_analysis`` inside a subquery and is wave 3's, so a
    naive search would pick it up and this would be asserting about a statement
    nothing here changed.
    """
    out = []
    for sql in (pg(st) for st in recorder.statements):
        head, _, rest = sql.partition("FROM ")
        if head.strip().startswith("SELECT count(*)") and rest.split()[:1] == [table]:
            out.append(sql)
    return out


# --- the engagement chart (api/usage.py::_engagement) ----------------------
async def _bands(session) -> None:
    """Licence holders with 1, 4, 5, 9 and 10 conversations each.

    The counts sit on the band boundaries on purpose — 4 and 5, 9 and 10 — so a
    ``CASE`` whose comparisons are off by one is a different answer from the
    Python loop's ``break``. One licence holder used nothing, and one busy
    person holds no licence: activity is not adoption, so they belong to
    different halves of this chart.
    """
    counts = {"one": 1, "four": 4, "five": 5, "nine": 9, "ten": 10}
    holders = [*counts, "quiet"]
    session.add_all(
        [
            EntraUser(
                user_id=u, display_name=f"Finance Person {u}", department="Finance", country="AU"
            )
            for u in holders
        ]
    )
    session.add_all([LicensedUser(user_id=u) for u in holders])
    session.add(
        EntraUser(
            user_id="unlicensed", display_name="Sales Person", department="Sales", country="AU"
        )
    )
    await session.flush()
    for user, n in counts.items():
        for i in range(n):
            await _conversation(session, f"{user}-{i}", user_id=user, app_class=BIZCHAT)
    await _conversation(session, "unlicensed-0", user_id="unlicensed", app_class=BIZCHAT)
    await session.commit()


async def _engagement_the_old_way(
    session, f: AppFilter, *, licensed: int, licensed_active: int
) -> list[dict]:
    """The bands as :func:`api.usage._engagement` built them before issue #93.

    One row per person out of the database and the banding done here, first
    match wins. Recomputed rather than hard-coded: a hard-coded expectation
    would pin whatever this test's author believed, and what has to be pinned is
    that the new answer is the *old* one.
    """
    rows = (
        await session.execute(
            _app_query(f, Conversation.user_id, func.count()).group_by(Conversation.user_id)
        )
    ).all()
    tally = {label: {"people": 0, "conversations": 0} for *_, label in usage.BUCKETS}
    for _user_id, n in rows:
        for low, high, label in usage.BUCKETS:
            if n >= low and (high is None or n <= high):
                tally[label]["people"] += 1
                tally[label]["conversations"] += n
                break
    out = []
    if licensed:
        out.append(
            {
                "bucket": usage.NONE_BUCKET,
                "people": max(licensed - licensed_active, 0),
                "conversations": 0,
            }
        )
    out += [{"bucket": label, **tally[label]} for *_, label in usage.BUCKETS]
    return out


@pytest.mark.asyncio
async def test_the_bands_counted_in_sql_are_the_bands_counted_in_python(session):
    """Three selections, because the banding is only half of it: the filters
    have to reach the inner count, and the licence pair has to stay the one the
    summary above the chart used."""
    await _bands(session)

    for f in (
        AppFilter(),
        AppFilter(departments=["Finance"]),
        # Nobody in Sales holds a licence, so there is no "None" row at all —
        # the band only appears when there is a denominator for it.
        AppFilter(departments=["Sales"]),
        AppFilter(date_from=date(2026, 10, 1)),
    ):
        licensed, active = await usage._licensed(session, f)
        new = await usage._engagement(session, f, licensed=licensed, licensed_active=active)
        old = await _engagement_the_old_way(
            session, f, licensed=licensed, licensed_active=active
        )
        assert new == old, f"the bands moved for {f}"

    # And the figures the page itself reports, through the real report function.
    report = await usage.usage_report(session, f=AppFilter())
    bands = {b["bucket"]: b for b in report["engagement"]}
    assert bands["None"]["people"] == 1  # one licence holder used nothing
    assert bands["1–4"]["people"] == 3  # 1, 4 and the person with no licence
    assert bands["1–4"]["conversations"] == 6
    assert bands["5–9"]["people"] == 2 and bands["5–9"]["conversations"] == 14
    assert bands["10–19"]["people"] == 1 and bands["10–19"]["conversations"] == 10


@pytest.mark.asyncio
async def test_a_band_nobody_is_in_is_still_a_row(session):
    """"Nobody at all is in 50 or more" is a reading somebody came for, and the
    database sends no row for an empty group. The order is the chart's too:
    the people who used nothing first, then the bands as declared."""
    await _bands(session)

    bands = (await usage.usage_report(session, f=AppFilter()))["engagement"]
    assert [b["bucket"] for b in bands] == ["None", "1–4", "5–9", "10–19", "20–49", "50 or more"]
    empty = {b["bucket"]: b for b in bands}["50 or more"]
    assert empty == {"bucket": "50 or more", "people": 0, "conversations": 0}


@pytest.mark.asyncio
async def test_the_engagement_chart_asks_one_grouped_question(session):
    """One statement, and the banding inside it.

    The control is the statement the old code ran: it is a perfectly good query
    that returns one row per person, and it contains no ``CASE`` — so an
    assertion that passes on both would be pinning nothing.
    """
    await _bands(session)
    f = AppFilter()
    recorder = Recorder(session)
    licensed, active = await usage._licensed(session, f)
    await usage._engagement(recorder, f, licensed=licensed, licensed_active=active)

    # One bounded revision-pointer lookup selects the legacy/canonical path;
    # the actual band calculation remains exactly one grouped SQL statement.
    assert len(recorder.statements) == 2, "one control lookup plus one aggregate, never one per person"
    assert "usage_control.active_revision" in pg(recorder.statements[0])
    assert "GROUP BY" not in pg(recorder.statements[0])
    sql = pg(recorder.statements[1])
    # The banding happens in the database…
    assert "CASE WHEN" in sql
    assert "'50 or more'" in sql
    # …and is grouped by the same expression it selects, which is what
    # PostgreSQL requires and what a rebuilt copy of the CASE would fail.
    assert "GROUP BY CASE WHEN" in sql
    assert sql.count("CASE WHEN (anon_1.n >= 1 AND anon_1.n <= 4)") == 2
    # Two levels of counting, both of them in SQL.
    assert "GROUP BY conversations.user_id" in sql
    assert "count(*) AS people" in sql
    assert "coalesce(sum(anon_1.n), 0)" in sql

    control = pg(
        _app_query(f, Conversation.user_id, func.count()).group_by(Conversation.user_id)
    )
    assert "CASE WHEN" not in control
    assert "GROUP BY CASE WHEN" not in control
    assert "GROUP BY conversations.user_id" in control


# --- the Administration page's two counts (api/routers/admin.py) ----------
async def _admin_world(session) -> None:
    """Three conversations held, and rows about two that are not.

    An analysis row outlives the conversation it was about, which is why both
    counts carry a guard at all: without one the page reads higher than the
    conversation count above it.
    """
    for cid in ("held-1", "held-2", "held-3"):
        await _conversation(session, cid, user_id="alice", app_class=BIZCHAT)
    session.add_all(
        [
            ConversationAnalysis(conversation_id="held-1", status="ok"),
            ConversationAnalysis(conversation_id="held-2", status="ok"),
            ConversationAnalysis(conversation_id="held-3", status="failed"),
            ConversationAnalysis(conversation_id="collected-then-deleted", status="ok"),
            ConversationAudit(conversation_id="held-1", records=1),
            ConversationAudit(conversation_id="held-2", records=1),
            ConversationAudit(conversation_id="also-deleted", records=1),
        ]
    )
    await session.commit()


@pytest.mark.asyncio
async def test_the_overview_counts_are_the_ones_the_in_subquery_gave(session):
    await _admin_world(session)

    data = (await admin.overview(session))["data"]

    old_analysed = await session.scalar(
        select(func.count()).select_from(ConversationAnalysis).where(
            ConversationAnalysis.status == "ok",
            ConversationAnalysis.conversation_id.in_(select(Conversation.conversation_id)),
        )
    )
    old_enriched = await session.scalar(
        select(func.count()).select_from(ConversationAudit).where(
            ConversationAudit.conversation_id.in_(select(Conversation.conversation_id))
        )
    )
    assert data["tasks_analysed"] == old_analysed
    assert data["conversations_enriched"] == old_enriched
    # Not a pair of numbers that would agree whatever the guard did: one
    # analysis row and one audit row are about conversations no longer held, and
    # a third analysis row failed.
    assert data["tasks_analysed"] == 2
    assert data["conversations_enriched"] == 2
    assert data["tasks_analysed"] <= data["conversations"]


@pytest.mark.asyncio
async def test_the_overview_asks_whether_the_conversation_is_still_here(session):
    """Correlated ``EXISTS``, not ``IN`` over every conversation id in the
    tenant. Same question, same answer, and it stops at the first matching row
    instead of building a quarter of a million ids for each of two counts."""
    await _admin_world(session)
    recorder = Recorder(session)
    await admin.overview(recorder)

    analysed = counts_of(recorder, "conversation_analysis")
    enriched = counts_of(recorder, "conversation_audit")
    assert len(analysed) == 1 and len(enriched) == 1
    for sql in (*analysed, *enriched):
        assert "EXISTS (SELECT" in sql
        assert "IN (SELECT" not in sql
    assert "conversation_analysis.status = 'ok'" in analysed[0]

    # The control: the shape these two had, which the assertion above refuses.
    control = pg(
        select(func.count()).select_from(ConversationAudit).where(
            ConversationAudit.conversation_id.in_(select(Conversation.conversation_id))
        )
    )
    assert "IN (SELECT" in control
    assert "EXISTS (SELECT" not in control


# --- the awaiting-analysis count (api/routers/admin.py) --------------------
#: What ``ix_messages_typed_prompt`` actually indexes, loaded from the migration
#: that creates it rather than restated here — the whole point of the tests
#: below is that two copies of this condition drift apart silently.
_INDEX_SPEC = importlib.util.spec_from_file_location(
    "migration_0026",
    Path(__file__).resolve().parents[1] / "alembic" / "versions" / "0026_typed_prompt_index.py",
)
assert _INDEX_SPEC and _INDEX_SPEC.loader
_INDEX_MIGRATION = importlib.util.module_from_spec(_INDEX_SPEC)
_INDEX_SPEC.loader.exec_module(_INDEX_MIGRATION)
_INDEX_PREDICATE = _INDEX_MIGRATION.PREDICATE


@pytest.mark.asyncio
async def test_the_awaiting_count_asks_the_question_the_index_was_built_for(session):
    """The wording has to be the index's wording, and there is only one of it.

    ``ix_messages_typed_prompt`` (migration 0026) is a partial index over the
    rows the typed-prompt test accepts. A planner decides a partial index
    applies by matching the query's expression against the index's, so the same
    question written a different way does not use it — and this page used to
    write it a different way, which cost it 5.9 of its 6.1 seconds on the
    25,000-person load test. Nothing failed; it was just slow. So the guard is
    on the wording.
    """
    await _admin_world(session)
    recorder = Recorder(session)
    await admin.overview(recorder)

    typed = [s for s in (pg(st) for st in recorder.statements) if "messages.prompt_origin" in s]
    assert len(typed) == 1, "the typed-prompt test is asked by exactly one statement"
    sql = typed[0]

    # The index's own predicate, read out of the migration rather than restated
    # here, so the two cannot drift apart without this failing.
    assert "coalesce(prompt_origin, 'typed') <> 'system'" in _INDEX_PREDICATE
    # ``<>`` and ``!=`` are the same operator; PostgreSQL compares parsed
    # expressions, not the text, so the rendering difference is immaterial and
    # the ``coalesce`` is not.
    assert "coalesce(messages.prompt_origin, 'typed') != 'system'" in sql
    assert "messages.kind = 'prompt'" in sql
    assert "messages.text IS NOT NULL" in sql

    # The control: the wording this page used to carry. Same meaning, same
    # answer, no index.
    control = pg(
        select(func.count()).select_from(Conversation).where(
            select(Message.conversation_id).where(
                Message.conversation_id == Conversation.conversation_id,
                or_(Message.prompt_origin.is_(None), Message.prompt_origin != "system"),
            ).exists()
        )
    )
    assert "messages.prompt_origin IS NULL" in control
    assert "coalesce(messages.prompt_origin" not in control
    assert "messages.prompt_origin IS NULL" not in sql


@pytest.mark.asyncio
async def test_the_awaiting_count_is_two_counts_added_up(session):
    """Two conjunctions summed, not one ``OR`` over both.

    An ``EXISTS`` underneath an ``OR`` is one PostgreSQL will not convert into
    a semi-join, so it re-ran the typed-prompt test once per conversation —
    637,267 times on the load test, even with the index in place. Split into
    two counts the planner uses the index on each half, which took the count
    from 5.53 s to 1.51 s.

    The halves are the two sides of one condition that is never NULL, so this
    is the same number rather than an approximation of it; that it *is* the
    same number is measured in
    ``tests/test_cowork_only.py::test_waiting_to_be_analysed_is_what_the_next_run_would_pick_up``,
    which compares the figure against what the next run would actually collect.
    """
    await _admin_world(session)
    recorder = Recorder(session)
    await admin.overview(recorder)

    sql = [s for s in (pg(st) for st in recorder.statements) if "messages.prompt_origin" in s][0]
    assert sql.startswith("SELECT (SELECT count(*)"), sql[:120]
    assert sql.count("SELECT count(*)") == 2
    # Once, in the half it belongs to — not in both, and not beside the
    # schedule-setup test under an OR.
    assert sql.count("EXISTS (SELECT messages.message_id") == 1

    # The control: the shape it had, which these assertions refuse.
    control = pg(
        select(func.count()).select_from(Conversation).where(
            or_(
                Conversation.first_prompt_id.is_(None),
                select(Message.conversation_id).where(
                    Message.conversation_id == Conversation.conversation_id
                ).exists(),
            )
        )
    )
    assert not control.startswith("SELECT (SELECT count(*)")
    assert control.count("SELECT count(*)") == 1


# --- unused licences (api/laggards.py::laggards) ---------------------------
async def _licence_holder(session, user_id: str, name: str, department: str) -> None:
    session.add(
        EntraUser(
            user_id=user_id,
            display_name=name,
            department=department,
            office_location="Melbourne",
            job_title="Analyst",
            country="Australia",
        )
    )
    session.add(LicensedUser(user_id=user_id))


async def _laggards_world(session) -> None:
    """Six licence holders, each a different shape the join has to get right.

    * ``never`` has no conversation at all — the row this report exists for.
    * ``no-stamp`` has one, in August, whose ``last_activity_at`` is null.
      ``conversations.last_activity_at`` is nullable, so this person has
      history and no last use, and "never used it once" has to be *last use is
      blank* rather than *has no conversations* or the two paths through
      :func:`api.laggards.laggards` disagree about them.
    * ``lapsed`` used Copilot in August and nothing since.
    * ``active`` used it inside the selection, so is on no list.
    * ``pilot``'s only conversation is marked as test activity, which is not
      activity anywhere else in the product.
    * ``no-name`` holds a licence and is not in the directory.
    """
    await _licence_holder(session, "never", "Nita Alvarez", "Archive")
    await _licence_holder(session, "no-stamp", "Omar Haddad", "Archive")
    await _licence_holder(session, "lapsed", "Pia Lindgren", "Operations")
    await _licence_holder(session, "active", "Quinn Osei", "Operations")
    await _licence_holder(session, "pilot", "Rosa Bianchi", "Operations")
    session.add(LicensedUser(user_id="no-name"))
    await session.flush()

    await _conversation(session, "no-stamp-1", user_id="no-stamp", app_class=BIZCHAT, at=LONG_AGO)
    stamped = await session.get(Conversation, "no-stamp-1")
    stamped.last_activity_at = None
    await _conversation(session, "lapsed-1", user_id="lapsed", app_class=BIZCHAT, at=LONG_AGO)
    await _conversation(session, "active-1", user_id="active", app_class=BIZCHAT, at=AT)
    await _conversation(session, "pilot-1", user_id="pilot", app_class=BIZCHAT, at=AT)
    insight = await session.get(ConversationInsight, "pilot-1")
    if insight is None:
        insight = ConversationInsight(conversation_id="pilot-1")
        session.add(insight)
    insight.excluded = True
    await session.commit()


async def _laggards_the_old_way(session, f: AppFilter) -> tuple[list[dict], int, int]:
    """The people and the two counts, joined in Python as they were before #93.

    ``ever`` was fetched whole — one row for every person in the tenant who has
    ever used any Copilot app — and matched to the licence list in a loop here.
    """
    ever_q = select(
        Conversation.user_id,
        func.max(Conversation.last_activity_at),
        func.count(),
    ).select_from(Conversation)
    if not f.include_excluded:
        ever_q = ever_q.outerjoin(
            ConversationInsight,
            ConversationInsight.conversation_id == Conversation.conversation_id,
        ).where(func.coalesce(ConversationInsight.excluded, False).is_(False))
    ever = {
        user_id: (last, n)
        for user_id, last, n in (await session.execute(ever_q.group_by(Conversation.user_id))).all()
    }

    active = _app_query(f, Conversation.user_id).distinct().correlate(None)
    q = (
        select(
            LicensedUser.user_id,
            EntraUser.display_name,
            EntraUser.department,
            EntraUser.office_location,
            EntraUser.job_title,
            EntraUser.country,
        )
        .select_from(LicensedUser)
        .outerjoin(EntraUser, EntraUser.user_id == LicensedUser.user_id)
        .where(LicensedUser.user_id.not_in(active))
    )
    conds = _people_conditions(f)
    if conds:
        q = q.where(*conds)

    people: list[dict] = []
    never_used = 0
    for user_id, name, department, office, job_title, country in (
        await session.execute(q)
    ).all():
        last, n = ever.get(user_id, (None, 0))
        if last is None:
            never_used += 1
        people.append(
            {
                "user_id": user_id,
                "name": name or user_id,
                "department": department,
                "office": office,
                "job_title": job_title,
                "country": country,
                "conversations_ever": int(n or 0),
                "last_used_at": _iso(last),
                "days_since_last": laggards._days_since(last),
            }
        )
    people.sort(
        key=lambda p: (
            0 if p["days_since_last"] is None else 1,
            -(p["days_since_last"] or 0),
            str(p["name"]),
        )
    )
    return people, len(people), never_used


@pytest.mark.asyncio
async def test_the_unused_licence_rows_are_the_ones_python_joined(session):
    await _laggards_world(session)

    for f in (
        AppFilter(),
        AppFilter(date_from=SEPTEMBER),
        AppFilter(departments=["Operations"]),
        AppFilter(include_excluded=True),
    ):
        people, unused, never_used = await _laggards_the_old_way(session, f)
        report = await laggards.laggards(session, f=f, limit=None)
        assert report["people"] == people, f"the rows moved for {f}"
        assert report["summary"]["unused"] == unused
        assert report["summary"]["never_used"] == never_used
        assert report["summary"]["lapsed"] == unused - never_used

    # The figures themselves, on the selection where every shape in the fixture
    # is visible at once.
    windowed = await laggards.laggards(session, f=AppFilter(date_from=SEPTEMBER), limit=None)
    rows = {p["name"]: p for p in windowed["people"]}
    assert set(rows) == {"Nita Alvarez", "Omar Haddad", "Pia Lindgren", "Rosa Bianchi", "no-name"}
    assert rows["Nita Alvarez"]["conversations_ever"] == 0
    # History, and no last use: the nullable column, counted as never used.
    assert rows["Omar Haddad"]["conversations_ever"] == 1
    assert rows["Omar Haddad"]["last_used_at"] is None
    assert rows["Pia Lindgren"]["last_used_at"].startswith("2026-08-05")
    # Test activity is not activity, so the pilot's last use is blank too.
    assert rows["Rosa Bianchi"]["conversations_ever"] == 0
    assert windowed["summary"]["never_used"] == 4
    assert windowed["summary"]["lapsed"] == 1


@pytest.mark.asyncio
async def test_the_counts_the_wastage_page_asks_for_agree_with_the_list(session):
    """``limit=0`` builds no rows at all, so its two counts come from a second
    query — and a second definition of "never used it once" is how a page comes
    to show a total that disagrees with the list under it. ``no-stamp`` is the
    row that tells them apart: ``NOT EXISTS`` over conversations would call them
    lapsed, and the maximum of a nullable column calls them never used."""
    await _laggards_world(session)

    for f in (AppFilter(), AppFilter(date_from=SEPTEMBER), AppFilter(departments=["Archive"])):
        listed = await laggards.laggards(session, f=f, limit=None)
        counted = await laggards.laggards(session, f=f, limit=0)
        assert counted["summary"] == listed["summary"], f"the counts moved for {f}"
        assert counted["people"] == []
        # The rollups under the table are not built from the rows, so they are
        # the same either way as well.
        assert counted["departments"] == listed["departments"]
        assert counted["offices"] == listed["offices"]
        assert counted["window"] == listed["window"]

    # And the finding on the Wastage page, which is the caller that asks for 0.
    finding = laggards.unused_licence_finding(
        await laggards.laggards(session, f=AppFilter(date_from=SEPTEMBER), limit=0)
    )[0]
    assert finding["evidence"]["never_used"] == 4
    assert finding["evidence"]["lapsed"] == 1


@pytest.mark.asyncio
async def test_the_unused_list_is_one_joined_question(session):
    """The last use and the conversation count arrive on the same row as the
    licence holder they belong to. Fetched separately they were a dictionary of
    every person in the tenant who has ever used any Copilot app, built to look
    up a few hundred."""
    await _laggards_world(session)
    recorder = Recorder(session)
    await laggards.laggards(recorder, f=AppFilter(), limit=1000)

    # The population statement is the one with the "no activity" test in it;
    # the rollups below the table also read ``licensed_users``.
    population = matching(recorder, "licensed_users", "NOT IN (SELECT DISTINCT")
    assert len(population) == 1
    sql = population[0]
    assert "LEFT OUTER JOIN (SELECT" in sql
    assert "max(conversations.last_activity_at)" in sql
    assert "GROUP BY conversations.user_id" in sql
    assert "entra_users.display_name" in sql

    # The control: what was fetched before was this, on its own, and it does not
    # know licence holders exist.
    control = pg(
        select(
            Conversation.user_id,
            func.max(Conversation.last_activity_at),
            func.count(),
        ).select_from(Conversation).group_by(Conversation.user_id)
    )
    assert "licensed_users" not in control
    assert "max(conversations.last_activity_at)" in control


@pytest.mark.asyncio
async def test_a_page_that_draws_no_list_fetches_nobody(session):
    """The Wastage route wants two counts and draws no table. Asking for the
    columns anyway is a quarter of a million rows of names on a large tenant,
    built to be thrown away."""
    await _laggards_world(session)

    counted = Recorder(session)
    await laggards.laggards(counted, f=AppFilter(), limit=0)
    population = matching(counted, "licensed_users", "NOT IN (SELECT DISTINCT")
    assert len(population) == 1
    # Canonical CTE definitions can carry a display column internally, but the
    # count-only request must never select/fetch that column for a person.
    statement = next(stmt for stmt in counted.statements if pg(stmt) == population[0])
    assert not any(column.shares_lineage(EntraUser.display_name) for column in statement.selected_columns)
    assert "count(*) AS unused" in population[0]
    # Still the same question of the same nullable column as the row loop.
    assert "last_used_at IS NULL" in population[0]

    listed = Recorder(session)
    await laggards.laggards(listed, f=AppFilter(), limit=1000)
    assert "entra_users.display_name" in matching(
        listed, "licensed_users", "NOT IN (SELECT DISTINCT"
    )[0]


# --- the use-case tally (worker/opportunities.py) --------------------------
async def _padding(session, prefix: str, conversations: int) -> None:
    """Conversations that cannot change the tally, each carrying a kilobyte.

    None of them has an analysis row, so :func:`worker.opportunities.resolve`
    returns ``None`` and :func:`worker.opportunities._accumulate` drops them
    before it reads anything else — which is what makes them a measurement of
    how much is *fetched* rather than of how much is counted. The bulk is in
    ``app_name``, a column the tally never reads for these rows, the same trick
    ``tests/test_derive.py`` uses for issue #94.
    """
    bulk = "An app this organisation has never heard of. " * 23
    for start in range(0, conversations, 500):
        session.add_all(
            [
                Conversation(
                    conversation_id=f"{prefix}-{i}",
                    user_id="bob",
                    app_name=f"{i}-{bulk}",
                    is_cowork=False,
                )
                for i in range(start, min(start + 500, conversations))
            ]
        )
        await session.commit()


@pytest.mark.asyncio
async def test_the_use_case_tally_does_not_grow_with_history(session):
    """Issue #93: twenty-two columns for every conversation in the tenant, all
    of it in memory before anything was counted.

    More than twice the history must not move what the pass allocates, and must
    not move a single figure it reports. The figures alone would pass on the old
    code as well, which is why the allocation is measured too — the pattern is
    issue #94's, in ``tests/test_derive.py``.

    Both measurements are taken past three thousand conversations on purpose.
    What a streamed read holds is the driver's read-ahead buffer, which grows to
    a fixed thousand rows and stops; measured from a few hundred rows the buffer
    is still growing and the ceiling would look breached when nothing is being
    accumulated. Past it, growth in the history is growth in nothing.
    """
    from shared.db import SessionLocal
    from tests.test_derive import NOW
    from tests.test_opportunities import Fake, _analysed
    from worker.catalogue import run_catalogue

    fake = await _analysed(session, Fake())
    await run_catalogue(SessionLocal, provider=fake)
    await _padding(session, "pad", 3000)

    tracemalloc.start()
    small = await opportunities.usage(session)
    _, small_peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()

    await _padding(session, "pad2", 4000)

    tracemalloc.start()
    large = await opportunities.usage(session)
    _, large_peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()

    assert large == small, "more history changed a reported figure"
    assert set(small) and any(u["tasks"] for u in small.values()), "the tally is empty"
    # The 4,000 extra conversations are over 4 MB of text on their own, so
    # reading them all cannot hide inside this margin.
    assert large_peak - small_peak < 512 * 1024, (
        f"the use-case tally allocated {(large_peak - small_peak) / 1024:.0f} KiB more "
        "once there was more history — it is holding rows it has already counted"
    )
    # Pinned against a fixed day, so the trend is not today's accident.
    assert await opportunities.aggregate_stream(
        session,
        await opportunities.label_map(session),
        await opportunities.schedule_labels(session),
        today=NOW.date(),
    ) == opportunities.aggregate(
        await opportunities.fetch_rows(session),
        await opportunities.label_map(session),
        await opportunities.schedule_labels(session),
        today=NOW.date(),
    )


@pytest.mark.asyncio
async def test_fetch_rows_is_still_a_list(session):
    """:mod:`api.metrics` indexes what it returns and iterates it twice, so the
    streaming version sits beside it rather than replacing it."""
    from tests.test_opportunities import Fake, _analysed

    await _analysed(session, Fake())
    rows = await opportunities.fetch_rows(session)
    assert isinstance(rows, list)
    assert len(rows) == len(list(rows))
    assert rows[0].conversation_id
    assert [r.conversation_id for r in rows] == [r.conversation_id for r in rows]


@pytest.mark.asyncio
async def test_the_streamed_tally_still_honours_its_conditions(session):
    """The conditions are what every filtered caller of this module relies on.
    Dropped on the way into the stream, every one of those callers would
    silently widen to the whole tenant and still return plausible figures."""
    from shared.db import SessionLocal
    from tests.test_opportunities import Fake, _analysed
    from worker.catalogue import run_catalogue

    fake = await _analysed(session, Fake())
    await run_catalogue(SessionLocal, provider=fake)
    labels = await opportunities.label_map(session)
    sched = await opportunities.schedule_labels(session)
    conditions = [Conversation.user_id == "alice"]

    # No ``today`` on either side: the streamed tally is compared with the same
    # fetch-then-count it replaced, under the same default day.
    narrowed = await opportunities.usage(session, conditions)
    assert narrowed == opportunities.aggregate(
        await opportunities.fetch_rows(session, conditions), labels, sched
    )
    everybody = await opportunities.usage(session)
    assert everybody == opportunities.aggregate(
        await opportunities.fetch_rows(session), labels, sched
    )
    assert narrowed and everybody
    assert narrowed != everybody, "the fixture cannot tell a narrowed tally from a wide one"
    for u in narrowed.values():
        assert u["people"] == {"alice"}
    assert any(u["people"] - {"alice"} for u in everybody.values())


@pytest.mark.asyncio
async def test_the_opportunities_page_still_sweeps_the_tenant_once(session, monkeypatch):
    """Once, not twice: the guarantee ``tests/test_page_queries.py`` made by
    counting :func:`worker.opportunities.fetch_rows` calls through this page.

    The sweep is a stream now, so that counter sits on a function this page no
    longer calls and reads nought. The guarantee itself is unchanged and is
    re-made here against the function that does the sweeping — and it is a real
    product call, not a probe endpoint: ``api/main.py`` serves ``index.html``
    with HTTP 200 for any path it does not recognise, so an invented route
    would answer 200 without running a line of this.
    """
    from api import metrics
    from shared.db import SessionLocal
    from tests.test_opportunities import Fake, _analysed
    from worker.catalogue import run_catalogue

    fake = await _analysed(session, Fake())
    await run_catalogue(SessionLocal, provider=fake)

    calls: list[Any] = []
    real = opportunities.stream_rows

    async def counting(s, conditions=None):
        calls.append(conditions)
        async for row in real(s, conditions):
            yield row

    monkeypatch.setattr(metrics.opp_mod, "stream_rows", counting)
    body = await metrics.opportunities_list(session)
    assert isinstance(body["items"], list)
    assert len(calls) == 1, f"the tenant was swept {len(calls)} times in one request"


@pytest.mark.asyncio
async def test_the_lookups_finish_before_the_stream_opens(session):
    """Load-bearing ordering, not tidiness: a streamed result holds a cursor
    open, and asking the same session for something else while it is live is
    the one thing :func:`worker.opportunities.stream_rows` says not to do."""
    from tests.test_opportunities import Fake, _analysed

    await _analysed(session, Fake())
    recorder = Recorder(session)
    await opportunities.usage(recorder)

    assert recorder.kinds.count("stream") == 1
    assert recorder.kinds[-1] == "stream", "the lookups must be finished first"
    assert len(recorder.kinds) >= 3
    streamed = recorder.statements[-1]
    sql = pg(streamed)
    assert "FROM conversations" in sql
    assert "conversation_analysis.summary" in sql
    # Without this the result is buffered whole and the stream is a stream in
    # name only — see the allocation test above.
    assert streamed.get_execution_options().get("yield_per") == opportunities.STREAM_CHUNK


async def _a_schedule_the_tally_has_to_borrow_from(session) -> str:
    """Two runs of one schedule: one analysed, one not.

    This is the only shape :func:`worker.opportunities._can_be_counted`'s second
    half exists for. The unanalysed run carries no use case of its own, so the
    narrowed read can only keep it by recognising its schedule — and the tally
    has to keep it, because :func:`worker.opportunities.resolve` borrows the
    schedule's label for exactly this row. Without a fixture like this one the
    narrowing could drop every scheduled run and every test here would still
    pass.
    """
    borrowed = (
        await session.execute(
            select(ConversationAnalysis.use_case).where(ConversationAnalysis.use_case.is_not(None)).limit(1)
        )
    ).scalar_one()
    for n, analysed in ((1, True), (2, False)):
        session.add(Conversation(conversation_id=f"sch-run-{n}", user_id="alice", app_name="Copilot Chat",
                                 is_cowork=True, started_at=AT, conversation_date=AT.date()))
        session.add(ConversationInsight(conversation_id=f"sch-run-{n}", kind="scheduled", schedule_id="sch-x"))
        if analysed:
            session.add(ConversationAnalysis(conversation_id=f"sch-run-{n}", status="ok", scored=False,
                                             schedule_id="sch-x", use_case=borrowed, model="m"))
    await session.commit()
    return borrowed


@pytest.mark.asyncio
async def test_a_scheduled_run_with_no_analysis_of_its_own_is_still_counted(session):
    """Issue #93, wave 3: the tally asks the database for the conversations it
    could count instead of reading the tenant and discarding it.

    A run that borrows its schedule's use case has nothing on its own row that
    says so, so it is the row that narrowing could lose — and losing it would
    show up as a figure quietly going down, not as a failure. Compared against
    the fetch-then-count this replaced, which reads everything.
    """
    from shared.db import SessionLocal
    from tests.test_opportunities import Fake, _analysed
    from worker.catalogue import run_catalogue

    fake = await _analysed(session, Fake())
    await run_catalogue(SessionLocal, provider=fake)
    await _a_schedule_the_tally_has_to_borrow_from(session)

    labels = await opportunities.label_map(session)
    sched = await opportunities.schedule_labels(session)
    assert sched.get("sch-x"), "the fixture grew no schedule for the tally to borrow from"

    narrowed = await opportunities.usage(session)
    assert narrowed == opportunities.aggregate(await opportunities.fetch_rows(session), labels, sched)
    assert any("sch-run-2" in u["conversation_ids"] for u in narrowed.values()), (
        "the scheduled run that has no analysis of its own was not counted"
    )


@pytest.mark.asyncio
async def test_a_tenant_with_more_schedules_than_the_statement_can_carry(session, monkeypatch):
    """Past :data:`worker.opportunities.MAX_LISTED_SCHEDULES` the narrowing stops
    listing schedule ids and asks for any scheduled conversation instead.

    PostgreSQL takes 65,535 bound parameters in one statement and SQLite 32,766,
    so a tenant with more schedules than that would turn this speed-up into an
    outright failure — the one outcome worse than the slowness it fixes. The cap
    is lowered here rather than twenty thousand schedules being built, which
    would test the same branch and take a minute to do it.
    """
    from shared.db import SessionLocal
    from tests.test_opportunities import Fake, _analysed
    from worker.catalogue import run_catalogue

    fake = await _analysed(session, Fake())
    await run_catalogue(SessionLocal, provider=fake)
    await _a_schedule_the_tally_has_to_borrow_from(session)
    labels = await opportunities.label_map(session)
    sched = await opportunities.schedule_labels(session)

    listed = pg(select(Conversation.conversation_id).where(opportunities._can_be_counted(sched)))
    monkeypatch.setattr(opportunities, "MAX_LISTED_SCHEDULES", 0)
    wide = pg(select(Conversation.conversation_id).where(opportunities._can_be_counted(sched)))

    assert "schedule_id IN" in listed, f"the ids are not being listed at all: {listed}"
    assert "schedule_id IN" not in wide, f"the cap did not stop the ids being listed: {wide}"
    assert "schedule_id IS NOT NULL" in wide, f"the wider condition is not a narrowing: {wide}"
    # And the answer is the same either way, which is what makes the fallback a
    # fallback rather than a different tally for a big tenant.
    assert await opportunities.usage(session) == opportunities.aggregate(
        await opportunities.fetch_rows(session), labels, sched
    )


# --- the catalogue's label tally (worker/catalogue.py) ---------------------
# Issue #94 rather than #93: the same pair-of-tests shape, applied to the one
# place left in the pipeline that read a whole table to look up a handful of
# rows. It runs in the same process and immediately after scoring, so what it
# held landed inside the analysis run's own memory peak.
async def _label_stats_the_old_way(session) -> dict[str, dict[str, Any]]:
    """:func:`worker.catalogue.label_stats` as it read before issue #94.

    Two reads and a Python join: the analysed rows, then every
    ``conversation_id -> user_id`` pair in the tenant whether it had been
    analysed or not. Recomputed here rather than hard-coded, for the reason
    this module's docstring gives — what has to be pinned is that the new
    answer is the *old* one.
    """
    from worker.catalogue import label_key

    rows = (
        await session.execute(
            select(
                ConversationAnalysis.use_case, ConversationAnalysis.task_type,
                ConversationAnalysis.business_function, ConversationAnalysis.summary,
                ConversationAnalysis.conversation_id,
            ).where(ConversationAnalysis.status == "ok", ConversationAnalysis.use_case.is_not(None))
        )
    ).all()
    owners = dict(
        (await session.execute(select(Conversation.conversation_id, Conversation.user_id))).all()
    )
    groups: dict[str, dict[str, Any]] = {}
    for use_case, task_type, function, summary, conversation_id in rows:
        key = label_key(use_case)
        if not key:
            continue
        g = groups.setdefault(key, {
            "label": use_case, "tasks": 0, "people": set(),
            "types": Counter(), "functions": Counter(), "summaries": [],
        })
        g["tasks"] += 1
        if owners.get(conversation_id):
            g["people"].add(owners[conversation_id])
        g["types"][task_type or "other"] += 1
        g["functions"][function or "other"] += 1
        if summary and len(g["summaries"]) < 2 and summary not in g["summaries"]:
            g["summaries"].append(summary[:200])
    return groups


def _comparable(groups: dict[str, dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """The tally with its example summaries sorted.

    Neither read orders its rows, so *which two* examples a label contributes
    was never defined and is not what this is pinning. Everything that is
    defined — the label, the task count, the people, the two tallies — is
    compared exactly.
    """
    return {
        key: {**g, "summaries": sorted(g["summaries"])}
        for key, g in groups.items()
    }


@pytest.mark.asyncio
async def test_the_label_tally_is_the_one_the_python_join_gave(session):
    """Including the row that tells an outer join from an inner one.

    An analysis row outlives the conversation it was about — clearing demo data
    leaves analyses behind, which is what :func:`worker.catalogue.prune` is for
    — and that row still counts towards its label's ``tasks`` while
    contributing nobody to its ``people``. An inner join would drop it
    entirely, which reads as a figure quietly going down rather than as a
    failure.
    """
    from shared.db import SessionLocal
    from tests.test_opportunities import Fake, _analysed
    from worker.catalogue import label_stats, run_catalogue

    fake = await _analysed(session, Fake())
    await run_catalogue(SessionLocal, provider=fake)

    # The row with no conversation behind it, on a label that also has rows
    # that do: a label made entirely of orphans would pass an inner join too,
    # by disappearing completely rather than by reading low.
    orphan_label = (
        await session.execute(
            select(ConversationAnalysis.use_case)
            .where(ConversationAnalysis.status == "ok", ConversationAnalysis.use_case.is_not(None))
            .limit(1)
        )
    ).scalar_one()
    session.add(
        ConversationAnalysis(
            conversation_id="collected-then-deleted", status="ok", use_case=orphan_label,
            task_type="summarise", business_function="operations", summary="Gone.", model="m",
        )
    )
    await session.commit()

    new = await label_stats(session)
    old = await _label_stats_the_old_way(session)
    assert _comparable(new) == _comparable(old), "the label tally moved"

    # And the orphan itself, named rather than left to the parity check: that
    # check passes just as well on code that never had an orphan to find.
    from worker.catalogue import label_key

    counted = new[label_key(orphan_label)]
    only_analysed = (
        await session.execute(
            select(func.count()).select_from(ConversationAnalysis).where(
                ConversationAnalysis.status == "ok",
                ConversationAnalysis.use_case == orphan_label,
            )
        )
    ).scalar_one()
    assert counted["tasks"] == only_analysed >= 2, (
        "the analysis whose conversation is gone was dropped from its label's task count"
    )
    assert None not in counted["people"] and "" not in counted["people"]


@pytest.mark.asyncio
async def test_the_label_tally_asks_one_joined_question(session):
    """One streamed statement, and no read of ``conversations`` on its own.

    The control is the pair this replaced. Both are perfectly good queries that
    return the right answer, which is why the parity test above cannot tell
    them apart and this one has to.
    """
    from shared.db import SessionLocal
    from tests.test_opportunities import Fake, _analysed
    from worker import catalogue
    from worker.catalogue import run_catalogue

    fake = await _analysed(session, Fake())
    await run_catalogue(SessionLocal, provider=fake)

    recorder = Recorder(session)
    await catalogue.label_stats(recorder)

    assert recorder.kinds == ["stream"], (
        f"the tally asked {recorder.kinds} — it is one streamed question"
    )
    streamed = recorder.statements[0]
    sql = pg(streamed)
    assert "LEFT OUTER JOIN conversations" in sql
    assert "conversations.user_id" in sql
    assert "conversation_analysis.status = 'ok'" in sql
    # Without this the join is buffered whole and the stream is a stream in
    # name only.
    assert streamed.get_execution_options().get("yield_per") == catalogue.STREAM_CHUNK

    # The control: the second read this removed. It names no analysis at all,
    # which is the whole point — it came back whether a conversation had been
    # analysed or not.
    control = pg(select(Conversation.conversation_id, Conversation.user_id))
    assert "conversation_analysis" not in control
    assert "WHERE" not in control
    assert "JOIN" not in control


@pytest.mark.asyncio
async def test_the_label_tally_does_not_grow_with_conversations_it_never_counts(session):
    """Issue #94: one ``conversation_id -> user_id`` pair for every conversation
    in the tenant, held to look up the few that had been analysed.

    At 25,000 people over 30 days that was 629,395 pairs, and the catalogue runs
    straight after scoring in the same process, so it landed on top of the
    analysis peak rather than beside it. More history that has not been analysed
    must now move neither a figure nor an allocation.

    Measured past three thousand conversations for the reason the use-case
    tally's own test gives: a streamed read holds a read-ahead buffer that grows
    to a fixed size and stops, and measured below that the buffer is still
    growing.
    """
    from shared.db import SessionLocal
    from tests.test_opportunities import Fake, _analysed
    from worker.catalogue import label_stats, run_catalogue

    fake = await _analysed(session, Fake())
    await run_catalogue(SessionLocal, provider=fake)
    await _padding(session, "cat-pad", 3000)

    tracemalloc.start()
    small = await label_stats(session)
    _, small_peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()

    await _padding(session, "cat-pad2", 4000)

    tracemalloc.start()
    large = await label_stats(session)
    _, large_peak = tracemalloc.get_traced_memory()
    tracemalloc.stop()

    assert _comparable(large) == _comparable(small), "more history changed the label tally"
    assert small and any(g["tasks"] for g in small.values()), "the tally is empty"
    # The 4,000 extra conversations carry over 4 MB of text between them, and
    # their ids and owners alone are hundreds of kilobytes, so neither read can
    # hide inside this margin.
    assert large_peak - small_peak < 512 * 1024, (
        f"the label tally allocated {(large_peak - small_peak) / 1024:.0f} KiB more once "
        "there was more history it never counts"
    )
