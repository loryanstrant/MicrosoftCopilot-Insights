"""Worker entrypoint.

Runs the incremental Copilot collection on a fixed interval read from
``app_config.schedule_interval_hours`` (1..24; 24 = daily). A lightweight
supervisor re-reads the config every few minutes so a schedule change made in
the admin UI takes effect without restarting the container. If Graph is not
configured yet, scheduled runs log and skip until the admin saves credentials.

That same supervisor tick writes the heartbeat the container's health check
reads (``worker.heartbeat``), which is how a worker that has stopped scheduling
anything stops reporting itself healthy.

Azure cost has its own daily job, independent of collection and analysis. Its
next run resumes from the last Azure cost attempt, or runs now when overdue.

**Analysis is its own queue.** Collection and its audit enrichment are one
scheduled job; everything that costs model calls — analysis, the catalogue,
opportunities — is a separate consumer that the collection hands work to and
never waits for (``docs/scale-test.md``). That matters because analysis is the
slow, rate-limited half: a tenant whose Azure OpenAI quota is exhausted would
otherwise hold the scheduler slot long enough for the next collection to be
skipped, and a collection missed is history nobody can get back — Graph's
interaction history is not re-servable from before the product first ran. When
analysis ends with a backlog it asks the queue to come round again rather than
waiting for the next collection, so the backlog drains on its own.
"""
from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timedelta, timezone

from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.interval import IntervalTrigger
from sqlalchemy import func, select

from shared.config import settings
from shared.db import SessionLocal
from shared.diagnostics import safe_error
from shared.models import AppConfig, JobRun
from shared.refresh_schedule import DEFAULT_INTERVAL_HOURS, clamp_interval_hours, publish_schedule
from worker import heartbeat
from worker.insights import refresh_insights
from worker.audit import run_audit
from worker.ingest import IngestError, run_ingest
from worker.costs import costs_quietly

logging.basicConfig(level=settings.log_level)
logger = logging.getLogger("worker")

_SUPERVISOR_MINUTES = 5
#: How long the insights queue waits before trying a backlog again. Azure's own
#: ``Retry-After`` is used when it gave one, clamped into this range: sooner
#: than the floor is retrying at a service that asked us to stop, and later than
#: the ceiling means a quota that came back at lunchtime is not noticed until
#: tomorrow.
_BACKLOG_RETRY_MIN_SECONDS = 300
_BACKLOG_RETRY_MAX_SECONDS = 3600


async def next_azure_cost_run(*, now: datetime | None = None) -> datetime:
    """Resume the daily cost clock after a restart; catch up overdue reads now."""
    now = now or datetime.now(timezone.utc)
    try:
        async with SessionLocal() as session:
            last = await session.scalar(select(func.max(JobRun.started_at)).where(
                JobRun.job_name.endswith("azure-cost")
            ))
        if last is not None:
            last = last if last.tzinfo else last.replace(tzinfo=timezone.utc)
            return max(now, last + timedelta(days=1))
    except Exception as exc:
        logger.warning("Could not read the Azure cost clock; trying a read now: %s", safe_error(exc))
    return now


async def scheduled_azure_cost() -> None:
    """Azure spend must not wait for usage collection, Purview or model quota."""
    stats = await costs_quietly(SessionLocal, job_name="scheduled-azure-cost")
    logger.info("Scheduled Azure cost read complete: %s", stats)


async def load_interval_hours() -> int:
    """Read the configured interval, tolerating a not-yet-migrated database.

    The API container owns schema migrations; on a cold start the worker can boot
    first, before ``app_config`` exists. Any DB error here just yields the default
    interval and the supervisor retries on its next tick.
    """
    try:
        async with SessionLocal() as session:
            cfg = await session.scalar(select(AppConfig).limit(1))
            return clamp_interval_hours(cfg.schedule_interval_hours if cfg else None)
    except Exception as exc:  # noqa: BLE001 - startup race with migrations
        logger.info("Config not readable yet (%s); using default interval.", safe_error(exc))
        return DEFAULT_INTERVAL_HOURS


#: Set when there is insight work to do. One flag rather than a queue of items
#: because the work is always "bring everything up to date": two collections
#: arriving while analysis is busy is one pass to make, not two.
_insights_wanted = asyncio.Event()


def request_insights() -> None:
    """Hand the insight work over. Never waits for it."""
    _insights_wanted.set()


