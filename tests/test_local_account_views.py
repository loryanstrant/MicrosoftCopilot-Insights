"""Local password accounts given a reporting view, for evaluating without Entra.

The claims worth holding onto:

- an account with no view (every real install) is exactly what its role allows;
- ``user`` sees only its persona's *Your coaching*; ``exec`` adds the executive
  pages; ``org`` adds the organisation pages; none of them administers;
- a local admin with no view still sees no reporting data;
- the view comes from the database, so changing it bites at once.
"""
from __future__ import annotations

from datetime import date

import httpx
import pytest
import pytest_asyncio
from asgi_lifespan import LifespanManager
from sqlalchemy import select

from scripts.local_account import apply
from shared.db import SessionLocal
from shared.models import AppConfig, AppUser, EntraUser, Conversation, ConversationInsight

PW = "a-long-enough-password"
PERSONA, PERSONA_UPN = "fin-0", "fin-0@strantheavy.example"


@pytest_asyncio.fixture
async def client():
    from api.main import app

    async with LifespanManager(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
            yield c


async def _world() -> None:
    async with SessionLocal() as s:
        s.add(AppConfig(id=1))
        for i in range(6):
            oid = f"fin-{i}"
            s.add(EntraUser(user_id=oid, upn=f"{oid}@strantheavy.example", display_name=f"Person {i}", department="Finance"))
            s.add(Conversation(conversation_id=f"t-{oid}", user_id=oid, prompt_count=2, conversation_date=date(2026, 10, 5)))
            s.add(ConversationInsight(conversation_id=f"t-{oid}", kind="typed"))
        await s.commit()
    await apply([
        {"username": "eval-user", "password": PW, "view": "user", "persona": PERSONA_UPN},
        {"username": "eval-exec", "password": PW, "view": "exec", "persona": PERSONA},
        {"username": "eval-org", "password": PW, "view": "org", "persona": PERSONA},
        {"username": "eval-admin", "password": PW, "role": "admin"},
        {"username": "plain", "password": PW},
    ])


async def _login(client, username: str) -> dict[str, str]:
    r = await client.post("/auth/login", json={"username": username, "password": PW})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


async def _can(client, h) -> dict[str, int]:
    paths = {
        "me": "/metrics/me/summary",
        "exec": "/metrics/exec/summary",
        "org": "/metrics/summary",
        "admin": "/admin/config",
    }
    return {k: (await client.get(p, headers=h)).status_code for k, p in paths.items()}


@pytest.mark.asyncio
async def test_each_view_gets_its_own_pages_and_no_more(client):
    await _world()
    expected = {
        "eval-user": {"me": 200, "exec": 403, "org": 403, "admin": 403},
        "eval-exec": {"me": 200, "exec": 200, "org": 403, "admin": 403},
        "eval-org": {"me": 200, "exec": 200, "org": 200, "admin": 403},
        "eval-admin": {"me": 404, "exec": 403, "org": 403, "admin": 200},
        "plain": {"me": 404, "exec": 403, "org": 403, "admin": 403},
    }
    for username, want in expected.items():
        assert await _can(client, await _login(client, username)) == want, username


@pytest.mark.asyncio
async def test_me_reflects_the_view_and_names_the_persona(client):
    await _world()
    me = (await client.get("/auth/me", headers=await _login(client, "eval-exec"))).json()
    assert me["role"] == "viewer" and me["can_view_exec"] is True and me["can_view_org"] is False
    assert me["has_personal_view"] is True and me["display_name"] == "Person 0"
    summary = (await client.get("/metrics/me/summary", headers=await _login(client, "eval-user"))).json()
    assert summary["user_id"] == PERSONA


@pytest.mark.asyncio
async def test_clearing_the_view_bites_at_once(client):
    await _world()
    h = await _login(client, "eval-org")
    assert (await client.get("/metrics/summary", headers=h)).status_code == 200
    await apply([{"username": "eval-org", "password": PW, "view": "none", "persona": PERSONA}])
    assert (await client.get("/metrics/summary", headers=h)).status_code == 403
    async with SessionLocal() as s:
        acct = await s.scalar(select(AppUser).where(AppUser.username == "eval-org"))
        assert acct.view_scope is None and acct.persona_user_id is None


@pytest.mark.asyncio
async def test_the_script_refuses_bad_input(client):
    await _world()
    for spec in (
        {"username": "x", "password": "short", "view": "org"},
        {"username": "x", "password": PW, "view": "user"},
        {"username": "x", "password": PW, "view": "everything"},
        {"username": "x", "password": PW, "view": "org", "persona": "nobody@strantheavy.example"},
    ):
        with pytest.raises(SystemExit):
            await apply([spec])
