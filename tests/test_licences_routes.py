"""The Licences routes, over HTTP.

Three things can only be checked from outside the reader module: that all three
sit behind the organisation-view gate (what the tenant pays for is a cost, not
something every signed-in colleague is handed), that both tables download as a
spreadsheet with a header a person can read, and that the shared date slicer
actually reaches the report — the other slicers on the same bar do not apply
here, so the one that does has to be shown working.
"""
from __future__ import annotations

import csv
import io
from datetime import date, timedelta

import pytest
import pytest_asyncio
from asgi_lifespan import LifespanManager
import httpx

from api import usage
from api.auth import create_access_token
from shared.db import SessionLocal
from shared.models import AppConfig, LicenseCount, LicensedUser

ORG = "org-group"
DAY = date(2026, 10, 1)
M365 = "f1b2c3d4-0001-4a00-9000-000000000001"
SALES = "f1b2c3d4-0002-4a00-9000-000000000002"


@pytest_asyncio.fixture
async def client(monkeypatch):
    """Alice is in the organisation-view group; Bob is not."""
    import api.oidc as oidc
    from api.main import app

    async def _member(principal, group_id, session):
        return group_id == ORG and principal.object_id == "alice"

    monkeypatch.setattr(oidc, "is_group_member", _member)
    async with LifespanManager(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
            yield c


def _as(oid: str) -> dict[str, str]:
    upn = f"{oid}@strantheavy.example"
    return {
        "Authorization": f"Bearer {create_access_token(upn, 'viewer', oid=oid, upn=upn)}"
    }


async def _world() -> None:
    """Strant Heavy Industries: three collected days, two subscriptions each."""
    async with SessionLocal() as s:
        s.add(AppConfig(id=1, org_view_group_id=ORG))
        for i, (seats, assigned) in enumerate(((100, 70), (100, 80), (150, 110))):
            day = DAY + timedelta(days=i)
            s.add(
                LicenseCount(
                    recorded_date=day, sku_id=M365, sku_name="Microsoft 365 Copilot",
                    status="Enabled", enabled=seats - 20, allocated=assigned - 15,
                    available=(seats - 20) - (assigned - 15),
                )
            )
            s.add(
                LicenseCount(
                    recorded_date=day, sku_id=SALES,
                    sku_name="Microsoft 365 Copilot for Sales", status="Enabled",
                    enabled=20, allocated=15, available=5,
                )
            )
        s.add_all([LicensedUser(user_id=f"shi-{i}@strantheavy.example") for i in range(90)])
        await s.commit()


def _rows(text: str) -> list[list[str]]:
    return list(csv.reader(io.StringIO(text[len(usage.BOM):])))


@pytest.mark.asyncio
async def test_the_organisation_viewer_gets_seats_summed_across_subscriptions(client):
    await _world()

    r = await client.get("/metrics/licences", headers=_as("alice"))
    assert r.status_code == 200, r.text
    body = r.json()

    assert [d["date"] for d in body["history"]] == [
        "2026-10-01",
        "2026-10-02",
        "2026-10-03",
    ]
    s = body["summary"]
    assert s["as_at"] == "2026-10-03"
    assert s["seats"] == 150
    assert s["assigned"] == 110
    assert s["unassigned"] == 40
    assert s["subscriptions"] == 2
    assert s["seats_change"] == 50
    assert s["assigned_change"] == 40
    assert s["days_recorded"] == 3
    assert s["days_missing"] == 0
    assert s["history_from"] == "2026-10-01"
    assert s["history_to"] == "2026-10-03"
    assert s["holders"] == 90
    assert s["holders_gap"] == 20

    # The latest day's subscriptions, biggest first, adding up to the total.
    assert [x["name"] for x in body["subscriptions"]] == [
        "Microsoft 365 Copilot",
        "Microsoft 365 Copilot for Sales",
    ]
    assert sum(x["seats"] for x in body["subscriptions"]) == s["seats"]


@pytest.mark.asyncio
async def test_no_licence_route_is_reachable_without_the_organisation_group(client):
    """What the tenant pays for is a cost figure, so all three sit behind the
    same gate as every other organisation-wide page."""
    await _world()

    for path in (
        "/metrics/licences",
        "/metrics/licences/history.csv",
        "/metrics/licences/subscriptions.csv",
    ):
        # Bob is signed in and is not in the organisation-view group.
        assert (await client.get(path, headers=_as("bob"))).status_code == 403, path
        assert (await client.get(path)).status_code == 401, path
        assert (await client.get(path, headers=_as("alice"))).status_code == 200, path

    # Checked against the routers rather than by asking for a path: an unknown
    # path under /metrics falls through to the single-page app's own index,
    # which answers 200.
    from api.routers import metrics as metrics_routes

    org = {r.path for r in metrics_routes.router.routes}
    executive = {r.path for r in metrics_routes.exec_router.routes}
    assert {
        "/metrics/licences",
        "/metrics/licences/history.csv",
        "/metrics/licences/subscriptions.csv",
    } <= org
    assert not [p for p in executive if "licence" in p]


@pytest.mark.asyncio
async def test_both_licence_tables_download_as_a_spreadsheet(client):
    await _world()

    history = await client.get("/metrics/licences/history.csv", headers=_as("alice"))
    assert history.status_code == 200, history.text
    assert history.headers["content-type"].startswith("text/csv")
    assert 'filename="copilot-licences-' in history.headers["content-disposition"]
    rows = _rows(history.text)
    assert rows[0] == [
        "Date", "Seats", "Assigned", "Unassigned", "Assigned %",
        "Suspended", "Warning", "Locked out", "Subscriptions",
    ]
    assert rows[1][0] == "2026-10-01"
    assert rows[1][1] == "100"
    assert len(rows) == 4
    assert all(len(r) == len(rows[0]) for r in rows)

    subs = await client.get("/metrics/licences/subscriptions.csv", headers=_as("alice"))
    assert subs.status_code == 200, subs.text
    assert subs.headers["content-type"].startswith("text/csv")
    assert 'filename="copilot-subscriptions-' in subs.headers["content-disposition"]
    rows = _rows(subs.text)
    assert rows[0] == [
        "Subscription", "Subscription ID", "Seats", "Assigned", "Unassigned",
        "Assigned %", "Status",
    ]
    assert rows[1][0] == "Microsoft 365 Copilot"
    assert len(rows) == 3
    assert all(len(r) == len(rows[0]) for r in rows)


@pytest.mark.asyncio
async def test_the_date_slicer_narrows_the_page_and_the_export(client):
    await _world()

    r = await client.get(
        "/metrics/licences?date_from=2026-10-02&date_to=2026-10-02", headers=_as("alice")
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert [d["date"] for d in body["history"]] == ["2026-10-02"]
    s = body["summary"]
    assert s["as_at"] == "2026-10-02"
    assert s["seats"] == 100
    assert s["assigned"] == 80
    assert s["window_from"] == "2026-10-02"
    # The record's own edges are unchanged by the window, so the page can say
    # the history is wider than what is being drawn.
    assert s["history_from"] == "2026-10-01"
    assert s["history_to"] == "2026-10-03"

    export = await client.get(
        "/metrics/licences/history.csv?date_from=2026-10-02&date_to=2026-10-02",
        headers=_as("alice"),
    )
    assert export.status_code == 200, export.text
    rows = _rows(export.text)
    assert len(rows) == 2
    assert rows[1][0] == "2026-10-02"


@pytest.mark.asyncio
async def test_the_slicers_that_do_not_apply_are_accepted_rather_than_rejected(client):
    """The filter bar is one shared control. Arriving from Usage with a
    department chosen must not 422 the page — the department is ignored,
    because Graph reports seats for the tenant and not per person."""
    await _world()

    r = await client.get(
        "/metrics/licences?department=Finance&user=alice&app=bizchat",
        headers=_as("alice"),
    )
    assert r.status_code == 200, r.text
    assert r.json()["summary"]["seats"] == 150
