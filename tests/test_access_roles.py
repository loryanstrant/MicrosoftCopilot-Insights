"""Who sees what.

Administering the app and reading people's Cowork tasks are separate
permissions: the admin group grants Administration only, and reporting groups
add access back. A blank organisation-view group admits nobody.
"""
from __future__ import annotations

import httpx
import pytest
import pytest_asyncio
from asgi_lifespan import LifespanManager

from api.auth import create_access_token
from shared.db import SessionLocal
from shared.models import AppConfig, AppUser, EntraUser, Conversation
from shared.security import hash_password

# Object IDs, because Administration counts a group as set only when it holds one.
ADMINS = "aaaaaaaa-0000-4000-8000-000000000001"
ORG = "aaaaaaaa-0000-4000-8000-000000000002"


@pytest_asyncio.fixture
async def client(monkeypatch):
    import api.oidc as oidc
    from api.main import app

    members = {ADMINS: {"adm-oid", "adm-org-oid"}, ORG: {"org-oid", "adm-org-oid"}}

    async def _member(principal, group_id, session):
        return principal.object_id in members.get(group_id, set())

    monkeypatch.setattr(oidc, "is_group_member", _member)
    async with LifespanManager(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
            yield c


async def _world(*, org_group: str | None = ORG, demo: bool = False) -> None:
    async with SessionLocal() as s:
        s.add(
            AppConfig(
                id=1,
                admin_group_id=ADMINS,
                org_view_group_id=org_group,
                demo_persona_user_id="org-oid" if demo else None,
            )
        )
        for oid in ("org-oid", "adm-oid", "adm-org-oid", "person-oid"):
            s.add(EntraUser(user_id=oid, upn=f"{oid}@strantheavy.example", display_name=oid, department="Finance"))
            s.add(Conversation(conversation_id=f"t-{oid}", user_id=oid, prompt_count=1, is_cowork=True))
        s.add(AppUser(username="admin", password_hash=hash_password("pw"), role="admin"))
        await s.commit()


def _as(oid: str) -> dict[str, str]:
    token = create_access_token(f"{oid}@strantheavy.example", "viewer", oid=oid, upn=f"{oid}@strantheavy.example")
    return {"Authorization": f"Bearer {token}"}


async def _local_admin(client: httpx.AsyncClient) -> dict[str, str]:
    r = await client.post("/auth/login", json={"username": "admin", "password": "pw"})
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


async def _me(client, headers) -> dict:
    return (await client.get("/auth/me", headers=headers)).json()


@pytest.mark.asyncio
async def test_an_admin_account_sees_administration_only(client):
    """A dedicated admin account in the admin group alone: no coaching, no org pages."""
    await _world()
    h = _as("adm-oid")
    me = await _me(client, h)
    assert me["role"] == "admin"
    assert me["can_view_org"] is False and me["has_personal_view"] is False
    assert (await client.get("/metrics/me/summary", headers=h)).status_code == 403
    for path in ("/metrics/summary", "/metrics/tasks", "/metrics/filters", "/metrics/personal/person-oid"):
        assert (await client.get(path, headers=h)).status_code == 403, path
    assert (await client.get("/admin/overview", headers=h)).status_code == 200
    assert (await client.get("/admin/config", headers=h)).status_code == 200


@pytest.mark.asyncio
async def test_a_reporting_group_adds_access_back_to_an_admin(client):
    await _world()
    h = _as("adm-org-oid")
    me = await _me(client, h)
    assert me["role"] == "admin" and me["can_view_org"] is True and me["has_personal_view"] is True
    assert (await client.get("/metrics/me/summary", headers=h)).status_code == 200
    assert (await client.get("/metrics/summary", headers=h)).status_code == 200


@pytest.mark.asyncio
async def test_the_local_admin_sees_no_reporting_data(client):
    await _world()
    h = await _local_admin(client)
    me = await _me(client, h)
    assert me["can_view_org"] is False and me["has_personal_view"] is False
    assert (await client.get("/metrics/summary", headers=h)).status_code == 403
    assert (await client.get("/metrics/me/summary", headers=h)).status_code == 404


@pytest.mark.asyncio
async def test_with_demo_data_the_local_admin_sees_every_page(client):
    """Evaluating the product needs no Entra: while the data is fictional, the
    local account can look through everything."""
    await _world(demo=True)
    h = await _local_admin(client)
    me = await _me(client, h)
    assert me["can_view_org"] is True and me["has_personal_view"] is True
    assert (await client.get("/metrics/summary", headers=h)).status_code == 200
    assert (await client.get("/metrics/me/summary", headers=h)).status_code == 200


@pytest.mark.asyncio
async def test_a_blank_organisation_group_admits_nobody(client):
    await _world(org_group=None)
    for h in (_as("org-oid"), _as("person-oid"), _as("adm-org-oid")):
        assert (await client.get("/metrics/summary", headers=h)).status_code == 403
    # Everyone keeps their own coaching.
    assert (await client.get("/metrics/me/summary", headers=_as("person-oid"))).status_code == 200


@pytest.mark.asyncio
async def test_the_people_list_needs_the_organisation_group(client):
    """The filter options name every Cowork user, so they are organisation data."""
    await _world()
    assert (await client.get("/metrics/filters", headers=_as("person-oid"))).status_code == 403
    r = await client.get("/metrics/filters", headers=_as("org-oid"))
    assert r.status_code == 200 and len(r.json()["users"]) == 4


@pytest.mark.asyncio
async def test_the_admin_overview_carries_no_names_or_content(client):
    await _world()
    r = await client.get("/admin/overview", headers=_as("adm-oid"))
    assert r.status_code == 200
    body = r.json()
    assert body["data"]["conversations"] == 4 and body["data"]["people_with_conversations"] == 4
    assert body["setup"]["org_view_group"] is True and body["setup"]["admin_group"] is True
    text = r.text
    for oid in ("org-oid", "person-oid", "Finance", "strantheavy.example"):
        assert oid not in text
    # Not for anyone outside the admin group.
    assert (await client.get("/admin/overview", headers=_as("org-oid"))).status_code == 403
