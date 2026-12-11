"""How much gets analysed, and how a report says whether it saw all of it
(docs/consolidation.md -> Collection and analysis volume).

There is no cost ceiling in the app: what gets analysed is everything, or a
sample from each person per week, and an admin's choice is a Settings
round-trip. Separately, ``api.metrics.analysis_coverage`` is how a report
says its scores rest on only part of the work — scope, a backfill that
analysed fewer days than it collected, or a backlog left by a rate limit.
"""
from __future__ import annotations

from datetime import datetime, timezone

import httpx
import pytest_asyncio
from asgi_lifespan import LifespanManager

from api import metrics
from api.auth import create_access_token
from shared.db import SessionLocal
from shared.models import AppConfig, JobRun


@pytest_asyncio.fixture
async def client():
    from api.main import app

    async with LifespanManager(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
            yield c


def _admin() -> dict[str, str]:
    return {"Authorization": f"Bearer {create_access_token('root', 'admin', oid='root')}"}


# --- Settings round-trip ----------------------------------------------------
async def test_analysis_volume_settings_round_trip(client):
    admin = _admin()
    r = await client.put("/admin/config", json={
        "backfill_days": 100, "analysis_scope": "sample",
        "analysis_sample_per_week": 25, "analysis_backfill_days": 30,
    }, headers=admin)
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["analysis_scope"] == "sample"
    assert body["analysis_sample_per_week"] == 25
    assert body["analysis_backfill_days"] == 30

    got = (await client.get("/admin/config", headers=admin)).json()
    assert got["analysis_scope"] == "sample"
    assert got["analysis_sample_per_week"] == 25
    assert got["analysis_backfill_days"] == 30


async def test_analysis_backfill_days_zero_clears_it(client):
    admin = _admin()
    await client.put("/admin/config", json={"backfill_days": 100, "analysis_backfill_days": 30}, headers=admin)
    cleared = (await client.put("/admin/config", json={"analysis_backfill_days": 0}, headers=admin)).json()
    # 0 means "analyse everything that was collected", not a literal zero days.
    assert cleared["analysis_backfill_days"] is None
    got = (await client.get("/admin/config", headers=admin)).json()
    assert got["analysis_backfill_days"] is None


async def test_analysis_backfill_days_clamps_down_to_the_collection_lookback(client):
    admin = _admin()
    # Asking to analyse 90 days when only 30 are ever collected is not a thing
    # that can happen: the API must clamp it down rather than store a number
    # that quietly lies about how much was judged.
    r = await client.put("/admin/config", json={"backfill_days": 30, "analysis_backfill_days": 90}, headers=admin)
    body = r.json()
    assert body["backfill_days"] == 30
    assert body["analysis_backfill_days"] == 30
    got = (await client.get("/admin/config", headers=admin)).json()
    assert got["analysis_backfill_days"] == 30


async def test_lowering_the_collection_lookback_alone_clamps_the_stored_analysis_span(client):
    admin = _admin()
    await client.put(
        "/admin/config", json={"backfill_days": 365, "analysis_backfill_days": 90}, headers=admin
    )
    # The analysis span is not in this request at all. It still has to come down
    # with the collection span, or the stored pair says 90 days are judged out of
    # a 30-day collection — a number that cannot be true.
    body = (await client.put("/admin/config", json={"backfill_days": 30}, headers=admin)).json()
    assert body["backfill_days"] == 30
    assert body["analysis_backfill_days"] == 30
    got = (await client.get("/admin/config", headers=admin)).json()
    assert got["analysis_backfill_days"] == 30


# --- analysis_coverage -------------------------------------------------------
async def test_analysis_coverage_is_complete_with_nothing_narrowing_it(session):
    session.add(AppConfig(id=1, analysis_scope="everything", analysis_backfill_days=None))
    await session.commit()
    coverage = await metrics.analysis_coverage(session, analysed=10, awaiting=0)
    assert coverage["complete"] is True
    assert coverage["scope"] == "everything"
    assert coverage["sample_per_week"] is None
    assert coverage["analysis_backfill_days"] is None
    assert coverage["backlog"] == 0


async def test_analysis_coverage_is_incomplete_for_a_sample_scope(session):
    session.add(AppConfig(id=1, analysis_scope="sample", analysis_sample_per_week=5))
    await session.commit()
    coverage = await metrics.analysis_coverage(session, analysed=10, awaiting=0)
    assert coverage["complete"] is False
    assert coverage["scope"] == "sample"
    assert coverage["sample_per_week"] == 5


async def test_analysis_coverage_is_incomplete_when_a_backfill_narrowed_the_days(session):
    session.add(AppConfig(id=1, analysis_scope="everything", analysis_backfill_days=14))
    await session.commit()
    coverage = await metrics.analysis_coverage(session, analysed=10, awaiting=0)
    assert coverage["complete"] is False
    assert coverage["analysis_backfill_days"] == 14


async def test_analysis_coverage_is_incomplete_with_a_backlog_from_the_last_run(session):
    session.add(AppConfig(id=1, analysis_scope="everything"))
    session.add(JobRun(
        job_name="scheduled-analysis", status="throttled",
        started_at=datetime(2026, 10, 13, 4, 0, tzinfo=timezone.utc),
        stats={"backlog": 3},
    ))
    await session.commit()
    coverage = await metrics.analysis_coverage(session, analysed=10, awaiting=0)
    assert coverage["complete"] is False
    assert coverage["backlog"] == 3


async def test_analysis_coverage_is_incomplete_with_something_still_awaiting(session):
    session.add(AppConfig(id=1, analysis_scope="everything"))
    await session.commit()
    coverage = await metrics.analysis_coverage(session, analysed=7, awaiting=3)
    assert coverage["complete"] is False
    assert coverage["awaiting"] == 3
    assert coverage["pct"] == 70
