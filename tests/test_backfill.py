"""Backfill engine tests: windowing, adaptive concurrency, resumability.

Plus the coverage endpoint behind the Historical backfill page's three cards.
"""
from __future__ import annotations

import gc
import itertools
import re
from collections import Counter
import weakref
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx
import pytest
from sqlalchemy import func, select

from api import metrics
from api.routers import admin as admin_router
from shared.config import settings
from shared.db import SessionLocal
from shared.models import AppConfig, IngestState, JobRun, LicensedUser, Message, Conversation
from tests._payloads import prompt, response
from worker import backfill as backfill_mod
from worker.backfill import (
    _run_status,
    adaptive_concurrency,
    iter_windows,
    run_backfill,
)
from worker.graph import _iso

BACKFILL_PAGE_TSX = (
    Path(__file__).resolve().parents[1]
    / "frontend"
    / "src"
    / "pages"
    / "BackfillPage.tsx"
)

NOW = datetime(2026, 7, 29, tzinfo=timezone.utc)
SKU = "639dec6b-bb19-468b-871c-c5c441c4b0cb"


def test_adaptive_concurrency():
    assert adaptive_concurrency(0, 15) == 1
    assert adaptive_concurrency(5, 15) == 2
    assert adaptive_concurrency(100, 15) == 15  # capped
    assert adaptive_concurrency(20, 15) == 5


def test_iter_windows_splits_range():
    since = datetime(2026, 7, 1, tzinfo=timezone.utc)
    until = datetime(2026, 7, 15, tzinfo=timezone.utc)
    windows = list(iter_windows(since, until, window_days=7))
    assert len(windows) == 2
    assert windows[0][0] == since
    assert windows[-1][1] == until


def test_iter_windows_empty_when_reversed():
    d = datetime(2026, 7, 15, tzinfo=timezone.utc)
    assert list(iter_windows(d, d)) == []


def _as_graph_receives_it(bound: datetime) -> datetime:
    """The bound as Graph is actually given it, through the real formatter."""
    return datetime.strptime(_iso(bound), "%Y-%m-%dT%H:%M:%SZ").replace(
        tzinfo=timezone.utc
    )


def test_no_instant_falls_between_two_windows():
    """The seam the scale test found: one message of 55,264 (issue #54).

    Graph's interaction filter is strictly exclusive at both ends and takes its
    bounds to the whole second, so two windows that abut exactly ask for
    neither the second they share — the window that ends there excludes it, and
    so does the window that starts there. Asserted through ``worker.graph._iso``
    rather than a copy of the format, so the day that formatter changes this
    test is what notices.
    """
    # Microseconds on purpose: a real clock has them, and truncating them away
    # is what put a window edge on top of a whole second full of messages.
    since = datetime(2026, 7, 1, 9, 18, 57, 500000, tzinfo=timezone.utc)
    until = since + timedelta(days=21)
    windows = list(iter_windows(since, until, window_days=7))
    assert len(windows) == 3

    def windows_asking_for(at: datetime) -> int:
        return sum(
            1
            for start, end in windows
            if _as_graph_receives_it(start) < at < _as_graph_receives_it(end)
        )

    # Every boundary between two windows, at the exact second a message could
    # carry, is asked for by at least one of them.
    for _, end in windows[:-1]:
        assert windows_asking_for(end) >= 1
        assert windows_asking_for(end - timedelta(microseconds=1)) >= 1
        assert windows_asking_for(end + timedelta(seconds=1)) >= 1

    # And the overlap only ever reads *inside* the range asked for: nothing
    # before the first window's start, which is the one edge a backfill must
    # not widen, because its caller chose it.
    first_start = _as_graph_receives_it(windows[0][0])
    assert first_start == since.replace(microsecond=0)
    assert windows_asking_for(first_start) == 0


class FakeGraph:
    def __init__(self, interactions_by_user):
        self._by_user = interactions_by_user

    async def iter_enterprise_interactions(
        self, user_id, since, until, *, page_size=100
    ):
        for raw in self._by_user.get(user_id, []):
            dt = datetime.fromisoformat(raw["createdDateTime"].replace("Z", "+00:00"))
            if since <= dt < until:
                yield raw

    async def aclose(self):
        pass


