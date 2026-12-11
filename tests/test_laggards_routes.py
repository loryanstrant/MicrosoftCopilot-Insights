"""The Laggards & pairs routes, over HTTP.

Four things here can only be checked from outside the reader module: that both
reports sit behind the organisation-view gate (a list of named colleagues who
used nothing must never be reachable without it), that there is no executive
copy of either, that each table downloads as a spreadsheet with a header a
person can read, and that an unknown table or grouping answers 404 rather than
guessing at what was meant.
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
    """Two licence holders in Finance: one who used Copilot and one who never has."""
    async with SessionLocal() as s:
        s.add(AppConfig(id=1, org_view_group_id=ORG))
        s.add_all(
            [
                EntraUser(
                    user_id="alice", upn="alice@strantheavy.example",
                    display_name="Alice Nguyen", department="Finance",
                    office_location="Melbourne", country="Australia", manager_id="mgr-1",
                ),
                EntraUser(
                    user_id="carol", upn="carol@strantheavy.example",
                    display_name="Carol Mbeki", department="Finance",
                    office_location="Melbourne", country="Australia", manager_id="mgr-1",
                ),
                EntraUser(user_id="mgr-1", display_name="Sam Patel"),
                LicensedUser(user_id="alice"),
                LicensedUser(user_id="carol"),
            ]
        )
        # Only the prompt is retained (ck_messages_prompt_only,
        # docs/specs/prompts-only-retention.md) — a reply is never stored, so
        # there is only ever one message to seed here, not a pair.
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
async def test_both_reports_answer_the_organisation_viewer(client):
    await _world()

    unused = await client.get("/metrics/laggards", headers=_as("alice"))
    assert unused.status_code == 200, unused.text
    body = unused.json()
    assert body["summary"] == {
        "licensed": 2,
        "unused": 1,
        "unused_pct": 50.0,
        "never_used": 1,
        "lapsed": 0,
    }
    assert [p["name"] for p in body["people"]] == ["Carol Mbeki"]
    assert body["people"][0]["last_used_at"] is None
    # No dates chosen, so the page is answering the harsher question and says so.
    assert body["window"]["all_time"] is True

    pairs = await client.get("/metrics/coaching-pairs", headers=_as("alice"))
    assert pairs.status_code == 200, pairs.text
    report = pairs.json()
    assert report["group_by"] == "department"
    # Finance holds two licences, which is under the minimum group size, so it
    # is withheld and counted rather than paired.
    assert report["groups"] == []
    assert report["summary"]["small_groups"] == 1


@pytest.mark.asyncio
async def test_neither_report_is_reachable_without_the_organisation_group(client):
    """Both name colleagues, so both are organisation-view only — and there is
    no executive cut of either, because an executive version of "who used
    nothing" is a list of names with the numbers taken off."""
    await _world()

    for path in (
        "/metrics/laggards",
        "/metrics/laggards/people.csv",
        "/metrics/laggards/departments.csv",
        "/metrics/coaching-pairs",
        "/metrics/coaching-pairs.csv",
    ):
        # Bob is signed in and is not in the organisation-view group.
        assert (await client.get(path, headers=_as("bob"))).status_code == 403, path
        assert (await client.get(path)).status_code == 401, path

    # Checked against the two routers rather than by asking for one: an unknown
    # path under /metrics falls through to the single-page app's own index,
    # which answers 200, so a 404 is not something this can wait for.
    from api.routers import metrics as metrics_routes

    org = {r.path for r in metrics_routes.router.routes}
    executive = {r.path for r in metrics_routes.exec_router.routes}
    assert {"/metrics/laggards", "/metrics/coaching-pairs"} <= org
    assert not [p for p in executive if "laggard" in p or "coaching-pairs" in p]


@pytest.mark.asyncio
async def test_every_table_downloads_as_a_spreadsheet(client):
    await _world()

    people = await client.get("/metrics/laggards/people.csv", headers=_as("alice"))
    assert people.status_code == 200, people.text
    assert people.headers["content-type"].startswith("text/csv")
    assert 'filename="copilot-unused-licences-' in people.headers["content-disposition"]
    rows = _rows(people.text)
    assert rows[0][0] == "Person"
    assert rows[1][0] == "Carol Mbeki"
    assert len(rows[1]) == len(rows[0])

    for table, first in (("departments", "Department"), ("offices", "Office")):
        r = await client.get(f"/metrics/laggards/{table}.csv", headers=_as("alice"))
        assert r.status_code == 200, r.text
        rows = _rows(r.text)
        assert rows[0][0] == first
        assert len(rows[1]) == len(rows[0])

    for group_by, first in (
        ("department", "Department"),
        ("manager", "Team (manager)"),
        ("office", "Office"),
    ):
        r = await client.get(
            f"/metrics/coaching-pairs.csv?group_by={group_by}", headers=_as("alice")
        )
        assert r.status_code == 200, r.text
        assert f'filename="copilot-coaching-pairs-{group_by}-' in r.headers[
            "content-disposition"
        ]
        assert _rows(r.text)[0][0] == first


@pytest.mark.asyncio
async def test_a_table_or_grouping_nobody_built_is_a_404(client):
    await _world()
    for path in (
        "/metrics/laggards/teams.csv",
        "/metrics/coaching-pairs?group_by=country",
        "/metrics/coaching-pairs.csv?group_by=country",
    ):
        assert (await client.get(path, headers=_as("alice"))).status_code == 404, path
