"""The worker's last published schedule, separate from collection watermarks."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

from sqlalchemy.ext.asyncio import AsyncSession

from shared.models import IngestState

SCHEDULE_KEY = "worker:refresh-schedule"
MAX_SCHEDULE_AGE = timedelta(minutes=15)
DEFAULT_INTERVAL_HOURS = 24


def clamp_interval_hours(hours: int | None) -> int:
    """Use the daily default for missing or invalid settings; cap at 24 hours."""
    if not hours or hours < 1:
        return DEFAULT_INTERVAL_HOURS
    return min(hours, 24)


async def publish_schedule(session: AsyncSession, next_run: datetime, hours: int) -> None:
    await session.merge(IngestState(
        key=SCHEDULE_KEY,
        last_run_at=datetime.now(timezone.utc),
        detail={"next_run": next_run.astimezone(timezone.utc).isoformat(), "hours": hours},
    ))
    await session.commit()


async def read_schedule(session: AsyncSession, hours: int) -> datetime | None:
    state = await session.get(IngestState, SCHEDULE_KEY)
    if state is None or state.last_run_at is None:
        return None
    now = datetime.now(timezone.utc)
    observed = state.last_run_at
    # SQLite drops the timezone from timestamp columns; the worker writes UTC.
    if observed.tzinfo is None:
        observed = observed.replace(tzinfo=timezone.utc)
    detail = state.detail or {}
    if now - observed > MAX_SCHEDULE_AGE or detail.get("hours") != hours:
        return None
    try:
        next_run = datetime.fromisoformat(detail["next_run"])
    except (KeyError, TypeError, ValueError):
        return None
    return next_run if next_run.tzinfo is not None and next_run > now else None
