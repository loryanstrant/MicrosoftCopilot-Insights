"""Monthly collection evidence; all population counts are calculated in SQL."""
from __future__ import annotations

from collections.abc import Sequence
from datetime import date, datetime, time, timedelta, timezone
from typing import Any

from sqlalchemy import and_, case, exists, func, literal, select, union_all
from sqlalchemy.ext.asyncio import AsyncSession

from api.metrics import _people_conditions
from shared.models import CollectionCoverage, EntraUser, LicensedUser


async def monthly_coverage(
    session: AsyncSession, f: Any, months: Sequence[str], activity_owners: Any
) -> list[dict[str, Any]]:
    """Check completed reads, not first/last activity or old outer watermarks.

    Population: current licence holders selected by person slicers, plus the
    owners of selected activity (including owners no longer in the directory).
    This is not historical licence membership, which is not retained. Every
    person's successful span must encompass the UTC selection within a month.
    Unknown history stays unverified. Partial date selections get their own
    field rather than being called collection failures. No extrapolation.
    """
    if not months:
        return []
    licensed = select(LicensedUser.user_id).outerjoin(
        EntraUser, EntraUser.user_id == LicensedUser.user_id
    ).where(*_people_conditions(f))
    population = licensed.union(activity_owners).subquery()
    bounds = []
    for month in months:
        start = date.fromisoformat(month + "-01")
        end = (start.replace(day=28) + timedelta(days=4)).replace(day=1)
        lo = max(start, f.date_from) if f.date_from else start
        hi = min(end, f.date_to + timedelta(days=1)) if f.date_to else end
        bounds.append(select(
            literal(month).label("month"),
            literal(datetime.combine(lo, time(), timezone.utc)).label("lo"),
            literal(datetime.combine(hi, time(), timezone.utc)).label("hi"),
            literal(lo != start or hi != end).label("selection_partial"),
        ))
    windows = union_all(*bounds).subquery()
    full = exists(select(1).where(
        CollectionCoverage.user_id == population.c.user_id,
        # Graph excludes its lower bound: starting at midnight does not read
        # that midnight. An overlapping earlier request is needed.
        CollectionCoverage.started_at < windows.c.lo,
        CollectionCoverage.ended_at >= windows.c.hi,
    )).correlate(population, windows)
    seen = exists(select(1).where(
        CollectionCoverage.user_id == population.c.user_id,
        CollectionCoverage.started_at < windows.c.hi,
        CollectionCoverage.ended_at > windows.c.lo,
    )).correlate(population, windows)
    rows = (await session.execute(select(
        windows.c.month, windows.c.selection_partial,
        func.count(population.c.user_id).label("people"),
        func.sum(case((full, 1), else_=0)).label("covered"),
        func.sum(case((and_(seen, ~full), 1), else_=0)).label("partial"),
        func.sum(case((and_(population.c.user_id.is_not(None), ~seen), 1), else_=0)).label("unverified"),
    ).select_from(windows).outerjoin(population, literal(True))
        .group_by(windows.c.month, windows.c.selection_partial)
        .order_by(windows.c.month))).all()
    return [{
        "month": r.month,
        "state": "partial" if r.partial else (
            "unverified" if r.unverified or not r.people else "complete"
        ),
        "selection_partial": bool(r.selection_partial),
        "people": int(r.people or 0),
        "covered": int(r.covered or 0),
        "partial": int(r.partial or 0),
        "unverified": int(r.unverified or 0),
    } for r in rows]
