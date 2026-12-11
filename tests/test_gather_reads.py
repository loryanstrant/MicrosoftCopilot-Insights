"""The two paths through :func:`shared.db.gather_reads` give the same answer.

The slow pages in this product are not slow because any one query is slow.
Each asks the database between four and eleven independent questions and asks
them one after another, so the page costs the sum of them rather than the
longest (issue #93). ``gather_reads`` runs them side by side, each job on its
own session — and then deliberately *doesn't*, on SQLite, for the reasons set
out in :func:`shared.db.reads_run_concurrently`.

That gate is the thing this file exists for. It means the whole suite, which
runs on SQLite, exercises only the serial path — so every page converted to
``gather_reads`` would be tested on a code path that production never takes,
and the concurrent one would ship unread. The tests below force the gate open
and run the real report functions down both paths against the same committed
fixture, asserting the two answers are identical object for object. CI's
*pages on PostgreSQL* job covers the same ground against a real PostgreSQL;
this covers it on every run, in seconds.

Forcing it on is honest here only because the fixture is **committed**. A
concurrent job is handed a fresh session, and a fresh session cannot see
another session's pending writes — which is precisely why the gate exists for
the rest of the suite, where tests seed a session and never commit it.
"""
from __future__ import annotations

import asyncio

import pytest
from sqlalchemy import select

from api import laggards, leaderboards, surfaces
from api.usage import AppFilter
from shared import db
from shared.db import Base, SessionLocal, gather_reads, reads_run_concurrently
from shared.models import EntraUser
# The fixture from the two-pass rollup tests, borrowed rather than copied: it
# is already built with the overlap these comparisons need (one person across
# three apps and two surfaces, a shared department and office, a licence with
# no directory row, a blank office, an unlicensed active person) and — the part
# that matters here — it ends in a commit, so a job on a fresh session can see
# every row of it.
from tests.test_two_stage_rollups import _seed


@pytest.fixture
def forced_concurrency(monkeypatch):
    """Make :func:`gather_reads` fan out even though this suite is on SQLite."""
    monkeypatch.setattr(db, "reads_run_concurrently", lambda: True)


@pytest.mark.asyncio
async def test_the_suite_runs_serially_and_on_the_callers_own_session(session):
    """The gate is shut under the test suite, and shut means *this* session.

    Wrong if the gate ever opens by default on SQLite: every test that seeds a
    session without committing would quietly start reading an empty database
    rather than failing in a way anybody would recognise.
    """
    assert reads_run_concurrently() is False

    seen = []

    async def note(s):
        seen.append(s)
        return len((await s.scalars(select(EntraUser))).all())

    session.add(EntraUser(user_id="zara", display_name="Zara Ahmed"))
    await session.flush()  # deliberately not committed

    counts = await gather_reads(session, note, note)

    assert seen == [session, session]
    # The pending row is visible, which it would not be from a fresh session.
    assert counts == [1, 1]


@pytest.mark.asyncio
async def test_each_job_gets_its_own_session_when_the_gate_is_open(
    session, forced_concurrency
):
    """Wrong if two jobs share a session: one session is one connection with one
    conversation in flight, so asking it two things at once raises rather than
    running them side by side."""
    seen = []

    async def note(s):
        seen.append(s)
        await asyncio.sleep(0)
        return id(s)

    ids = await gather_reads(session, note, note, note)

    assert len(set(ids)) == 3
    assert session not in seen


@pytest.mark.asyncio
async def test_answers_come_back_in_the_order_the_jobs_were_given(
    session, forced_concurrency
):
    """Wrong if results arrive in the order the jobs *finished*: every caller
    unpacks them positionally, so a page would silently put its office figures
    in its country table the first time one query overtook another."""

    async def slow(s):
        await asyncio.sleep(0.05)
        return "first"

    async def quick(s):
        return "second"

    assert await gather_reads(session, slow, quick) == ["first", "second"]


@pytest.mark.asyncio
async def test_one_failing_job_raises_rather_than_returning_a_short_list(
    session, forced_concurrency
):
    """Wrong if a failure is swallowed into a gap in the results: the serial
    code it replaced raised, and a page handed four answers where it asked for
    five would unpack them into the wrong variables."""

    async def fine(s):
        return 1

    async def broken(s):
        raise ValueError("no")

    with pytest.raises(ValueError):
        await gather_reads(session, fine, broken, fine)


@pytest.mark.asyncio
async def test_a_failing_job_cancels_its_siblings_and_waits_for_them(
    session, forced_concurrency
):
    """A page that fails on one question must not leave the other ten querying.

    ``asyncio.gather`` re-raises the first failure immediately and leaves its
    siblings running — so before this, a 500 went back to the reader while the
    rest of the page carried on against the database, each job holding a pooled
    connection inside a request that had already ended (issue #110).

    Both halves are asserted. ``cancelled`` says the sibling was asked to stop;
    ``unwound`` says it had finished stopping *before* ``gather_reads``
    returned, which is the half that matters, because until a job unwinds its
    session is still open. Nothing awaits between the call and the assertions,
    so the flags cannot have been set by the sibling running on afterwards.
    """
    started = asyncio.Event()
    state = {"cancelled": False, "unwound": False}

    async def slow(s):
        started.set()
        try:
            await asyncio.sleep(10)
        except asyncio.CancelledError:
            state["cancelled"] = True
            raise
        finally:
            state["unwound"] = True

    async def broken(s):
        await started.wait()  # the sibling is genuinely in flight, not merely queued
        raise ValueError("no")

    with pytest.raises(ValueError, match="no"):
        await gather_reads(session, slow, broken)

    assert state["cancelled"] is True
    assert state["unwound"] is True


