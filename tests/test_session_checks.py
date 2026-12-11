"""A signed token can't be revoked, so what it claims is re-checked each request."""
from __future__ import annotations

import httpx
import pytest
import pytest_asyncio
from asgi_lifespan import LifespanManager
from sqlalchemy import delete

from api.auth import create_access_token
from shared.db import SessionLocal
from shared.models import AppConfig, AppUser
from shared.security import hash_password

ACCESS = "access-group"


@pytest_asyncio.fixture
async def client():
    from api.main import app

    async with LifespanManager(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
            yield c


async def _login(client, username: str, password: str = "pw") -> dict[str, str]:
    r = await client.post("/auth/login", json={"username": username, "password": password})
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


@pytest.mark.asyncio
async def test_a_deleted_local_account_loses_access_at_once(client):
    async with SessionLocal() as s:
        s.add(AppUser(username="deputy", password_hash=hash_password("pw"), role="admin"))
        await s.commit()
    h = await _login(client, "deputy")
    assert (await client.get("/admin/config", headers=h)).status_code == 200

    async with SessionLocal() as s:
        await s.execute(delete(AppUser).where(AppUser.username == "deputy"))
        await s.commit()
    r = await client.get("/admin/config", headers=h)
    assert r.status_code == 401 and "no longer exists" in r.json()["detail"]


@pytest.mark.asyncio
async def test_a_demoted_local_account_loses_admin_at_once(client):
    """The role comes from the database, not from the token."""
    async with SessionLocal() as s:
        s.add(AppUser(username="deputy", password_hash=hash_password("pw"), role="admin"))
        await s.commit()
    h = await _login(client, "deputy")
    async with SessionLocal() as s:
        await s.execute(AppUser.__table__.update().where(AppUser.username == "deputy").values(role="viewer"))
        await s.commit()
    assert (await client.get("/admin/config", headers=h)).status_code == 403


@pytest.mark.asyncio
async def test_a_forged_role_claim_on_a_local_account_is_ignored(client):
    async with SessionLocal() as s:
        s.add(AppUser(username="reader", password_hash=hash_password("pw"), role="viewer"))
        await s.commit()
    token = create_access_token("reader", "admin")
    assert (await client.get("/admin/config", headers={"Authorization": f"Bearer {token}"})).status_code == 403


@pytest.mark.asyncio
async def test_leaving_the_access_group_ends_an_entra_session(client, monkeypatch):
    import api.oidc as oidc

    members = {"ada-oid"}

    async def _member(principal, group_id, session):
        return group_id == ACCESS and principal.object_id in members

    monkeypatch.setattr(oidc, "is_group_member", _member)
    async with SessionLocal() as s:
        s.add(AppConfig(id=1, report_access_group_id=ACCESS))
        await s.commit()
    token = create_access_token("ada@strantheavy.example", "viewer", oid="ada-oid", upn="ada@strantheavy.example")
    h = {"Authorization": f"Bearer {token}"}
    assert (await client.get("/auth/me", headers=h)).status_code == 200

    members.clear()
    r = await client.get("/auth/me", headers=h)
    assert r.status_code == 401 and "no longer in the group" in r.json()["detail"]


@pytest.mark.asyncio
async def test_without_an_access_group_entra_sessions_are_not_checked(client, monkeypatch):
    import api.oidc as oidc

    async def _boom(principal, group_id, session):
        raise AssertionError("no group is set, so nothing should be asked")

    monkeypatch.setattr(oidc, "is_group_member", _boom)
    token = create_access_token("ada@strantheavy.example", "viewer", oid="ada-oid", upn="ada@strantheavy.example")
    assert (await client.get("/auth/me", headers={"Authorization": f"Bearer {token}"})).status_code == 200
