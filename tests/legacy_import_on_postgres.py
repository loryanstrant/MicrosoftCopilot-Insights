"""Independent-session import races, called only by the isolated PostgreSQL harness."""
import asyncio

import pytest
from sqlalchemy import func, select, update

from shared.models import AppConfig, Message, UsageSourceRecord
from tests.test_dual_source_usage import TENANT
from tests.test_legacy_stored_import import OTHER, legacy_world
from worker import usage_reconcile


async def _writer_state(factory, pid, finished):
    """Observe a real database wait, not an assumed scheduling delay."""
    for _ in range(200):
        async with factory() as probe:
            blockers = await probe.scalar(select(func.pg_blocking_pids(pid)))
        if blockers:
            return True
        if finished.is_set():
            return False
        await asyncio.sleep(0.01)
    raise AssertionError("The competing writer neither completed nor entered a database lock wait")


async def _cancel_remaining(*tasks):
    pending = [t for t in tasks if t is not None]
    for task in pending:
        if not task.done():
            task.cancel()
    await asyncio.gather(*pending, return_exceptions=True)


async def _ownership_race(factory):
    async with factory() as session:
        await legacy_world(session)
    real_lock = usage_reconcile.lock_usage
    real_guard = usage_reconcile._attested_tenant
    attempted, started, acquired, finished = (asyncio.Event() for _ in range(4))
    state = {"guards": 0, "writer": None, "pid": None}

    async def writer():
        async with factory() as session:
            state["pid"] = await session.scalar(select(func.pg_backend_pid()))
            started.set()
            await real_lock(session)
            acquired.set()
            await attempted.wait()
            await session.execute(update(Message).where(Message.message_id == "m1").values(tenant_id=OTHER))
            await session.commit()
            finished.set()

    async def watched_lock(session):
        if state["guards"] >= 2:
            attempted.set()
        await real_lock(session)

    async def guarded(session, tenant):
        state["guards"] += 1
        await real_guard(session, tenant)
        if state["guards"] == 1:
            state["writer"] = asyncio.create_task(writer())
            await asyncio.wait_for(started.wait(), 10)
            # Before the fix the writer already owns the publication lock. With
            # the fix it queues behind preflight, before the content chunk.
            for _ in range(200):
                if acquired.is_set():
                    break
                async with factory() as probe:
                    if await probe.scalar(select(func.pg_blocking_pids(state["pid"]))):
                        break
                await asyncio.sleep(0.01)
            else:
                raise AssertionError("Competing owner did not reach the publication lock")

    importer = None
    try:
        with pytest.MonkeyPatch.context() as patch:
            patch.setattr(usage_reconcile, "lock_usage", watched_lock)
            patch.setattr(usage_reconcile, "_attested_tenant", guarded)
            importer = asyncio.create_task(usage_reconcile.import_stored_sources(
                factory, tenant_id=TENANT, single_tenant_attested=True))
            with pytest.raises(ValueError, match="other than the verified attestation"):
                await asyncio.wait_for(importer, 15)
            await asyncio.wait_for(state["writer"], 10)
        async with factory() as session:
            assert await session.scalar(select(Message.tenant_id)) == OTHER
            assert await session.scalar(select(func.count()).select_from(UsageSourceRecord)) == 0
    finally:
        await _cancel_remaining(importer, state["writer"])


async def _configuration_race(factory):
    async with factory() as session:
        await legacy_world(session)
    real_store = usage_reconcile.store_source_records
    started, finished = asyncio.Event(), asyncio.Event()
    state = {"writer": None, "pid": None, "blocked": False}

    async def writer():
        async with factory() as session:
            state["pid"] = await session.scalar(select(func.pg_backend_pid()))
            started.set()
            await session.execute(update(AppConfig).where(AppConfig.id == 1).values(tenant_id=OTHER))
            await session.commit()
            finished.set()

    async def guarded_store(session, *args, **kwargs):
        state["writer"] = asyncio.create_task(writer())
        await asyncio.wait_for(started.wait(), 10)
        state["blocked"] = await _writer_state(factory, state["pid"], finished)
        assert state["blocked"], "Configuration changed after validation but before stamping committed"
        return await real_store(session, *args, **kwargs)

    importer = None
    try:
        with pytest.MonkeyPatch.context() as patch:
            patch.setattr(usage_reconcile, "store_source_records", guarded_store)
            importer = asyncio.create_task(usage_reconcile.import_stored_sources(
                factory, tenant_id=TENANT, single_tenant_attested=True))
            with pytest.raises(ValueError, match="configured tenant"):
                await asyncio.wait_for(importer, 15)
            await asyncio.wait_for(state["writer"], 10)
        async with factory() as session:
            assert state["blocked"]
            assert await session.scalar(select(AppConfig.tenant_id)) == OTHER
            assert await session.scalar(select(Message.tenant_id)) == TENANT
            assert await session.scalar(select(func.count()).select_from(UsageSourceRecord)) == 1
    finally:
        await _cancel_remaining(importer, state["writer"])


async def check_import_races(factory, clear):
    await clear()
    await _ownership_race(factory)
    print("Checked PostgreSQL: import does not overwrite concurrently committed ownership.", flush=True)
    await clear()
    await _configuration_race(factory)
    print("Checked PostgreSQL: a concurrent configuration writer waits until the import chunk commits.", flush=True)
