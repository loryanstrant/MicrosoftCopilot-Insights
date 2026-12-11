"""The reporting access a local administrator keeps when the demo data goes.

While demo data is loaded, a local password account with the admin role sees
every reporting page for one reason only: the demo persona binding, through
``api.auth._demo_admin``. Both things that retire that binding — *Clear demo
data* and a successful collection run — would otherwise leave the only
administrator of a deployment with no reporting pages at all and no screen that
could give them back, because a local account carries no Entra object ID and no
access group can admit one.

The claims worth holding onto:

- a local admin with no view of its own still sees the organisation pages after
  the binding is cleared, and sees them because the account now carries the view
  itself, not because any demo is still loaded;
- the same holds when a successful ingest retires the binding, and the run says
  so in its stats;
- an admin that already had an explicit view keeps exactly that one, and is not
  widened to the organisation pages;
- a local viewer is not promoted, and an Entra sign-in is untouched: those still
  see what their role and their groups allow and nothing else.
"""
from __future__ import annotations

from datetime import datetime, timezone

import pytest
from sqlalchemy import func, select

from api.auth import CurrentUser, can_view_org
from scripts.seed_demo import clear
from shared.db import SessionLocal
from shared.models import AppConfig, AppUser, EntraUser
from shared.security import hash_password

PW = "a-long-enough-password"
PERSONA = "user-02"
ENTRA_ADMIN_OID = "adm-oid"


async def _world() -> None:
    """Demo data loaded: the binding is set and the local admin is relying on it.

    Three password accounts, because the fix has to tell them apart: the plain
    local administrator (nothing but the admin role), an administrator somebody
    has already given the executive view, and an ordinary viewer.
    """
    async with SessionLocal() as s:
        s.add(AppConfig(id=1, demo_persona_user_id=PERSONA))
        s.add(
            EntraUser(
                user_id=PERSONA,
                upn=f"{PERSONA}@strantheavy.example",
                display_name="Elsie Duarte",
                department="Finance",
            )
        )
        s.add(AppUser(username="admin", password_hash=hash_password(PW), role="admin"))
        s.add(
            AppUser(
                username="exec-admin",
                password_hash=hash_password(PW),
                role="admin",
                view_scope="exec",
                persona_user_id=PERSONA,
            )
        )
        s.add(AppUser(username="viewer", password_hash=hash_password(PW), role="viewer"))
        await s.commit()


async def _current(username: str) -> CurrentUser:
    """The :class:`CurrentUser` a request from this account resolves to.

    Assembled the way :func:`api.auth.get_current_user` assembles it — role and
    view read from the database on every request, never from the token — so what
    the assertions below ask :func:`api.auth.can_view_org` is the same question a
    real request asks it.
    """
    async with SessionLocal() as s:
        account = await s.scalar(select(AppUser).where(AppUser.username == username))
        assert account is not None, username
        return CurrentUser(
            username=username,
            role=account.role,
            view_scope=account.view_scope,
            persona_user_id=account.persona_user_id,
        )


async def _sees_org(user: CurrentUser) -> bool:
    """Whether the organisation pages open for this user, asked of the real rule."""
    async with SessionLocal() as s:
        return await can_view_org(user, s)


async def _account(username: str) -> AppUser:
    async with SessionLocal() as s:
        return await s.scalar(select(AppUser).where(AppUser.username == username))


class _FakeGraph:
    """A tenant with nothing in it. The collection has to *succeed*, not find
    anything: retiring the persona is what a successful run does."""

    async def iter_licensed_users(self, sku_ids):
        if False:  # pragma: no cover - an empty async generator
            yield {}

    async def get_subscribed_skus(self):
        return []

    async def iter_directory_users(self):
        if False:  # pragma: no cover
            yield {}

    async def iter_enterprise_interactions(self, user_id, since, until, *, page_size=100):
        if False:  # pragma: no cover
            yield {}

    async def aclose(self):
        pass


@pytest.mark.asyncio
async def test_a_local_admin_keeps_the_organisation_pages_after_the_demo_is_cleared():
    await _world()
    # Before: the pages open because the binding is set, and nothing else.
    assert await _sees_org(await _current("admin")) is True

    stats = await clear()

    assert stats["local_admin_view_kept"] == ["admin"]
    async with SessionLocal() as s:
        # The binding really has gone, so what follows is not it still working.
        assert (await s.get(AppConfig, 1)).demo_persona_user_id is None
    assert await _sees_org(await _current("admin")) is True


@pytest.mark.asyncio
async def test_a_local_admin_keeps_them_when_an_ingest_retires_the_persona():
    """The path nobody presses a button for: a real collection run succeeds."""
    from worker.ingest import run_ingest

    await _world()
    async with SessionLocal() as s:
        cfg = await s.get(AppConfig, 1)
        cfg.tenant_id = "tenant"
        await s.commit()
        config = await s.get(AppConfig, 1)

    stats = await run_ingest(
        SessionLocal,
        graph=_FakeGraph(),
        config=config,
        job_name="test",
        now=datetime(2026, 9, 29, tzinfo=timezone.utc),
    )

    assert stats["demo_persona_retired"] is True
    assert stats["local_admin_view_kept"] == ["admin"]
    async with SessionLocal() as s:
        assert (await s.get(AppConfig, 1)).demo_persona_user_id is None
    assert await _sees_org(await _current("admin")) is True


@pytest.mark.asyncio
async def test_an_admin_that_already_has_a_view_is_left_exactly_as_it_was():
    """Somebody chose that view deliberately; keeping access is not widening it."""
    await _world()
    await clear()

    account = await _account("exec-admin")
    assert account.view_scope == "exec" and account.persona_user_id == PERSONA
    # The executive pages, as before — not the organisation ones.
    assert await _sees_org(await _current("exec-admin")) is False


@pytest.mark.asyncio
async def test_a_local_viewer_account_is_not_promoted():
    await _world()
    await clear()

    assert (await _account("viewer")).view_scope is None
    assert await _sees_org(await _current("viewer")) is False


@pytest.mark.asyncio
async def test_an_entra_administrator_is_not_affected():
    """An Entra sign-in has no ``app_users`` row, so there is nothing here to
    change: their access comes from the configured groups, and clearing the demo
    data touches neither the groups nor them."""
    await _world()
    entra_admin = CurrentUser(username="admin@strantheavy.example", role="admin", oid=ENTRA_ADMIN_OID)
    assert await _sees_org(entra_admin) is False

    async with SessionLocal() as s:
        before = await s.scalar(select(func.count()).select_from(AppUser))
    await clear()

    assert await _sees_org(entra_admin) is False
    async with SessionLocal() as s:
        # No account was created for them, and none was removed either.
        assert await s.scalar(select(func.count()).select_from(AppUser)) == before
