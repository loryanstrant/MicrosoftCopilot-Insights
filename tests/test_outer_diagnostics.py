"""Outer job wrappers must not undo safe inner diagnostics with a traceback."""
import asyncio
from datetime import datetime, timezone
import logging

import pytest

from shared.db import SessionLocal

CANARY = "OUTER_PRIVATE_REPLY_CANARY"


async def fail(*args, **kwargs):
    raise RuntimeError(CANARY)


async def noop(*args, **kwargs):
    return {}


def assert_safe(caplog):
    assert CANARY not in caplog.text
    assert caplog.records
    assert all(record.exc_info is None for record in caplog.records)


async def test_scheduled_collection_and_audit_do_not_log_original_exception(monkeypatch, caplog):
    from worker import main
    monkeypatch.setattr(main, "run_ingest", fail)
    monkeypatch.setattr(main, "run_audit", fail)
    monkeypatch.setattr(main, "_insights_wanted", asyncio.Event())
    with caplog.at_level(logging.INFO):
        await main.scheduled_ingest()
    assert main._insights_wanted.is_set()
    assert "RuntimeError" in caplog.text
    assert_safe(caplog)


async def test_clock_and_configuration_fallbacks_are_safe(monkeypatch, caplog):
    from worker import main

    class BrokenSession:
        async def __aenter__(self):
            raise RuntimeError(CANARY)

        async def __aexit__(self, *args):
            return False

    monkeypatch.setattr(main, "SessionLocal", BrokenSession)
    now = datetime(2026, 12, 1, tzinfo=timezone.utc)
    with caplog.at_level(logging.INFO):
        assert await main.load_interval_hours() == main.DEFAULT_INTERVAL_HOURS
        assert await main.next_azure_cost_run(now=now) == now
    assert_safe(caplog)


async def test_insights_queue_does_not_log_the_original_exception(monkeypatch, caplog):
    from worker import main
    raised = asyncio.Event()

    async def refused(*args, **kwargs):
        raised.set()
        raise RuntimeError(CANARY)

    wanted = asyncio.Event()
    monkeypatch.setattr(main, "_insights_wanted", wanted)
    monkeypatch.setattr(main, "refresh_insights", refused)
    with caplog.at_level(logging.INFO):
        task = asyncio.create_task(main.insights_queue())
        wanted.set()
        try:
            await asyncio.wait_for(raised.wait(), 2)
            await asyncio.sleep(0)
        finally:
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
    assert_safe(caplog)


async def test_derivation_wrapper_does_not_log_original_exception(monkeypatch, caplog):
    from worker import derive
    monkeypatch.setattr(derive, "derive_all", fail)
    with caplog.at_level(logging.INFO):
        assert await derive.derive_quietly(SessionLocal, logger=logging.getLogger("test.safe.derive")) is None
    assert_safe(caplog)


@pytest.mark.parametrize("operation", ["audit", "analysis", "catalogue", "opportunities", "ingest", "users", "backfill", "costs"])
async def test_manual_wrappers_do_not_log_original_exception(monkeypatch, caplog, operation):
    from api.routers import admin, costs
    monkeypatch.setattr(admin, "refresh_insights", noop)
    monkeypatch.setattr(admin, "frustration_quietly", noop)
    monkeypatch.setattr(admin.catalogue_mod, "catalogue_quietly", noop)
    monkeypatch.setattr(admin.opportunities_mod, "opportunities_quietly", noop)
    if operation == "audit":
        monkeypatch.setattr(admin.audit_mod, "is_running", lambda: False)
        monkeypatch.setattr(admin.analysis_mod, "is_running", lambda: False)
        monkeypatch.setattr(admin.audit_mod, "run_audit", fail)
        work = admin._run_audit("fictional-audit")
    elif operation == "analysis":
        monkeypatch.setattr(admin.analysis_mod, "run_analysis", fail)
        work = admin._run_analysis(False)
    elif operation == "catalogue":
        monkeypatch.setattr(admin.catalogue_mod, "run_catalogue", fail)
        work = admin._rebuild_catalogue()
    elif operation == "opportunities":
        monkeypatch.setattr(admin.opportunities_mod, "run_opportunities", fail)
        work = admin._run_opportunities(False)
    elif operation == "ingest":
        monkeypatch.setattr(admin, "run_ingest", fail)
        work = admin._run_manual_ingest()
    elif operation == "users":
        monkeypatch.setattr(admin, "sync_users", fail)
        work = admin._run_user_sync()
    elif operation == "backfill":
        monkeypatch.setattr(admin, "run_backfill", fail)
        work = admin._run_backfill(1)
    else:
        monkeypatch.setattr(costs.costs_mod, "collect_azure_costs", fail)
        work = costs._collect()
    with caplog.at_level(logging.INFO):
        await work
    assert_safe(caplog)