def backlog_retry_seconds(stats: dict | None) -> float | None:
    """How long to wait before going round again, or ``None`` if there is no need.

    Reads the analysis stats a run returned: a backlog is work still owed, and
    ``retry_after_seconds`` is what Azure asked for when it rate limited us.
    """
    stages = [(stats or {}).get(key) or {} for key in ("analysis", "frustration")]
    pending = [stage for stage in stages if stage.get("backlog")]
    if not pending:
        return None
    # Honour the longest wait requested by either analysis stage.
    waits = [stage.get("retry_after_seconds") for stage in pending]
    wait = max((float(value) for value in waits if isinstance(value, (int, float))),
               default=_BACKLOG_RETRY_MIN_SECONDS)
    return min(max(wait, _BACKLOG_RETRY_MIN_SECONDS), _BACKLOG_RETRY_MAX_SECONDS)


async def scheduled_ingest() -> None:
    """Collect, then enrich from the audit log. Analysis is somebody else's job."""
    try:
        stats = await run_ingest(SessionLocal, job_name="scheduled")
        logger.info("Scheduled ingest complete: %s", stats)
    except IngestError as exc:
        logger.info("Skipping scheduled ingest: %s", exc)
    except Exception as exc:  # pragma: no cover - defensive
        logger.error("Scheduled ingest failed: %s", safe_error(exc))
    # Enrich from the audit log. A failure here (Purview throttling, a missing
    # permission) is logged and recorded in Run history but never undoes the
    # collection that has already succeeded.
    try:
        astats = await run_audit(SessionLocal, job_name="scheduled-audit")
        logger.info("Scheduled audit enrichment complete: %s", astats)
    except Exception as exc:  # pragma: no cover - defensive
        logger.error("Scheduled audit enrichment failed: %s", safe_error(exc))
    # Analysis runs after the audit enrichment, so the model sees the audit
    # details, but on its own queue — this collection is finished either way.
    request_insights()


async def insights_queue() -> None:
    """The analysis side, draining on its own.

    Waits to be handed work, brings analysis, the catalogue and opportunities up
    to date, and — if analysis ended owing a backlog — asks itself to come round
    again after a wait rather than leaving the backlog until the next
    collection. Runs forever; every error is logged and the loop survives it,
    because a worker that stopped analysing silently is the failure that takes
    weeks to notice.
    """
    while True:
        await _insights_wanted.wait()
        _insights_wanted.clear()
        try:
            stats = await refresh_insights(SessionLocal, prefix="scheduled", include_azure_cost=False)
            logger.info("Insights refresh complete: %s", stats)
        except Exception as exc:  # pragma: no cover - defensive
            logger.error("Insights refresh failed: %s", safe_error(exc))
            continue
        wait = backlog_retry_seconds(stats)
        if wait is None:
            continue
        logger.info("Analysis left a backlog; trying again in %.0f seconds.", wait)
        await asyncio.sleep(wait)
        request_insights()


async def main() -> None:
    scheduler = AsyncIOScheduler(timezone="UTC")
    scheduler.start()
    current: dict[str, int | None] = {"hours": None}

    async def apply_schedule() -> None:
        # The container's health check reads this. It is written on every tick,
        # before anything that can fail, so a worker that is up but no longer
        # scheduling anything stops looking healthy within a quarter of an hour.
        heartbeat.touch()
        hours = await load_interval_hours()
        if hours != current["hours"]:
            current["hours"] = hours
            scheduler.add_job(
                scheduled_ingest,
                IntervalTrigger(hours=hours),
                id="ingest",
                replace_existing=True,
                max_instances=1,
                coalesce=True,
            )
            logger.info("Ingest scheduled every %s hour(s).", hours)

        # Publish the scheduler's actual time, independently of collection results.
        job = scheduler.get_job("ingest")
        if job and job.next_run_time:
            try:
                async with SessionLocal() as session:
                    await publish_schedule(session, job.next_run_time, hours)
            except Exception as exc:
                logger.warning("Could not report the next scheduled refresh: %s", safe_error(exc))

    await apply_schedule()
    scheduler.add_job(
        scheduled_azure_cost,
        IntervalTrigger(hours=24),
        next_run_time=await next_azure_cost_run(),
        id="azure-cost",
        max_instances=1,
        coalesce=True,
    )
    # Supervisor: re-check the configured interval periodically so UI changes
    # are picked up without a container restart.
    scheduler.add_job(
        apply_schedule,
        IntervalTrigger(minutes=_SUPERVISOR_MINUTES),
        id="schedule-supervisor",
        max_instances=1,
        coalesce=True,
    )

    # The analysis queue: its own task, so a slow or rate-limited analysis can
    # never hold the scheduler slot a collection needs.
    consumer = asyncio.create_task(insights_queue())

    logger.info("Worker started (env=%s).", settings.app_env)
    stop = asyncio.Event()
    try:
        await stop.wait()
    except (KeyboardInterrupt, asyncio.CancelledError):  # pragma: no cover
        logger.info("Worker shutting down")
        consumer.cancel()
        scheduler.shutdown(wait=False)


if __name__ == "__main__":
    asyncio.run(main())