@pytest.mark.asyncio
async def test_no_job_keeps_querying_after_the_page_has_failed(
    session, forced_concurrency
):
    """The same property stated the way an operator would notice it: once the
    failure has propagated, none of the request's work is still turning. Wrong
    if a surviving job goes on holding a connection — the symptom is a pool
    that drains under errors rather than under load, which is the hardest kind
    of exhaustion to read from the outside."""
    started = asyncio.Event()
    ticks = 0

    async def ticking(s):
        nonlocal ticks
        started.set()
        while True:
            ticks += 1
            await asyncio.sleep(0.001)

    async def broken(s):
        await started.wait()
        raise ValueError("no")

    with pytest.raises(ValueError, match="no"):
        await gather_reads(session, ticking, broken)

    settled = ticks
    await asyncio.sleep(0.05)
    assert ticks == settled, "a read job was still running after the page failed"


@pytest.mark.asyncio
async def test_where_its_used_says_the_same_thing_down_both_paths(
    session, monkeypatch
):
    """The Where it's used page, asked its five questions one way and then the
    other. Wrong if fanning out changes a single figure on it."""
    await _seed(session)

    serial = await surfaces.where_used(session, f=AppFilter())
    monkeypatch.setattr(db, "reads_run_concurrently", lambda: True)
    concurrent = await surfaces.where_used(session, f=AppFilter())

    assert concurrent == serial
    # Guard against the comparison passing because both are empty.
    assert serial["summary"]["conversations"] == 9


@pytest.mark.asyncio
async def test_leaderboards_says_the_same_thing_down_both_paths(session, monkeypatch):
    """The Leaderboards page's four rollups. Wrong if the manager board — the
    one job built from an ``aliased`` model prepared before the fan-out — comes
    back different when each rollup runs on its own session."""
    await _seed(session)

    serial = await leaderboards.leaderboards(session, f=AppFilter())
    monkeypatch.setattr(db, "reads_run_concurrently", lambda: True)
    concurrent = await leaderboards.leaderboards(session, f=AppFilter())

    assert concurrent == serial
    assert {m["manager_id"] for m in serial["managers"]}


@pytest.mark.asyncio
@pytest.mark.parametrize("limit", [0, 1000])
async def test_wastage_says_the_same_thing_down_both_paths(session, monkeypatch, limit):
    """Both of Wastage's shapes: the counts-only one the Wastage route asks for
    (``limit=0``) and the one that draws a list. They run *different* unused-
    licence queries, and that query is the one job whose rows are fetched
    inside the job rather than handed back as a cursor — so each shape is
    checked rather than assumed to follow from the other."""
    await _seed(session)

    serial = await laggards.laggards(session, f=AppFilter(), limit=limit)
    monkeypatch.setattr(db, "reads_run_concurrently", lambda: True)
    concurrent = await laggards.laggards(session, f=AppFilter(), limit=limit)

    assert concurrent == serial
    assert serial["summary"]["licensed"] == 6


def test_no_model_declares_a_relationship():
    """The one assumption that makes returning an ORM row from a job safe.

    :func:`shared.db.gather_reads` closes a job's session the moment the job
    returns, and two callers — the Administration page's settings row and its
    run history — hand model instances back across that boundary. Reading a
    column off a detached instance is fine; a lazy relationship load on one
    raises, because there is no connection left to load it with.

    So this is not a style rule. If somebody adds a ``relationship`` to
    ``shared/models.py``, the paragraph in ``gather_reads`` promising that
    every attribute is already loaded stops being true, and those two callers
    have to start returning plain values instead. This test fails on the commit
    that makes it untrue, rather than on the page, in production, later.
    """
    with_relationships = {
        mapper.class_.__name__: sorted(r.key for r in mapper.relationships)
        for mapper in Base.registry.mappers
        if mapper.relationships
    }
    assert with_relationships == {}, (
        "A model now has a relationship. Read the paragraph about ORM rows in "
        "shared.db.gather_reads before adding one: the Administration page "
        "returns model instances from jobs whose session is already closed."
    )


@pytest.mark.asyncio
async def test_a_job_may_open_its_own_session_without_deadlocking(
    session, forced_concurrency
):
    """A sanity check on the plumbing rather than on a page: several jobs each
    taking a connection at once, on the same engine, finishing. Wrong if the
    pool hands out fewer connections than there are jobs and the extras wait
    for each other."""
    await _seed(session)

    async def count(s):
        async with SessionLocal() as inner:
            assert inner is not s
        return (await s.scalars(select(EntraUser))).all()

    results = await gather_reads(session, count, count, count, count)
    assert [len(r) for r in results] == [6, 6, 6, 6]
