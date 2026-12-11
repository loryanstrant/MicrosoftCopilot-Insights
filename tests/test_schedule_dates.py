"""Schedules date selection over the real endpoint, on SQLite and PostgreSQL.

The PostgreSQL assertion is also called by pages_on_postgres.py in CI. It uses
isolated transactions there, so the boundary check leaves no rows behind.
"""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

import httpx
import pytest
import pytest_asyncio

from api.auth import create_access_token
from api.main import app
from api.metrics import TaskFilter
from api.schedules import schedules_list
from shared.models import AppConfig, AppUser, EntraUser, Schedule
from shared.security import hash_password

UTC = timezone.utc
DAY = date(2026, 10, 20)
START = datetime(2026, 10, 20, tzinfo=UTC)
END = START + timedelta(days=1)


def fixtures() -> list:
    def schedule(sid, first, last, **kwargs):
        return Schedule(
            schedule_id=f"date-check-{sid}", user_id="date-check-person",
            kind="scheduled", brief="Summarise the recent changes.",
            cadence="daily", cadence_label="Daily", runs=7,
            first_run=first, last_run=last, **kwargs,
        )

    return [
        EntraUser(user_id="date-check-person", display_name="Test person", department="Operations", country="AU", manager_id="date-check-manager"),
        schedule("before", START - timedelta(days=2), START - timedelta(microseconds=1)),
        schedule("start", START, START),
        schedule("late", START.replace(hour=23), END - timedelta(microseconds=1)),
        schedule("end", END, END),
        schedule("after", END + timedelta(days=1), END + timedelta(days=2)),
        schedule("spanning", START - timedelta(days=10), END + timedelta(days=10)),
        schedule("never", None, None),
        schedule("no-first", None, START),
        schedule("no-last", START, None),
        schedule("excluded", START, START, excluded=True),
        Schedule(schedule_id="date-check-repeated", user_id="date-check-person", kind="repeated", brief="Review the recent changes.", cadence="irregular", cadence_label="As needed", runs=3, first_run=START, last_run=START),
    ]


def ids(rows):
    return {r["schedule_id"].removeprefix("date-check-") for r in rows}


async def assert_boundaries(session):
    """One shared content check, not just SQL planning on empty PostgreSQL."""
    session.add_all(fixtures())
    await session.flush()
    assert ids(await schedules_list(session, f=TaskFilter(date_from=DAY, date_to=DAY))) == {"start", "late", "spanning"}
    assert ids(await schedules_list(session, f=TaskFilter(date_from=DAY))) == {"start", "late", "end", "after", "spanning"}
    assert ids(await schedules_list(session, f=TaskFilter(date_to=DAY))) == {"before", "start", "late", "spanning"}
    assert {"never", "no-first", "no-last"} <= ids(await schedules_list(session, f=TaskFilter()))


async def test_timestamp_boundaries(session):
    await assert_boundaries(session)


@pytest_asyncio.fixture
async def client(session):
    session.add_all(fixtures())
    session.add(AppConfig(id=1, time_zone="Australia/Sydney"))
    session.add(AppUser(username="date-check-reader", password_hash=hash_password("not-a-live-password"), role="viewer", view_scope="reader"))
    await session.commit()
    token = create_access_token("date-check-reader", "viewer")
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test", headers={"Authorization": f"Bearer {token}"}) as c:
        yield c


async def test_the_endpoint_narrows_then_reset_restores_every_schedule(client):
    plain = await client.get("/metrics/schedules")
    assert plain.status_code == 200
    selected = await client.get("/metrics/schedules?date_from=2026-10-20&date_to=2026-10-20")
    assert selected.status_code == 200
    assert ids(selected.json()) == {"start", "late", "spanning"}
    # Selection chooses schedules; stored totals keep the whole history.
    assert all(r["runs"] == 7 for r in selected.json())
    assert len(plain.json()) == 9
    reset = await client.get("/metrics/schedules")
    assert reset.json() == plain.json()


@pytest.mark.parametrize("query", ["user=date-check-person", "department=Operations", "manager=date-check-manager", "country=AU"])
async def test_dates_compose_with_each_person_slicer(client, query):
    r = await client.get(f"/metrics/schedules?date_from=2026-10-20&date_to=2026-10-20&{query}")
    assert r.status_code == 200
    assert ids(r.json()) == {"start", "late", "spanning"}
    absent = await client.get("/metrics/schedules?date_from=2026-10-20&date_to=2026-10-20&user=nobody")
    assert absent.json() == []


async def test_existing_checkbox_and_hidden_choices_keep_their_meaning(client):
    r = await client.get("/metrics/schedules?date_from=2026-10-20&date_to=2026-10-20&include_repeated=true&include_excluded=true&kind=typed&app=Word")
    assert r.status_code == 200
    assert ids(r.json()) == {"start", "late", "spanning", "repeated", "excluded"}


async def test_bad_date_is_rejected_and_no_match_is_empty(client):
    assert (await client.get("/metrics/schedules?date_from=bad")).status_code == 422
    r = await client.get("/metrics/schedules?date_from=2025-01-01&date_to=2025-01-31")
    assert r.status_code == 200 and r.json() == []
    reversed_range = await client.get("/metrics/schedules?date_from=2026-10-21&date_to=2026-10-19")
    assert reversed_range.status_code == 200 and reversed_range.json() == []


async def test_maximum_day_does_not_overflow(client):
    r = await client.get("/metrics/schedules?date_to=9999-12-31")
    assert r.status_code == 200
    assert ids(r.json()) == {"before", "start", "late", "end", "after", "spanning"}