def _config() -> AppConfig:
    return AppConfig(
        id=1, tenant_id="t", client_id="c", client_secret_encrypted="x",
        copilot_sku_ids=[SKU], backfill_days=30,
    )


@pytest.fixture
async def licensed(session):
    session.add(LicensedUser(user_id="user-1"))
    await session.commit()


@pytest.fixture
async def licensed_three(session):
    session.add_all([LicensedUser(user_id=f"user-{n}") for n in (1, 2, 3)])
    await session.commit()


class FlakyGraph(FakeGraph):
    """A Graph that drops the connection for some people and answers for the rest.

    ``httpx.ReadError`` on purpose rather than a convenient home-made exception:
    that is the error a 30-day load test actually hit, and the one that used to
    escape every collector's ``except GraphError`` (issue #102).
    """

    def __init__(self, interactions_by_user, *, drops: set[str]):
        super().__init__(interactions_by_user)
        self._drops = drops

    async def iter_enterprise_interactions(
        self, user_id, since, until, *, page_size=100
    ):
        if user_id in self._drops:
            raise httpx.ReadError("the connection was closed while reading")
        async for raw in super().iter_enterprise_interactions(
            user_id, since, until, page_size=page_size
        ):
            yield raw


@pytest.mark.asyncio
async def test_backfill_ingests_all_windows(licensed):
    graph = FakeGraph(
        {
            "user-1": [
                prompt("p1", "2026-07-01T10:00:00Z", session="19:a"),
                prompt("p2", "2026-07-15T10:00:00Z", session="19:b"),
                response("r2", "2026-07-15T10:02:00Z", "Done", session="19:b"),
                prompt("p3", "2026-07-28T10:00:00Z", session="19:c"),
            ]
        }
    )
    stats = await run_backfill(
        SessionLocal, graph=graph, config=_config(), lookback_days=30, now=NOW
    )
    assert stats["prompts"] == 3
    # Four interactions were offered across the windows and three stored: the
    # reply in the second window is dropped by ``transform_message``
    # (worker/transforms.py), so the two figures are now the same number.
    assert stats["messages"] == 3
    assert stats["cancelled"] is False

    async with SessionLocal() as s:
        assert (await s.execute(select(func.count()).select_from(Message))).scalar_one() == 3
        assert (await s.execute(select(func.count()).select_from(Conversation))).scalar_one() == 3
        wm = await s.scalar(
            select(IngestState.watermark).where(IngestState.key == "backfill:user-1")
        )
        assert wm is not None


@pytest.mark.asyncio
async def test_a_task_split_across_windows_is_rebuilt_whole(licensed):
    """A task that straddles a window boundary must not be counted twice.

    The task used to straddle the 8 July boundary as a prompt in one window and
    its reply in the next, which no longer splits anything: the reply is not
    stored, so everything kept from that task landed in a single window. It is
    the person asking again on the other side of the boundary that still splits
    a task across two windows, so that is what this reads now — the reply stays
    in the fixture because Graph still sends it and the rollup still has to
    ignore it.
    """
    graph = FakeGraph(
        {
            "user-1": [
                prompt("p1", "2026-07-07T23:50:00Z", session="19:a"),
                prompt("p2", "2026-07-08T00:20:00Z", "And the agenda?", session="19:a"),
                response("r1", "2026-07-08T00:25:00Z", "Done", session="19:a"),
            ]
        }
    )
    await run_backfill(
        SessionLocal, graph=graph, config=_config(), lookback_days=28, now=NOW
    )
    async with SessionLocal() as s:
        task = await s.get(Conversation, "19:a")
        # One prompt from each side of the boundary. The second window's write
        # rebuilds the task from every message stored against it, not only from
        # the rows that window fetched, so neither prompt is lost or doubled.
        assert task.prompt_count == 2
        # Never 0: "Copilot replied nothing" is a claim this product no longer
        # has the evidence to make, so the column holds NULL instead.
        assert task.response_count is None
        assert task.first_prompt_id == "p1"
        # The later prompt is the last thing known about the task; the reply
        # five minutes after it was never written down.
        assert task.last_activity_at.replace(tzinfo=timezone.utc) == datetime(
            2026, 7, 8, 0, 20, tzinfo=timezone.utc
        )
        # Elapsed time was measured to the last reply, so it is unavailable
        # rather than silently becoming the span between the two prompts.
        assert task.elapsed_seconds is None


