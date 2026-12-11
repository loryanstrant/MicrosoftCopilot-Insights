"""Settings shows the worker's schedule, not a timestamp inferred from run history."""
from __future__ import annotations

import asyncio
from datetime import datetime, timedelta, timezone

import httpx

from api.auth import create_access_token
from api.main import app
from shared.db import SessionLocal
from shared.models import AppConfig, IngestState
from shared.refresh_schedule import MAX_SCHEDULE_AGE, SCHEDULE_KEY, publish_schedule, read_schedule
from worker import main as worker_main


async def test_worker_publishes_actual_future_run(monkeypatch, tmp_path):
    monkeypatch.setenv("WORKER_HEARTBEAT_FILE", str(tmp_path / "heartbeat"))
    async with SessionLocal() as session:
        session.add(AppConfig(schedule_interval_hours=6))
        await session.commit()
    started = asyncio.Event()
    original_info = worker_main.logger.info

    def observe_start(message, *args, **kwargs):
        original_info(message, *args, **kwargs)
        if message == "Worker started (env=%s).":
            started.set()

    async def future_cost_run():
        return datetime.now(timezone.utc) + timedelta(days=1)

    monkeypatch.setattr(worker_main.logger, "info", observe_start)
    monkeypatch.setattr(worker_main, "next_azure_cost_run", future_cost_run)
    before = datetime.now(timezone.utc)
    runner = asyncio.create_task(worker_main.main())
    try:
        # The schedule commits before startup finishes. Cancelling at that commit
        # can skip shutdown and leave an unrelated cost job holding the test DB.
        async with asyncio.timeout(5):
            await started.wait()
        async with SessionLocal() as session:
            planned = await read_schedule(session, 6)
        assert planned is not None
        after = datetime.now(timezone.utc)
        assert before + timedelta(hours=6) <= planned <= after + timedelta(hours=6)
    finally:
        runner.cancel()
        await runner


async def test_admin_only_and_only_reports_a_current_schedule():
    path = "/admin/refresh-schedule"
    admin = {"Authorization": f"Bearer {create_access_token('test-admin', 'admin', oid='test-admin')}"}
    viewer = {"Authorization": f"Bearer {create_access_token('test-viewer', 'viewer', oid='test-viewer')}"}
    now = datetime.now(timezone.utc)
    later = now + timedelta(hours=6)

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        assert (await client.get(path)).status_code == 401
        assert (await client.get(path, headers=viewer)).status_code == 403

        async with SessionLocal() as session:
            await publish_schedule(session, later, 6)
        assert (await client.get(path, headers=admin)).json() == {"configured": False, "next_refresh_at": None}

        async with SessionLocal() as session:
            session.add(AppConfig(tenant_id="fictional", client_id="local", client_secret_encrypted="test", schedule_interval_hours=6))
            await session.commit()
        entry = (await client.get(path, headers=admin)).json()
        assert entry["configured"] is True
        assert datetime.fromisoformat(entry["next_refresh_at"]) == later

        saved = await client.put("/admin/config", headers=admin, json={"schedule_interval_hours": 12})
        assert saved.status_code == 200
        pending = {"configured": True, "next_refresh_at": None}
        assert (await client.get(path, headers=admin)).json() == pending

        async with SessionLocal() as session:
            await publish_schedule(session, later, 12)
        assert datetime.fromisoformat((await client.get(path, headers=admin)).json()["next_refresh_at"]) == later

        async with SessionLocal() as session:
            await publish_schedule(session, now - timedelta(seconds=1), 12)
        assert (await client.get(path, headers=admin)).json() == pending

        async with SessionLocal() as session:
            await publish_schedule(session, now + timedelta(hours=12), 12)
            state = await session.get(IngestState, SCHEDULE_KEY)
            state.last_run_at = now - MAX_SCHEDULE_AGE - timedelta(seconds=1)
            await session.commit()
        assert (await client.get(path, headers=admin)).json() == pending

        async with SessionLocal() as session:
            cfg = await session.get(AppConfig, 1)
            cfg.schedule_interval_hours = 48  # Bypass validation to simulate an older stored value.
            await publish_schedule(session, later, 24)
        assert datetime.fromisoformat((await client.get(path, headers=admin)).json()["next_refresh_at"]) == later
