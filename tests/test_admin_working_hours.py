"""The working day, as Settings stores it and the API hands it back.

The day is kept as hours past midnight in half-hour steps, because "we start at
half eight" is how a working day is actually described, and because the line it
draws is the one every off-hours verdict is measured against
(:func:`worker.derive.is_off_hours`). Whole hours still work exactly as they
did; these tests are the halves between them, and the two edges that only
appear once the numbers can be fractional and zero.
"""
from __future__ import annotations

import httpx
import pytest_asyncio
from asgi_lifespan import LifespanManager

from api.auth import create_access_token


@pytest_asyncio.fixture
async def client():
    from api.main import app

    async with LifespanManager(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
            yield c


def _admin() -> dict[str, str]:
    return {"Authorization": f"Bearer {create_access_token('root', 'admin', oid='root')}"}


async def test_a_half_hour_working_day_survives_the_round_trip(client):
    admin = _admin()
    r = await client.put(
        "/admin/config",
        json={"work_start_hour": 8.5, "work_end_hour": 17.5},
        headers=admin,
    )
    assert r.status_code == 200, r.text
    assert (r.json()["work_start_hour"], r.json()["work_end_hour"]) == (8.5, 17.5)

    got = (await client.get("/admin/config", headers=admin)).json()
    assert (got["work_start_hour"], got["work_end_hour"]) == (8.5, 17.5)


async def test_an_hour_from_somewhere_other_than_the_dropdowns_is_snapped(client):
    """The form only offers half hours, so a stored 8.37 could never be chosen
    again from the form it came back to. Snap it rather than keep it."""
    admin = _admin()
    body = (await client.put(
        "/admin/config",
        json={"work_start_hour": 8.37, "work_end_hour": 17.8},
        headers=admin,
    )).json()
    assert (body["work_start_hour"], body["work_end_hour"]) == (8.5, 18.0)


async def test_midnight_to_midnight_is_a_whole_day_not_an_empty_one(client):
    """A start of 0 is falsy, and the validation used to lean on that."""
    admin = _admin()
    r = await client.put(
        "/admin/config", json={"work_start_hour": 0, "work_end_hour": 24}, headers=admin
    )
    assert r.status_code == 200, r.text
    assert (r.json()["work_start_hour"], r.json()["work_end_hour"]) == (0.0, 24.0)


async def test_the_day_still_has_to_end_after_it_starts(client):
    admin = _admin()
    r = await client.put(
        "/admin/config", json={"work_start_hour": 17.5, "work_end_hour": 9}, headers=admin
    )
    assert r.status_code == 422, r.text

    # And ending on the same half hour it starts is no day at all.
    same = await client.put(
        "/admin/config", json={"work_start_hour": 9.5, "work_end_hour": 9.5}, headers=admin
    )
    assert same.status_code == 422, same.text


async def test_the_saved_zone_is_shared_with_signed_in_viewers(client):
    admin = _admin()
    viewer = {"Authorization": f"Bearer {create_access_token('viewer', 'viewer', oid='fictional-viewer')}"}

    assert (await client.get("/auth/me")).status_code == 401
    assert (await client.get("/admin/config", headers=viewer)).status_code == 403
    assert (await client.get("/auth/me", headers=viewer)).json()["time_zone"] == "UTC"

    for supplied, saved in [(" Australia/Sydney ", "Australia/Sydney"), ("Asia/Kolkata", "Asia/Kolkata")]:
        reply = await client.put("/admin/config", headers=admin, json={"time_zone": supplied})
        assert reply.status_code == 200, reply.text
        assert reply.json()["time_zone"] == saved
        for headers in (admin, viewer):
            me = await client.get("/auth/me", headers=headers)
            assert me.status_code == 200, me.text
            assert me.json()["time_zone"] == saved

    for headers, supplied, status in [(viewer, "UTC", 403), (admin, "Not/AZone", 422)]:
        rejected = await client.put("/admin/config", headers=headers, json={"time_zone": supplied})
        assert rejected.status_code == status, rejected.text
        assert (await client.get("/auth/me", headers=viewer)).json()["time_zone"] == "Asia/Kolkata"

    reset = await client.put("/admin/config", headers=admin, json={"time_zone": " "})
    assert reset.status_code == 200, reset.text
    assert (await client.get("/auth/me", headers=viewer)).json()["time_zone"] == "UTC"
