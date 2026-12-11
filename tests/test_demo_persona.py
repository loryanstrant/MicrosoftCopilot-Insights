"""The demo persona binding, which is what makes the personal pages evaluable.

The personal view needs a directory identity, and the local password admin has
none — so before this existed, anyone evaluating with demo data could never open
the personal pages the README advertises. Loading demo data now binds the local
admin to one of the seeded directory users.

The claims worth holding onto:

- with no binding stored, nothing changes: the local admin still has no personal
  view, so a real deployment that never seeded demo data is unaffected;
- with a binding, the local admin sees that person's tasks and nobody else's,
  and the sidebar names the person rather than the account;
- the binding comes from stored config, never from the request, so it is not a
  way to ask for somebody else's tasks.
"""
from __future__ import annotations

from datetime import date, datetime, timezone

import httpx
import pytest
import pytest_asyncio
from asgi_lifespan import LifespanManager

from shared.db import SessionLocal
from shared.models import (
    AppConfig,
    AppUser,
    EntraUser,
    Conversation,
)
from shared.security import hash_password

PERSONA = "user-02"
PERSONA_NAME = "Elsie Duarte"
PERSONA_UPN = "elsie.duarte@strantheavy.example"
SOMEONE_ELSE = "user-07"


@pytest_asyncio.fixture
async def client():
    from api.main import app

    async with LifespanManager(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
            yield c


async def _seed(*, bind: bool) -> None:
    async with SessionLocal() as s:
        s.add(AppUser(username="admin", password_hash=hash_password("pw"), role="admin"))
        s.add(
            EntraUser(
                user_id=PERSONA, display_name=PERSONA_NAME, upn=PERSONA_UPN
            )
        )
        s.add(EntraUser(user_id=SOMEONE_ELSE, display_name="Grace Mbeki"))
        for uid, n in ((PERSONA, 2), (SOMEONE_ELSE, 5)):
            for i in range(n):
                s.add(
                    Conversation(
                        conversation_id=f"19:{uid}-{i}",
                        user_id=uid,
                        started_at=datetime(2026, 9, 1, 9, i, tzinfo=timezone.utc),
                        conversation_date=date(2026, 9, 1),
                        prompt_count=1,
                        is_cowork=True,
                    )
                )
        s.add(
            AppConfig(id=1, demo_persona_user_id=PERSONA if bind else None)
        )
        await s.commit()


async def _admin_headers(client: httpx.AsyncClient) -> dict[str, str]:
    r = await client.post("/auth/login", json={"username": "admin", "password": "pw"})
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


@pytest.mark.asyncio
async def test_without_a_binding_the_local_admin_has_no_personal_view(client):
    """A deployment that never seeded demo data behaves exactly as before."""
    await _seed(bind=False)
    headers = await _admin_headers(client)

    me = (await client.get("/auth/me", headers=headers)).json()
    assert me["has_personal_view"] is False

    r = await client.get("/metrics/me/summary", headers=headers)
    assert r.status_code == 404


@pytest.mark.asyncio
async def test_a_bound_local_admin_sees_that_person_and_no_one_else(client):
    await _seed(bind=True)
    headers = await _admin_headers(client)

    me = (await client.get("/auth/me", headers=headers)).json()
    assert me["has_personal_view"] is True
    # The sidebar names the person on screen, not the account they signed in as.
    assert me["display_name"] == PERSONA_NAME
    assert me["upn"] == PERSONA_UPN
    assert me["username"] == "admin"

    summary = (await client.get("/metrics/me/summary", headers=headers)).json()
    assert summary["user_id"] == PERSONA
    assert summary["name"] == PERSONA_NAME
    # Their two tasks, not the other person's five.
    assert summary["tasks"] == 2


@pytest.mark.asyncio
async def test_the_binding_cannot_be_overridden_by_the_request(client):
    """The personal routes take no user parameter, and adding one changes
    nothing — otherwise the binding would be a way to read anyone's tasks."""
    await _seed(bind=True)
    headers = await _admin_headers(client)

    body = (
        await client.get(
            f"/metrics/me/tasks?user={SOMEONE_ELSE}", headers=headers
        )
    ).json()
    assert {t["user_id"] for t in body} == {PERSONA}
    assert len(body) == 2


@pytest.mark.asyncio
async def test_a_successful_ingest_retires_the_binding():
    """Real data has arrived, so the stand-in must go.

    An operator who forgets to press "Clear demo data" would otherwise keep
    seeing a fictional person's tasks as their own personal page, sitting
    alongside live tenant data.
    """
    from shared.db import SessionLocal as factory
    from shared.models import AppConfig as Config
    from worker.ingest import run_ingest

    await _seed(bind=True)

    class FakeGraph:
        async def iter_licensed_users(self, sku_ids):
            if False:  # pragma: no cover - an empty async generator
                yield {}

        async def get_subscribed_skus(self):
            return []

        async def iter_directory_users(self):
            if False:  # pragma: no cover
                yield {}

        async def iter_enterprise_interactions(
            self, user_id, since, until, *, page_size=100
        ):
            if False:  # pragma: no cover
                yield {}

        async def aclose(self):
            pass

    async with SessionLocal() as s:
        cfg = await s.get(Config, 1)
        cfg.tenant_id = "tenant"
        await s.commit()
        config = await s.get(Config, 1)

    await run_ingest(
        factory,
        graph=FakeGraph(),
        config=config,
        job_name="test",
        now=datetime(2026, 9, 29, tzinfo=timezone.utc),
    )

    async with SessionLocal() as s:
        assert (await s.get(Config, 1)).demo_persona_user_id is None


@pytest.mark.asyncio
async def test_a_local_viewer_account_does_not_inherit_the_persona(client):
    """The binding is for whoever loaded the demo data, not for every password
    account in the deployment."""
    from api.auth import create_access_token

    await _seed(bind=True)
    async with SessionLocal() as s:
        s.add(AppUser(username="reader", password_hash=hash_password("pw"), role="viewer"))
        await s.commit()
    token = create_access_token("reader", "viewer")
    headers = {"Authorization": f"Bearer {token}"}

    me = (await client.get("/auth/me", headers=headers)).json()
    assert me["has_personal_view"] is False
    assert (await client.get("/metrics/me/summary", headers=headers)).status_code == 404
