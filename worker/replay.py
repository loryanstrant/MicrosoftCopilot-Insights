"""Durable, independent catch-up plans; successful reads are not publication proof."""
from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from math import ceil
from datetime import datetime, timedelta, timezone

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from shared.chunks import in_chunks
from shared.models import IngestState
from shared.upsert import bulk_upsert
from shared.usage_facts import identity_key, utc_time

DAILY_WINDOW = timedelta(days=7)
WEEKLY_WINDOW = timedelta(days=30)
DAILY_INTERVAL = timedelta(days=1)
WEEKLY_INTERVAL = timedelta(days=7)
POLICY_VERSION = 1


def state_key(source: str, tenant_id: str, account_id: str = "") -> str:
    return "source-replay:" + source + ":" + identity_key(tenant_id, account_id)


def aware(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


@dataclass(frozen=True)
class ReplayPlan:
    key: str
    since: datetime
    cadence: str | None


def plan_read(key: str, since: datetime, now: datetime, *,
              last_daily: datetime | None = None, last_weekly: datetime | None = None) -> ReplayPlan:
    day = now.astimezone(timezone.utc).date()
    if last_weekly is None or (day - last_weekly.astimezone(timezone.utc).date()).days >= WEEKLY_INTERVAL.days:
        return ReplayPlan(key, min(since, now - WEEKLY_WINDOW - timedelta(seconds=1)), "weekly")
    if last_daily is None or (day - last_daily.astimezone(timezone.utc).date()).days >= DAILY_INTERVAL.days:
        return ReplayPlan(key, min(since, now - DAILY_WINDOW - timedelta(seconds=1)), "daily")
    return ReplayPlan(key, since, None)


def fetch_batches(plans: dict[str, ReplayPlan], now: datetime, *, user_day_budget: int) -> Iterator[list[str]]:
    """Keep extended rereads from multiplying the in-flight History footprint."""
    if user_day_budget < 1:
        raise ValueError("user_day_budget must be positive")
    batch, weight = [], 0
    for account, plan in plans.items():
        days = max(1, ceil((now - plan.since).total_seconds() / 86400))
        if batch and weight + days > user_day_budget:
            yield batch
            batch, weight = [], 0
        batch.append(account)
        weight += days
    if batch:
        yield batch


async def load_plans(session: AsyncSession, source: str, tenant_id: str,
                     starts: dict[str, datetime], now: datetime) -> dict[str, ReplayPlan]:
    keys = {account: state_key(source, tenant_id, account) for account in starts}
    stored = {}
    for chunk in in_chunks(keys.values()):
        for key, watermark, detail in (await session.execute(select(
            IngestState.key, IngestState.watermark, IngestState.detail).where(IngestState.key.in_(chunk)))).all():
            detail = detail if isinstance(detail, dict) else {}
            if detail.get("policy_version") == POLICY_VERSION:
                stored[key] = (aware(watermark), utc_time(detail.get("weekly_at")))
    return {account: plan_read(key, starts[account], now,
        last_daily=stored.get(key, (None, None))[0], last_weekly=stored.get(key, (None, None))[1])
        for account, key in keys.items()}


async def remember_success(session: AsyncSession, plan: ReplayPlan, now: datetime) -> None:
    """Called in the source publication transaction, never after a failed read."""
    if plan.cadence is None:
        return
    from worker.usage_reconcile import lock_usage
    await lock_usage(session)
    previous = await session.get(IngestState, plan.key, populate_existing=True)
    detail = previous.detail if previous and isinstance(previous.detail, dict) else {}
    daily = aware(previous.watermark) if previous and detail.get("policy_version") == POLICY_VERSION else None
    weekly = utc_time(detail.get("weekly_at")) if detail.get("policy_version") == POLICY_VERSION else None
    if plan.cadence == "weekly":
        weekly = max(now, weekly) if weekly else now
    await bulk_upsert(session, IngestState, [{"key": plan.key,
        "watermark": max(now, daily) if daily else now, "last_status": "ok", "last_run_at": now,
        "detail": {"policy_version": POLICY_VERSION, "weekly_at": weekly.isoformat() if weekly else None}}],
        index_elements=["key"], update_keys=["watermark", "last_status", "last_run_at", "detail"])
