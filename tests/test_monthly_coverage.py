"""A quiet day is not a collection gap; successful read spans are evidence."""
from datetime import date, datetime, timezone

from api.usage import AppFilter, usage_report
from shared.models import Conversation, EntraUser, IngestState, LicensedUser


def at(day: str) -> datetime:
    return datetime.fromisoformat(day).replace(tzinfo=timezone.utc)


async def test_months_without_collection_evidence_are_unverified(session):
    session.add_all([
        EntraUser(user_id="user-01", department="Operations"),
        LicensedUser(user_id="user-01"),
        Conversation(conversation_id="demo-one", user_id="user-01", app_name="Word",
                     conversation_date=date(2026, 8, 20)),
        # Outer watermarks and activity dates cannot prove gap-free coverage.
        IngestState(key="backfillstart:user-01", watermark=at("2026-08-01")),
        IngestState(key="backfill:user-01", watermark=at("2026-11-01")),
    ])
    await session.commit()
    report = await usage_report(session, f=AppFilter(date_from=date(2026, 8, 1), date_to=date(2026, 10, 31)))
    assert report["monthly"][0]["conversations"] == 1
    assert report["monthly_coverage"][0]["state"] == "unverified"


async def seed_activity(session):
    session.add_all([
        EntraUser(user_id="user-01", department="Operations"),
        EntraUser(user_id="user-02", department="Finance"),
        LicensedUser(user_id="user-01"), LicensedUser(user_id="user-02"),
        Conversation(conversation_id="demo-aug", user_id="user-01", app_name="Word",
                     conversation_date=date(2026, 8, 20)),
        Conversation(conversation_id="demo-sep", user_id="user-01", app_name="Word",
                     conversation_date=date(2026, 9, 20)),
        Conversation(conversation_id="demo-oct", user_id="user-01", app_name="Word",
                     conversation_date=date(2026, 10, 20)),
    ])
    await session.commit()


async def test_quiet_days_do_not_make_a_gap_and_first_month_is_partial(session):
    from shared.collection_coverage import record_spans
    await seed_activity(session)
    await record_spans(session, [(uid, at("2026-08-15"), at("2026-11-01"))
                                for uid in ("user-01", "user-02")])
    await session.commit()
    report = await usage_report(session, f=AppFilter(date_from=date(2026, 8, 1), date_to=date(2026, 10, 31)))
    rows = report["monthly_coverage"]
    assert [r["state"] for r in rows] == ["partial", "complete", "complete"]
    assert [r["covered"] for r in rows] == [0, 2, 2]
    assert rows[0]["partial"] == 2
    # A person with no conversations still belongs to the coverage population.
    assert all(r["people"] == 2 for r in rows)
    assert [m["conversations"] for m in report["monthly"]] == [1, 1, 1]
    assert [m["Word"] for m in report["monthly"]] == [1, 1, 1]


async def test_internal_gap_does_not_merge_and_a_later_read_can_fill_it(session):
    from shared.collection_coverage import record_spans
    from shared.models import CollectionCoverage
    from sqlalchemy import select
    await seed_activity(session)
    await record_spans(session, [("user-01", at("2026-07-31"), at("2026-09-10")),
                                ("user-01", at("2026-09-12"), at("2026-11-01"))])
    await session.commit()
    f = AppFilter(users=["user-01"], date_from=date(2026, 8, 1), date_to=date(2026, 10, 31))
    rows = (await usage_report(session, f=f))["monthly_coverage"]
    assert [r["state"] for r in rows] == ["complete", "partial", "complete"]
    # Strict overlap joins BOTH prior spans, not just whichever was read first.
    await record_spans(session, [("user-01", at("2026-09-09"), at("2026-09-13"))])
    await session.commit()
    stored = (await session.execute(select(CollectionCoverage))).scalars().all()
    assert len(stored) == 1
    assert [r["state"] for r in (await usage_report(session, f=f))["monthly_coverage"]] == ["complete"] * 3


