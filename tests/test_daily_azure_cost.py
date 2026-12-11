"""Azure costs have a daily clock independent of usage collection and analysis."""
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock

import pytest

from shared.db import SessionLocal
from shared.models import JobRun
from worker import main, insights

NOW = datetime(2026, 11, 27, 0, 0, tzinfo=timezone.utc)


async def test_no_cost_history_is_due_now():
    assert await main.next_azure_cost_run(now=NOW) == NOW


@pytest.mark.parametrize('age', [2, 27])
async def test_cost_clock_survives_restart_and_catches_up(session, age):
    session.add(JobRun(job_name='manual-azure-cost', status='success', started_at=NOW - timedelta(hours=age)))
    session.add(JobRun(job_name='scheduled', status='failed', started_at=NOW))
    await session.commit()
    assert await main.next_azure_cost_run(now=NOW) == max(NOW, NOW - timedelta(hours=age) + timedelta(days=1))


async def test_cost_job_runs_without_ingest_or_analysis(monkeypatch):
    cost = AsyncMock(return_value={'rows': 2})
    monkeypatch.setattr(main, 'costs_quietly', cost)
    monkeypatch.setattr(main, 'run_ingest', AsyncMock(side_effect=AssertionError('usage must not run')))
    await main.scheduled_azure_cost()
    cost.assert_awaited_once_with(SessionLocal, job_name='scheduled-azure-cost')


async def test_scheduled_analysis_does_not_duplicate_the_cost_read(monkeypatch):
    from tests.test_insights_refresh import _patch_all_stages, _EXPECTED_ORDER
    calls, _ = _patch_all_stages(monkeypatch)
    result = await insights.refresh_insights(object(), prefix='scheduled', include_azure_cost=False)
    assert calls == [name for name in _EXPECTED_ORDER if name != 'costs_quietly']
    assert result['azure_cost']['skipped']


async def test_worker_registers_independent_daily_cost_job(monkeypatch, tmp_path):
    import asyncio
    seen = {}
    class Scheduler:
        def start(self): pass
        def add_job(self, func, trigger, *, id, **kwargs):
            seen[id] = (func, trigger, kwargs)
        def get_job(self, id): return None
        def shutdown(self, **kwargs): pass
    monkeypatch.setenv('WORKER_HEARTBEAT_FILE', str(tmp_path / 'heartbeat'))
    monkeypatch.setattr(main, 'AsyncIOScheduler', lambda **kwargs: Scheduler())
    monkeypatch.setattr(main, 'load_interval_hours', AsyncMock(return_value=2))
    monkeypatch.setattr(main, 'next_azure_cost_run', AsyncMock(return_value=NOW))
    runner = asyncio.create_task(main.main())
    try:
        async with asyncio.timeout(5):
            while 'azure-cost' not in seen:
                await asyncio.sleep(0)
        func, trigger, kwargs = seen['azure-cost']
        assert func is main.scheduled_azure_cost
        assert trigger.interval == timedelta(days=1)
        assert kwargs['next_run_time'] == NOW
        assert kwargs['max_instances'] == 1
        assert seen['ingest'][1].interval == timedelta(hours=2)
    finally:
        runner.cancel()
        await runner
