"""Security hardening: sign-in throttling, response headers, production API docs."""
from __future__ import annotations

import httpx
import pytest
from asgi_lifespan import LifespanManager

from api.main import _CSP, app
from shared.models import AppUser
from shared.security import hash_password


def _client(host: str = "http://test") -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=host)


@pytest.mark.asyncio
async def test_repeated_failures_lock_the_username(session):
    session.add(AppUser(username="admin", password_hash=hash_password("right"), role="admin"))
    await session.commit()
    async with LifespanManager(app), _client() as c:
        for _ in range(5):
            r = await c.post("/auth/login", json={"username": "admin", "password": "wrong"})
            assert r.status_code == 401
        # Locked now — even the right password is refused until the window passes.
        r = await c.post("/auth/login", json={"username": "Admin", "password": "right"})
        assert r.status_code == 429
        assert "15 minutes" in r.json()["detail"]


@pytest.mark.asyncio
async def test_success_clears_earlier_failures(session):
    session.add(AppUser(username="admin", password_hash=hash_password("right"), role="admin"))
    await session.commit()
    async with LifespanManager(app), _client() as c:
        for _ in range(4):
            await c.post("/auth/login", json={"username": "admin", "password": "wrong"})
        assert (await c.post("/auth/login", json={"username": "admin", "password": "right"})).status_code == 200
        for _ in range(4):
            await c.post("/auth/login", json={"username": "admin", "password": "wrong"})
        assert (await c.post("/auth/login", json={"username": "admin", "password": "right"})).status_code == 200


@pytest.mark.asyncio
async def test_security_headers_on_every_response(session):
    async with LifespanManager(app), _client() as c:
        r = await c.get("/health")
        assert r.headers["x-content-type-options"] == "nosniff"
        assert r.headers["x-frame-options"] == "DENY"
        assert r.headers["content-security-policy"] == _CSP
        assert "strict-transport-security" not in r.headers
        r = await c.get("/health", headers={"x-forwarded-proto": "https"})
        assert r.headers["strict-transport-security"].startswith("max-age=")


def test_production_switches_off_api_docs(monkeypatch):
    import importlib

    import api.main as main_mod
    from shared.config import settings

    monkeypatch.setattr(settings, "app_env", "production")
    prod = importlib.reload(main_mod)
    try:
        assert prod.app.docs_url is None and prod.app.openapi_url is None
    finally:
        monkeypatch.setattr(settings, "app_env", "test")
        importlib.reload(main_mod)


def _fake_request(forwarded: str | None, peer: str = "10.0.0.9"):
    from types import SimpleNamespace

    headers = {"x-forwarded-for": forwarded} if forwarded is not None else {}
    return SimpleNamespace(headers=headers, client=SimpleNamespace(host=peer))


def test_client_address_ignores_client_supplied_forwarded_entries(monkeypatch):
    from api.routers.auth import _client_address
    from shared.config import settings

    monkeypatch.setattr(settings, "trusted_proxy_hops", 1)
    # The client sent "1.1.1.1"; our proxy appended the real address.
    assert _client_address(_fake_request("1.1.1.1, 203.0.113.5")) == "203.0.113.5"
    assert _client_address(_fake_request("203.0.113.5")) == "203.0.113.5"
    # No header at all (not via a proxy): fall back to the socket peer.
    assert _client_address(_fake_request(None)) == "10.0.0.9"


def test_client_address_with_no_trusted_proxy_uses_the_peer(monkeypatch):
    from api.routers.auth import _client_address
    from shared.config import settings

    monkeypatch.setattr(settings, "trusted_proxy_hops", 0)
    assert _client_address(_fake_request("1.1.1.1, 203.0.113.5")) == "10.0.0.9"


@pytest.mark.asyncio
async def test_a_stranger_cannot_lock_the_admin_out_from_another_address(session):
    session.add(AppUser(username="admin", password_hash=hash_password("right"), role="admin"))
    await session.commit()
    attacker = {"x-forwarded-for": "203.0.113.5"}
    owner = {"x-forwarded-for": "198.51.100.7"}
    async with LifespanManager(app), _client() as c:
        for _ in range(5):
            r = await c.post("/auth/login", json={"username": "admin", "password": "wrong"}, headers=attacker)
            assert r.status_code == 401
        r = await c.post("/auth/login", json={"username": "admin", "password": "wrong"}, headers=attacker)
        assert r.status_code == 429
        # The real administrator, from elsewhere, is unaffected.
        r = await c.post("/auth/login", json={"username": "admin", "password": "right"}, headers=owner)
        assert r.status_code == 200


@pytest.mark.asyncio
async def test_spoofed_forwarded_for_does_not_reset_the_address_limit(session):
    async with LifespanManager(app), _client() as c:
        for i in range(20):
            # A different invented username and a different forged first entry each
            # time; the proxy-appended address on the right is the same.
            r = await c.post(
                "/auth/login",
                json={"username": f"user{i}", "password": "x"},
                headers={"x-forwarded-for": f"10.9.8.{i}, 203.0.113.5"},
            )
            assert r.status_code == 401
        r = await c.post(
            "/auth/login",
            json={"username": "another", "password": "x"},
            headers={"x-forwarded-for": "10.9.8.99, 203.0.113.5"},
        )
        assert r.status_code == 429


def test_expired_failures_are_swept_when_the_table_grows(monkeypatch):
    import time

    from api.routers import auth as auth_routes

    monkeypatch.setattr(auth_routes, "_PRUNE_AT", 10)
    long_ago = time.monotonic() - auth_routes._FAIL_WINDOW - 1
    for i in range(20):
        auth_routes._failures[f"user:ghost{i}"] = [long_ago]
    auth_routes._prune(time.monotonic())
    assert auth_routes._failures == {}