async def test_missing_quiet_person_evidence_and_filters_are_honest(session):
    from shared.collection_coverage import record_spans
    await seed_activity(session)
    await record_spans(session, [("user-01", at("2026-07-31"), at("2026-11-01"))])
    await session.commit()
    rows = (await usage_report(session, f=AppFilter(date_from=date(2026, 8, 1), date_to=date(2026, 10, 31))))["monthly_coverage"]
    assert all(r["state"] == "unverified" and r["unverified"] == 1 for r in rows)
    rows = (await usage_report(session, f=AppFilter(departments=["Operations"], date_from=date(2026, 8, 1), date_to=date(2026, 10, 31))))["monthly_coverage"]
    assert all(r["state"] == "complete" and r["people"] == 1 for r in rows)
    empty = (await usage_report(session, f=AppFilter(users=["nobody"])))["monthly_coverage"]
    assert len(empty) == 1 and empty[0]["state"] == "unverified" and empty[0]["people"] == 0


async def test_unlicensed_activity_owner_counts_and_date_selection_is_separate(session):
    from shared.collection_coverage import record_spans
    await seed_activity(session)
    session.add(Conversation(conversation_id="demo-departed", user_id="departed", app_name="Word",
                             conversation_date=date(2026, 9, 21)))
    await record_spans(session, [(uid, at("2026-07-31"), at("2026-11-01"))
                                for uid in ("user-01", "user-02")])
    await session.commit()
    rows = (await usage_report(session, f=AppFilter(date_from=date(2026, 9, 15),
                                                 date_to=date(2026, 9, 30))))["monthly_coverage"]
    assert rows[0]["people"] == 3 and rows[0]["unverified"] == 1
    assert rows[0]["selection_partial"] is True
    rows = (await usage_report(session, f=AppFilter(users=["user-01"],
                         date_from=date(2026, 9, 15), date_to=date(2026, 9, 30))))["monthly_coverage"]
    assert rows[0]["state"] == "complete" and rows[0]["selection_partial"] is True


async def test_adjacent_exclusive_bounds_do_not_hide_a_missing_instant(session):
    from shared.collection_coverage import record_spans
    await seed_activity(session)
    await record_spans(session, [("user-01", at("2026-08-31"), at("2026-09-15")),
                                ("user-01", at("2026-09-15"), at("2026-10-01"))])
    await session.commit()
    row = (await usage_report(session, f=AppFilter(users=["user-01"],
               date_from=date(2026, 9, 1), date_to=date(2026, 9, 30))))["monthly_coverage"][0]
    assert row["state"] == "partial"


async def test_incremental_successful_empty_reads_have_evidence(session):
    from shared.db import SessionLocal
    from shared.models import CollectionCoverage
    from shared.collection_coverage import utc
    from sqlalchemy import select
    from tests.test_ingest import _fake_graph, _config, NOW
    from worker.ingest import run_ingest
    from datetime import timedelta
    await run_ingest(SessionLocal, graph=_fake_graph({}), config=_config(), now=NOW)
    rows = (await session.execute(select(CollectionCoverage))).scalars().all()
    assert len(rows) == 2
    # No durable replay proof exists yet, so the first successful empty read
    # establishes the approved month-long baseline, including its lower bound.
    assert all(utc(r.started_at) == NOW - timedelta(days=30, seconds=1) and utc(r.ended_at) == NOW for r in rows)
    from shared.models import Message
    assert (await session.scalars(select(Message))).all() == []


async def test_failed_incremental_write_never_claims_coverage(session, monkeypatch):
    from shared.db import SessionLocal
    from shared.models import CollectionCoverage
    from sqlalchemy import select
    from tests.test_ingest import _fake_graph, _config, NOW
    import worker.ingest as ingest
    import pytest
    async def broken_store(*args):
        raise RuntimeError("write refused")
    monkeypatch.setattr(ingest, "store_messages", broken_store)
    with pytest.raises(RuntimeError, match="write refused"):
        await ingest.run_ingest(SessionLocal, graph=_fake_graph(), config=_config(), now=NOW)
    assert (await session.execute(select(CollectionCoverage))).scalars().all() == []


