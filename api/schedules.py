"""The Schedules page's dated selection, using the shared filter bar.

Other pages compare Conversation.conversation_date, the UTC date of started_at.
This page holds a schedule's first/last run instants instead, so the same chosen
inclusive days become UTC midnights with an exclusive next-day upper boundary.
The window selects schedules, not individual runs: totals and detail keep the
whole history of each selected schedule. Other callers of metrics.schedules_list
(Cost and the personal view) keep their existing behaviour.
"""
from __future__ import annotations

from datetime import date, datetime, time, timedelta, timezone
from typing import Any

from sqlalchemy import false, select
from sqlalchemy.ext.asyncio import AsyncSession

from api import metrics
from api.metrics import TaskFilter
from shared.models import EntraUser, Schedule


def schedules_query(f: TaskFilter, *, include_repeated: bool = False) -> Any:
    """Schedules whose observed run span overlaps the selected UTC days.

    A dated window excludes schedules with either run timestamp missing; without
    dates those schedules remain visible. This is an overlap of the observed
    first/last span, not proof of a run on each intervening day.
    """
    q = (
        select(Schedule, EntraUser.display_name, EntraUser.department)
        .outerjoin(EntraUser, EntraUser.user_id == Schedule.user_id)
        .order_by(Schedule.runs.desc())
    )
    conds = metrics._owner_conditions(f)
    if f.date_from is not None and f.date_to is not None and f.date_from > f.date_to:
        # Inclusive calendar-day filters on the other pages match nothing for
        # a reversed range; a long schedule span must not bridge that mistake.
        conds.append(false())
    if not f.include_excluded:
        conds.append(Schedule.excluded.is_(False))
    if not include_repeated:
        conds.append(Schedule.kind == "scheduled")
    if f.date_from is not None or f.date_to is not None:
        conds += [Schedule.first_run.is_not(None), Schedule.last_run.is_not(None)]
    if f.date_from is not None:
        conds.append(Schedule.last_run >= datetime.combine(f.date_from, time.min, timezone.utc))
    if f.date_to is not None and f.date_to < date.max:
        end = datetime.combine(f.date_to + timedelta(days=1), time.min, timezone.utc)
        conds.append(Schedule.first_run < end)
    return q.where(*conds)


async def schedules_list(
    session: AsyncSession, *, f: TaskFilter, include_repeated: bool = False
) -> list[dict[str, Any]]:
    """The dated page, with the existing row, credits and wording-count helpers."""
    selected = await session.execute(schedules_query(f, include_repeated=include_repeated))
    rows = [metrics._schedule_row(s, n, d) for s, n, d in selected.all()]
    ids = [r["schedule_id"] for r in rows]
    spent = await metrics._schedule_credits(session, ids)
    written = await metrics._schedule_written(session, ids)
    for r in rows:
        # ``off_hours_credits`` where this used to default ``empty_credits``:
        # what a run came back with was read from Copilot's reply, so there is
        # no credits-spent-on-nothing split left to default
        # (``docs/specs/prompts-only-retention.md``).
        r.update(spent.get(r["schedule_id"], {"credits": None, "off_hours_credits": None}))
        r.update(written.get(r["schedule_id"], {}))
    return rows
