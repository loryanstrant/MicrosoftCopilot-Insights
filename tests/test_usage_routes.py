"""The Where it's used and Leaderboards routes, over HTTP.

Three things here can only be checked from outside the reader modules: that
both pages sit behind the organisation-view gate (a ranked list of named groups
must never be reachable without it), that each table downloads as a spreadsheet
with a header a person can read, and that an unknown table or board is a 404
rather than a 500.
"""
from __future__ import annotations

import csv
import io
from datetime import datetime, timezone

import httpx
import pytest
import pytest_asyncio
from asgi_lifespan import LifespanManager

from api import usage
from api.auth import create_access_token
from shared.db import SessionLocal
from shared.models import AppConfig, EntraUser, LicensedUser, Message
from tests._payloads import BIZCHAT
from worker.conversations import rebuild_conversations

AT = datetime(2026, 10, 2, 9, 0, tzinfo=timezone.utc)
ORG = "org-group"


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
    async with SessionLocal() as s:
        s.add(AppConfig(id=1, org_view_group_id=ORG))
        s.add_all(
            [
                EntraUser(
                    user_id="alice", upn="alice@strantheavy.example",
                    display_name="Alice Nguyen", department="Finance",
                    office_location="Melbourne", country="Australia", manager_id="mgr-1",
                ),
                EntraUser(user_id="mgr-1", display_name="Sam Patel"),
                LicensedUser(user_id="alice"),
            ]
        )
        # Copilot's reply is never stored (docs/specs/prompts-only-retention.md);
        # one retained prompt is all this world needs.
        s.add(
            Message(
                conversation_id="chat-1",
                message_id="chat-1-prompt",
                user_id="alice",
                kind="prompt",
                created_at=AT,
                text="What is our leave policy?",
                text_length=25,
                word_count=5,
                app_class=BIZCHAT,
                conversation_type="bizchat",
                locale="en-au",
                prompt_origin="typed",
            )
        )
        await s.flush()
        await rebuild_conversations(s, ["chat-1"])
        await s.commit()


def _rows(text: str) -> list[list[str]]:
    return list(csv.reader(io.StringIO(text[len(usage.BOM):])))


@pytest.mark.asyncio
async def test_both_pages_answer_the_organisation_viewer(client):
    await _world()

    where = await client.get("/metrics/where-used", headers=_as("alice"))
    assert where.status_code == 200, where.text
    body = where.json()
    assert body["summary"]["conversations"] == 1
    assert body["summary"]["busiest_surface"] == "Copilot Chat at work"
    assert [o["office"] for o in body["offices"]] == ["Melbourne"]
    assert [lang["language"] for lang in body["languages"]] == ["English"]

    boards = await client.get("/metrics/leaderboards", headers=_as("alice"))
    assert boards.status_code == 200, boards.text
    assert [d["department"] for d in boards.json()["departments"]] == ["Finance"]
    assert boards.json()["limit"] == 20

    cut = await client.get("/metrics/leaderboards?limit=5", headers=_as("alice"))
    assert cut.json()["limit"] == 5
    # Below the floor is a bad request, not a board of one row.
    assert (await client.get("/metrics/leaderboards?limit=1",
                             headers=_as("alice"))).status_code == 422


@pytest.mark.asyncio
async def test_neither_page_is_reachable_without_the_organisation_group(client):
    """A ranked list of named groups is the opposite of the executive cut's
    promise, so it is organisation-view only and never on an executive page."""
    await _world()

    for path in (
        "/metrics/where-used",
        "/metrics/leaderboards",
        "/metrics/where-used/offices.csv",
        "/metrics/leaderboards/departments.csv",
    ):
        # Bob is signed in and is not in the organisation-view group.
        assert (await client.get(path, headers=_as("bob"))).status_code == 403, path
        assert (await client.get(path)).status_code == 401, path
    # And there is no executive copy of either page. Checked against the two
    # routers rather than by asking for one: an unknown path under /metrics
    # falls through to the single-page app's own index, which answers 200, so a
    # 404 is not something this can wait for.
    from api.routers import metrics as metrics_routes

    org = {r.path for r in metrics_routes.router.routes}
    executive = {r.path for r in metrics_routes.exec_router.routes}
    assert {"/metrics/leaderboards", "/metrics/where-used"} <= org
    assert not [
        p for p in executive if "leaderboard" in p or "where-used" in p
    ]


@pytest.mark.asyncio
async def test_every_table_downloads_as_a_spreadsheet(client):
    await _world()

    expected = {
        "surfaces": "Surface",
        "offices": "Office",
        "countries": "Country",
        "languages": "Language",
    }
    for table, first in expected.items():
        r = await client.get(f"/metrics/where-used/{table}.csv", headers=_as("alice"))
        assert r.status_code == 200, r.text
        assert r.headers["content-type"].startswith("text/csv")
        assert f'filename="copilot-where-used-{table}-' in r.headers["content-disposition"]
        rows = _rows(r.text)
        assert rows[0][0] == first
        assert len(rows[1]) == len(rows[0])

    for board, first in (("departments", "Department"), ("offices", "Office"),
                         ("managers", "Manager")):
        r = await client.get(f"/metrics/leaderboards/{board}.csv", headers=_as("alice"))
        assert r.status_code == 200, r.text
        rows = _rows(r.text)
        assert rows[0][0] == first
        assert len(rows[1]) == len(rows[0])

    # The offices table is the same rollup on both pages, so it exports the
    # same columns rather than a second nearly-identical shape.
    page = _rows((await client.get("/metrics/where-used/offices.csv",
                                   headers=_as("alice"))).text)
    board = _rows((await client.get("/metrics/leaderboards/offices.csv",
                                    headers=_as("alice"))).text)
    assert page[0] == board[0]


@pytest.mark.asyncio
async def test_a_table_or_board_nobody_built_is_a_404(client):
    await _world()
    for path in ("/metrics/where-used/devices.csv", "/metrics/leaderboards/people.csv"):
        assert (await client.get(path, headers=_as("alice"))).status_code == 404