async def test_empty_backfill_reads_count_but_failed_person_does_not(session):
    from shared.db import SessionLocal
    from shared.models import CollectionCoverage
    from shared.collection_coverage import utc
    from sqlalchemy import select
    from tests.test_backfill import FlakyGraph, _config, NOW
    from worker.backfill import run_backfill
    from datetime import timedelta
    session.add_all([LicensedUser(user_id="user-1"), LicensedUser(user_id="user-2")])
    await session.commit()
    await run_backfill(SessionLocal, graph=FlakyGraph({}, drops={"user-2"}),
                       config=_config(), lookback_days=30, now=NOW)
    rows = (await session.execute(select(CollectionCoverage))).scalars().all()
    assert len(rows) == 1 and rows[0].user_id == "user-1"
    assert utc(rows[0].started_at) == NOW - timedelta(days=30)
    assert utc(rows[0].ended_at) == NOW


async def test_span_evidence_rolls_back_with_data(session):
    from shared.collection_coverage import record_spans
    from shared.db import SessionLocal
    from shared.models import CollectionCoverage
    from sqlalchemy import select
    await record_spans(session, [("user-01", at("2026-08-15"), at("2026-11-01"))])
    await session.rollback()
    async with SessionLocal() as other:
        assert (await other.execute(select(CollectionCoverage))).scalars().all() == []


async def test_empty_coverage_population_has_no_synthetic_person(session):
    from api.collection_coverage import monthly_coverage
    from sqlalchemy import select
    result = await monthly_coverage(session, AppFilter(), ["2026-09"], select(Conversation.user_id))
    assert result[0]["people"] == result[0]["covered"] == result[0]["partial"] == result[0]["unverified"] == 0
    assert result[0]["state"] == "unverified"


async def test_sqlite_simultaneous_writers_do_not_lose_spans(session):
    import asyncio
    from shared.db import SessionLocal
    from shared.collection_coverage import record_spans, utc
    from shared.models import CollectionCoverage
    from sqlalchemy import select
    entered, release, second_started, second_recorded = (asyncio.Event() for _ in range(4))
    async def first():
        async with SessionLocal() as s:
            await record_spans(s, [("user-01", at("2026-07-31"), at("2026-09-15"))])
            entered.set()
            await release.wait()
            await s.commit()
    async def second():
        await entered.wait()
        async with SessionLocal() as s:
            second_started.set()
            await record_spans(s, [("user-01", at("2026-09-14"), at("2026-11-01"))])
            second_recorded.set()
            await s.commit()
    a, b = asyncio.create_task(first()), asyncio.create_task(second())
    try:
        await asyncio.wait_for(second_started.wait(), 5)
        await asyncio.sleep(.1)
        assert not second_recorded.is_set()
        release.set()
        await asyncio.wait_for(asyncio.gather(a, b), 5)
    finally:
        release.set()
        for task in (a, b):
            if not task.done(): task.cancel()
        await asyncio.gather(a, b, return_exceptions=True)
    rows = (await session.execute(select(CollectionCoverage))).scalars().all()
    assert len(rows) == 1
    assert utc(rows[0].started_at) == at("2026-07-31")
    assert utc(rows[0].ended_at) == at("2026-11-01")


def test_usage_exposes_coverage_without_reintroducing_hatching():
    from pathlib import Path
    page = (Path(__file__).resolve().parents[1] / "frontend/src/pages/UsagePage.tsx").read_text()
    assert 'shape={' not in page
    assert '<pattern' not in page
    assert 'partlyReadMonth(coverage.get(month))' in page
    assert 'Only partly read' in page
    assert 'monthCoverageLabel(coverage.get(month))' in page
    assert 'emptyMonthLabel(conversations ?? 0, coverage.get(month))' in page
    assert 'Empty months ({emptyMonths.size})' in page


def test_unavailable_or_loading_charts_do_not_claim_no_activity():
    from pathlib import Path
    page = (Path(__file__).resolve().parents[1] / "frontend/src/pages/UsagePage.tsx").read_text()
    assert 'result?.query === query ? result : undefined' in page
    assert 'setResult({ query, report: null })' in page
    assert '!current && <p role="status"' in page
    assert 'current && !report &&' in page
    assert 'Could not load Usage' in page
    assert 'show={!!report && panels.length === 0' in page
    assert 'report && panels.length === 0 && activeCount > 0' in page