@pytest.mark.asyncio
async def test_backfill_skips_already_covered_span(session, licensed):
    # Pre-seed a fully-covered span [2026-07-01, now]. A re-run of the same
    # lookback should skip those windows entirely.
    session.add_all(
        [
            IngestState(
                key="backfillstart:user-1",
                watermark=datetime(2026, 7, 1, tzinfo=timezone.utc),
                last_status="ok",
            ),
            IngestState(key="backfill:user-1", watermark=NOW, last_status="ok"),
        ]
    )
    await session.commit()

    graph = FakeGraph({"user-1": [prompt("p3", "2026-07-28T10:00:00Z")]})
    stats = await run_backfill(
        SessionLocal, graph=graph, config=_config(), lookback_days=30, now=NOW
    )
    assert stats["prompts"] == 0  # nothing fetched; span already covered


@pytest.mark.asyncio
async def test_backfill_extends_further_back(session, licensed):
    # A previous short backfill covered [2026-07-01, now]. Asking for a longer
    # lookback must fill the earlier gap, not no-op on the forward watermark.
    session.add_all(
        [
            IngestState(
                key="backfillstart:user-1",
                watermark=datetime(2026, 7, 1, tzinfo=timezone.utc),
                last_status="ok",
            ),
            IngestState(key="backfill:user-1", watermark=NOW, last_status="ok"),
        ]
    )
    await session.commit()

    graph = FakeGraph(
        {
            "user-1": [
                prompt("p0", "2026-06-10T10:00:00Z", session="19:old"),  # in the gap
                prompt("p3", "2026-07-28T10:00:00Z", session="19:new"),  # covered
            ]
        }
    )
    stats = await run_backfill(
        SessionLocal, graph=graph, config=_config(), lookback_days=60, now=NOW
    )
    assert stats["prompts"] == 1  # only the gap interaction p0

    async with SessionLocal() as s:
        ids = {mid for (mid,) in (await s.execute(select(Message.message_id))).all()}
        assert ids == {"p0"}


@pytest.mark.asyncio
async def test_coverage_counts_history_without_a_backfill_watermark(session):
    """History that arrived through the scheduled collection still counts.

    No backfill has ever run, so there is no ``backfillstart:`` boundary — but
    conversations are stored, so the page must not say there is no history and
    must warn before a needless full re-scan.
    """
    # conversation_date is a UTC calendar day, and so is the endpoint's anchor;
    # measuring from the local date would go off by one near midnight.
    today = datetime.now(timezone.utc).date()
    oldest = today - timedelta(days=200)
    session.add_all(
        [
            Conversation(conversation_id="19:a", user_id="user-1", conversation_date=oldest),
            Conversation(
                conversation_id="19:b",
                user_id="user-1",
                conversation_date=today - timedelta(days=3),
            ),
        ]
    )
    await session.commit()

    out = await admin_router.backfill_coverage(session)
    assert out["earliest_covered"] is None  # no backfill has run
    assert out["total_conversations"] == 2
    assert out["lookback_days"] == 200
    assert out["history_from"] == oldest.isoformat()


