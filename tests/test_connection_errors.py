"""Test connection explains a tenant Microsoft can't find instead of failing."""
from __future__ import annotations

import pytest

from api.routers import admin
from shared.crypto import encrypt
from shared.models import AppConfig


@pytest.mark.asyncio
async def test_unknown_tenant_is_reported_not_raised(session, monkeypatch):
    session.add(AppConfig(id=1, tenant_id="nope", client_id="c", client_secret_encrypted=encrypt("s"), copilot_sku_ids=[]))
    await session.commit()

    async def boom(cfg):
        raise ValueError("Unable to get authority configuration")

    monkeypatch.setattr(admin, "test_graph_connection", boom)
    out = await admin.test_connection(session=session)
    assert out.ok is False and "Tenant ID" in out.detail