@pytest.mark.asyncio
async def test_coverage_prefers_whichever_reaches_further_back(session):
    """The backfill boundary wins when it reaches back past the oldest conversation.

    A backfill window that found nothing still moves the boundary, so this is
    the common case, not the rare one — and ``history_from`` has to follow the
    figure, or the card pairs "400 days" with a date ten days old.
    """
    boundary = datetime.now(timezone.utc) - timedelta(days=400)
    session.add_all(
        [
            IngestState(
                key="backfillstart:user-1",
                watermark=boundary,
                last_status="ok",
            ),
            Conversation(
                conversation_id="19:a",
                user_id="user-1",
                conversation_date=datetime.now(timezone.utc).date() - timedelta(days=10),
            ),
        ]
    )
    await session.commit()

    out = await admin_router.backfill_coverage(session)
    assert out["lookback_days"] == 400
    assert out["history_from"] == boundary.date().isoformat()


@pytest.mark.asyncio
async def test_coverage_reports_nothing_on_an_empty_tenant(session):
    out = await admin_router.backfill_coverage(session)
    assert out["lookback_days"] is None
    assert out["history_from"] is None
    assert out["total_conversations"] == 0
    assert out["has_run"] is False
    assert out["earliest_prompt"] is None


@pytest.mark.asyncio
async def test_backfill_range_window_counts_and_stored_prompts_are_distinct(session, licensed):
    class RecordingGraph(FakeGraph):
        calls = Counter()

        async def iter_enterprise_interactions(self, user_id, since, until, *, page_size=100):
            self.calls[user_id] += 1
            async for raw in super().iter_enterprise_interactions(user_id, since, until):
                yield raw

    session.add(LicensedUser(user_id="user-2"))
    # A response older than any prompt and a record the collector can't keep.
    graph = RecordingGraph({
        "user-1": [
            prompt("p1", "2026-07-28T10:00:00Z", session="19:new"),
            response("r1", "2026-07-20T10:00:00Z", "A reply", session="19:earlier"),
            {"createdDateTime": "2026-07-10T10:00:00Z"},
        ],
    })
    legacy = JobRun(job_name="backfill", status="completed", stats={"lookback_days": 2, "prompts": 3})
    session.add(legacy)
    await session.commit()

    async def run(days, now, expected):
        graph.calls.clear()
        stats = await run_backfill(SessionLocal, graph=graph, config=_config(), lookback_days=days, now=now)
        assert tuple(stats[k] for k in (
            "user_windows_queried", "user_windows_skipped", "user_windows_empty", "prompts",
        )) == expected
        assert graph.calls == {"user-1": expected[0] // 2, "user-2": expected[0] // 2}
        assert stats["requested_from"] == (now - timedelta(days=days)).isoformat()
        assert stats["requested_until"] == now.isoformat()
        assert all(backfill_mod.get_progress()[k] == v for k, v in stats.items() if k.startswith("user_windows_"))
        coverage = await admin_router.backfill_coverage(session)
        assert datetime.fromisoformat(coverage["earliest_covered"]).date() == (now - timedelta(days=days)).date()
        assert datetime.fromisoformat(coverage["earliest_prompt"]).isoformat().startswith("2026-07-28T10:00:00")
        assert await session.scalar(select(func.count()).select_from(Message).where(Message.kind == "prompt")) == 1
        history = await admin_router.backfill_history(session)
        assert any(
            all(row["stats"].get(k) == v for k, v in stats.items() if k != "analysis")
            for row in history
        )
        assert next(row["stats"] for row in history if row["id"] == legacy.id) == {"lookback_days": 2, "prompts": 3}

    await run(7, NOW, (2, 0, 1, 1))
    # Extension reads the overlap at the boundary and skips the last window only
    # when fully covered. The dropped raw record must not count as an empty read.
    await run(21, NOW, (6, 0, 3, 1))
    # At a later time only the new edge needs a read. The existing prompt is
    # processed again through the upsert; there is still only one stored prompt.
    await run(21, NOW + timedelta(hours=2), (2, 4, 1, 1))


@pytest.mark.asyncio
async def test_failed_window_is_queried_not_empty_and_is_retried(session, licensed):
    class DropsSecondWindow(FakeGraph):
        async def iter_enterprise_interactions(self, user_id, since, until, *, page_size=100):
            if until == NOW:
                raise httpx.ReadError("Fictional read failed")
            async for raw in super().iter_enterprise_interactions(user_id, since, until):
                yield raw

    failed = await run_backfill(SessionLocal, graph=DropsSecondWindow({}), config=_config(), lookback_days=14, now=NOW)
    assert failed["user_windows_queried"] == 2
    assert failed["user_windows_empty"] == 1
    assert failed["user_windows_skipped"] == 0
    assert failed["users_failed"] == 1
    boundary = await session.scalar(select(IngestState.watermark).where(IngestState.key == "backfill:user-1"))
    assert boundary.replace(tzinfo=timezone.utc) == NOW - timedelta(days=7)
    assert (await admin_router.backfill_coverage(session))["earliest_prompt"] is None

    retried = await run_backfill(SessionLocal, graph=FakeGraph({}), config=_config(), lookback_days=14, now=NOW)
    assert retried["user_windows_queried"] == 1
    assert retried["user_windows_empty"] == 1
    assert retried["user_windows_skipped"] == 1
    boundary = await session.scalar(select(IngestState.watermark).where(IngestState.key == "backfill:user-1"))
    assert boundary.replace(tzinfo=timezone.utc) == NOW


# --- when some of the people cannot be read -------------------------------
def test_what_a_backfill_calls_itself() -> None:
    """Three outcomes, not two (issue #102)."""
    # Nobody refused: a plain success.
    assert _run_status(3, 0, False) == "completed"
    # Some people read, some not. This is the outcome that had no word, and it
    # was being spent on "failed" — telling the operator that history already on
    # the Adoption page was not collected.
    assert _run_status(3, 1, False) == "partial"
    # Not one person readable: a genuine failure.
    assert _run_status(3, 3, False) == "failed"
    # Cancel is an instruction rather than an outcome, and it wins.
    assert _run_status(3, 1, True) == "cancelled"
    # An empty tenant has nothing to fail at.
    assert _run_status(0, 0, False) == "completed"


@pytest.mark.asyncio
async def test_one_person_who_cannot_be_read_does_not_throw_away_the_others(
    licensed_three,
) -> None:
    """The crash that destroyed a four-hour load test (issue #102).

    One dropped connection used to re-raise out of ``asyncio.gather`` while the
    other people were still writing; the failure path then closed the session
    all of them shared, and SQLAlchemy reported a complaint about the close
    rather than the read that failed. Nothing was stored for anybody.
    """
    graph = FlakyGraph(
        {
            "user-1": [prompt("p1", "2026-07-10T10:00:00Z", session="19:a")],
            "user-2": [prompt("p2", "2026-07-11T10:00:00Z", session="19:b")],
            "user-3": [prompt("p3", "2026-07-12T10:00:00Z", session="19:c")],
        },
        drops={"user-2"},
    )
    stats = await run_backfill(
        SessionLocal, graph=graph, config=_config(), lookback_days=30, now=NOW
    )

    assert stats["prompts"] == 2
    assert stats["users_failed"] == 1
    assert "ReadError" in stats["errors"][0]

    async with SessionLocal() as s:
        # The two readable people are stored, and the third is not invented.
        ids = {mid for (mid,) in (await s.execute(select(Message.message_id))).all()}
        assert ids == {"p1", "p3"}
        # No watermark was written for the person who failed, so a re-run reads
        # them again rather than skipping a span it never covered.
        keys = {
            k
            for (k,) in (await s.execute(select(IngestState.key))).all()
            if k.startswith("backfill:")
        }
        assert keys == {"backfill:user-1", "backfill:user-3"}
        # And Run history calls it the thing the screens have a phrase for.
        rows = await metrics.run_history(s)
        assert [r["raw_status"] for r in rows] == ["partial"]
        assert rows[0]["state"] == "partial"
        assert rows[0]["error"].startswith("1 person could not be read")
        # The one-line summary belongs in the Detail column, not in "Wrote".
        assert "error" not in rows[0]["stats"]


@pytest.mark.asyncio
async def test_a_backfill_where_nobody_could_be_read_failed(licensed_three) -> None:
    graph = FlakyGraph(
        {f"user-{n}": [] for n in (1, 2, 3)}, drops={"user-1", "user-2", "user-3"}
    )
    stats = await run_backfill(
        SessionLocal, graph=graph, config=_config(), lookback_days=30, now=NOW
    )

    assert stats["users_failed"] == 3
    assert stats["prompts"] == 0
    # One line per *kind* of failure. Three people behind one dead endpoint
    # produce one message, not three copies of it.
    assert len(stats["errors"]) == 1

    async with SessionLocal() as s:
        rows = await metrics.run_history(s)
        assert rows[0]["state"] == "failed"
        assert rows[0]["error"].startswith("3 people could not be read")


def test_every_backfill_outcome_has_a_phrase_on_the_page() -> None:
    """The Historical backfill page keeps its own words, so it can drift.

    It shows the raw job statuses rather than the display states Run history
    shows — "Completed" here is "Succeeded" there — which is why it does not
    read ``lib/runState``. The price of that is this test: an outcome added to
    :func:`worker.backfill._run_status` and not to the page arrives as a bare
    lowercase word with no shape on it, and a status that reads as colour or raw
    data alone is the one thing a status column must never do.
    """
    body = BACKFILL_PAGE_TSX.read_text(encoding="utf-8")
    body = body.split("const STATUS_WORD", 1)[1].split("\n};", 1)[0]
    known = set(re.findall(r'^  (\w+): "', body, re.MULTILINE))
    outcomes = {
        _run_status(3, failed, cancelled)
        for failed in (0, 1, 3)
        for cancelled in (False, True)
    } | {"idle", "running"}
    missing = sorted(outcomes - known)
    assert not missing, (
        f"{missing} can be a backfill's status and the page has no phrase for it. "
        f"Add each one to {BACKFILL_PAGE_TSX.name} with a shape and a word."
    )


# --- when the database is the thing that fails ----------------------------
def _store_that_fails_for(failing: set[str]):
    """A store step the database refuses, for some messages.

    A row with no owner, rejected when the session writes it out: a deliberately
    real failure rather than a home-made exception, because what matters is the
    state it leaves behind. A statement that failed while the session was
    flushing leaves that session refusing everything afterwards until somebody
    rolls it back, and a made-up exception does not reproduce that.
    """
    real = backfill_mod.store_messages

    async def store_messages(session, rows):
        if any(r["message_id"] in failing for r in rows):
            session.add(
                Message(conversation_id="19:broken", message_id="broken", kind="prompt")
            )
            await session.flush()
        return await real(session, rows)

    return store_messages


@pytest.mark.asyncio
async def test_a_write_that_fails_costs_one_person_not_everybody_after_them(
    licensed_three, monkeypatch
) -> None:
    """One broken write must not be charged to the people who come after it.

    A backfill used to write every person through one shared session, so a
    statement that failed left the next person's perfectly good write failing
    too — with a complaint about a transaction they had nothing to do with, and
    the run then reporting most of the organisation as unreadable because one
    row was bad. Each window now commits through its own session (issue #102),
    and this is the test that says the old behaviour has not come back.
    """
    monkeypatch.setattr(
        backfill_mod, "store_messages", _store_that_fails_for({"p2"})
    )
    graph = FakeGraph(
        {
            # user-2 fails in the first window, so the other two are still to
            # write when the session is left needing a rollback.
            "user-2": [prompt("p2", "2026-07-01T10:00:00Z", session="19:b")],
            "user-1": [prompt("p1", "2026-07-20T10:00:00Z", session="19:a")],
            "user-3": [prompt("p3", "2026-07-20T11:00:00Z", session="19:c")],
        }
    )
    stats = await run_backfill(
        SessionLocal, graph=graph, config=_config(), lookback_days=30, now=NOW
    )

    assert stats["users_failed"] == 1
    assert stats["prompts"] == 2

    async with SessionLocal() as s:
        ids = {mid for (mid,) in (await s.execute(select(Message.message_id))).all()}
        assert ids == {"p1", "p3"}
        rows = await metrics.run_history(s)
        assert rows[0]["state"] == "partial"


@pytest.mark.asyncio
async def test_a_backfill_whose_writes_all_fail_is_still_on_the_record(
    licensed_three, monkeypatch
) -> None:
    """A run that could store nothing still has to show up in Run history.

    The run's own row used to be flushed and not committed, so the rollback that
    a failed write forces discarded it — and "did last night's backfill run?"
    had no answer at all, which is worse than an answer of "it failed".
    """
    monkeypatch.setattr(
        backfill_mod, "store_messages", _store_that_fails_for({"p1", "p2", "p3"})
    )
    graph = FakeGraph(
        {
            f"user-{n}": [prompt(f"p{n}", "2026-07-01T10:00:00Z", session=f"19:{n}")]
            for n in (1, 2, 3)
        }
    )
    stats = await run_backfill(
        SessionLocal, graph=graph, config=_config(), lookback_days=30, now=NOW
    )

    assert stats["users_failed"] == 3
    assert stats["prompts"] == 0

    async with SessionLocal() as s:
        assert (
            await s.execute(select(func.count()).select_from(Message))
        ).scalar_one() == 0
        rows = await metrics.run_history(s)
        assert len(rows) == 1
        assert rows[0]["state"] == "failed"
        assert rows[0]["error"] is not None


class _Interrupted(BaseException):
    """A failure that is deliberately **not** an ``Exception``.

    Cancellation is the real one — a container stopped mid-write — and it is
    what ``except Exception`` has always walked straight past. It cannot be used
    directly here, because :func:`run_backfill` re-raises a cancelled task
    rather than counting it as one person who failed, so this stands in for it
    and reaches the identical code path.
    """


def _store_abandoned_for(failing: set[str]):
    """A store step whose rows land in the transaction and are then abandoned.

    The real write happens — so these are ordinary, valid rows, not a row the
    database would reject — and the worker is interrupted before anything
    commits them. That is the state that mattered: with one session shared by
    everybody, those rows stayed in it and went over the line on the next
    person's commit, or on the run's own final one.
    """
    real = backfill_mod.store_messages

    async def store_messages(session, rows):
        stored = await real(session, rows)
        if any(r["message_id"] in failing for r in rows):
            raise _Interrupted("the worker was stopped mid-write")
        return stored

    return store_messages


@pytest.mark.asyncio
async def test_a_write_abandoned_mid_transaction_is_not_committed_by_somebody_else(
    licensed_three, monkeypatch
) -> None:
    """Nobody else's commit may carry a half-written row over the line.

    This is the hole the ``try``/``except Exception`` never covered (issue
    #102): a failure that is not an ``Exception`` skips the rollback entirely,
    and with one shared session the abandoned rows simply waited there until
    the next person committed — or until the run committed its own outcome at
    the end. Either way, a window the collector never finished writing was
    stored, and its watermark was not, so a re-run would never go back for it.

    A session per window closes that. The interrupted window's transaction
    leaves with its session, the two readable people still land, and the run
    still reports itself honestly as partly done.
    """
    monkeypatch.setattr(
        backfill_mod, "store_messages", _store_abandoned_for({"p2"})
    )
    graph = FakeGraph(
        {
            "user-2": [prompt("p2", "2026-07-01T10:00:00Z", session="19:b")],
            "user-1": [prompt("p1", "2026-07-20T10:00:00Z", session="19:a")],
            "user-3": [prompt("p3", "2026-07-20T11:00:00Z", session="19:c")],
        }
    )
    stats = await run_backfill(
        SessionLocal, graph=graph, config=_config(), lookback_days=30, now=NOW
    )

    assert stats["users_failed"] == 1
    assert stats["prompts"] == 2

    async with SessionLocal() as s:
        ids = {mid for (mid,) in (await s.execute(select(Message.message_id))).all()}
        # The abandoned row is the point of the test: it must not be here.
        assert ids == {"p1", "p3"}
        rows = await metrics.run_history(s)
        assert rows[0]["state"] == "partial"


# --- how much of the tenant a backfill holds at once ----------------------
class _TrackedRows(list):
    """A window's rows, weak-referenceable so a test can watch it being freed.

    A plain ``list`` cannot carry a weak reference; a subclass can, and is in
    every other respect the same object to everything that reads it.
    """


def _counting_fetch(alive: weakref.WeakValueDictionary, peak: list[int]):
    """A fetch step that records how many fetched windows are alive at once.

    Keyed by a counter rather than held in a ``WeakSet``, because a list is not
    hashable — and keyed by a counter rather than by ``id()``, because CPython
    reuses an address as soon as the object at it is freed, which is the exact
    event this is trying to count.
    """
    real = backfill_mod.fetch_messages
    seq = itertools.count()

    async def fetch_messages(graph, user_id, since, until):
        fetched, empty = await real(graph, user_id, since, until)
        rows = _TrackedRows(fetched)
        del fetched
        alive[next(seq)] = rows
        # CPython frees by reference count, so a window still in ``alive`` is a
        # window somebody is still holding. The collect() only sweeps cycles,
        # which would otherwise make this count flap.
        gc.collect()
        peak[0] = max(peak[0], len(alive))
        return rows, empty

    return fetch_messages


@pytest.mark.asyncio
async def test_a_backfill_lets_go_of_each_window_before_asking_for_the_next(
    session, monkeypatch
) -> None:
    """The memory issue #94 was really about, and the reason for the ``del``.

    ``rows`` is an ordinary local in ``do_user``'s frame. Without dropping it,
    a person who has finished a window goes back round the loop and waits at
    the semaphore **still holding that window** — every prompt in it carrying
    the whole Graph envelope in ``raw_json``. ``asyncio.Semaphore`` hands slots
    out first-come-first-served, so everybody finishes window 1 before anybody
    starts window 2, and at that moment the run is holding one full window for
    every person in the tenant. A parked window measured 52.4 KB on the
    25,000-person, 30-day load test, so across that tenant it comes to roughly
    1.2 GB — arithmetic from a measured window rather than a measured total.
    It is invisible at one day's lookback because one day is a single window
    and there is never a previous one to keep.

    So this counts the windows that are alive rather than the bytes they weigh,
    which is the part that has to stay true as the tenant grows. Twelve people
    against three concurrent slots: bounded, that is three or four alive at
    once; unbounded, it climbs to one per person and never comes back down.
    """
    people = [f"user-{n}" for n in range(1, 13)]
    session.add_all([LicensedUser(user_id=u) for u in people])
    await session.commit()

    concurrency = adaptive_concurrency(len(people), settings.ingest_concurrency)
    # If the tenant is not comfortably bigger than the slot count, both the
    # bounded and the unbounded version pass and the test proves nothing.
    assert len(people) > concurrency + 1

    # One prompt in each of the five windows a 30-day lookback splits into, so
    # every window really is fetched and really has rows in it.
    days = (2, 9, 16, 23, 28)
    graph = FakeGraph(
        {
            u: [
                prompt(f"p-{u}-{d}", f"2026-07-{d:02d}T10:00:00Z", session=f"19:{u}-{d}")
                for d in days
            ]
            for u in people
        }
    )

    alive: weakref.WeakValueDictionary = weakref.WeakValueDictionary()
    peak = [0]
    monkeypatch.setattr(backfill_mod, "fetch_messages", _counting_fetch(alive, peak))

    stats = await run_backfill(
        SessionLocal, graph=graph, config=_config(), lookback_days=30, now=NOW
    )

    # The run still collected everything; this is a memory fix, not a trade.
    assert stats.get("users_failed", 0) == 0, stats.get("errors")
    assert stats["prompts"] == len(people) * len(days)

    assert peak[0] <= concurrency + 1, (
        f"{peak[0]} fetched windows were alive at once with {concurrency} slots "
        f"and {len(people)} people. A backfill must not keep a window after it "
        f"has written it — see the del at the end of the window loop in "
        f"worker/backfill.py (issue #94)."
    )
