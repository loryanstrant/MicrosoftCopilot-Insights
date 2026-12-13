"""Executive adoption: four consecutive seven-day blocks, not calendar weeks."""
from dataclasses import replace
from datetime import date, datetime, time, timedelta, timezone

from sqlalchemy import Text, case, cast, distinct, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from api import metrics, observed_usage, usage
from scripts._demo_tenant import DOMAIN as DEMO_TENANT
from shared.models import (
    COWORK_ONLY, AppConfig, CollectionCoverage, Conversation, EntraUser,
    LicenseAssignment, LicensedUser, LicenseSnapshot,
)


def _activity(f: metrics.TaskFilter, observed: bool):
    if observed:
        p = observed_usage.prompt_population(f, anonymous=True)
        return select(p.c.user_id, p.c.day).subquery()
    filters = usage.AppFilter(date_from=f.date_from, date_to=f.date_to, kinds=f.kinds,
                              include_excluded=f.include_excluded)
    query = usage._app_query(
        filters, Conversation.user_id, cast(Conversation.conversation_date, Text).label("day")
    )
    return (query.where(COWORK_ONLY) if f.cowork_only else query).subquery()


def _roster(tenant, day, demo):
    if tenant:
        return select(LicenseAssignment.user_id, LicenseAssignment.department).where(
            LicenseAssignment.tenant_id == tenant, LicenseAssignment.recorded_date == day
        ).subquery()
    query = select(LicensedUser.user_id, EntraUser.department).outerjoin(
        EntraUser, EntraUser.user_id == LicensedUser.user_id
    )
    if demo:
        query = query.where(LicensedUser.user_id.like("user-%"))
    return query.subquery()


def _weeks(day, start):
    return func.count(distinct(case(*[
        (day.between((start + timedelta(days=i)).isoformat(),
                     (start + timedelta(days=i+6)).isoformat()), i)
        for i in range(0, 28, 7)
    ])))


async def _transitions(session, f, observed, tenant, roster, minimum):
    """Organisation only. Require both assignments and gap-free History reads."""
    start, end = f.date_from, f.date_to
    if not tenant or start.toordinal() <= 28 or end == date.max:
        return None, "no_history"
    previous = start - timedelta(days=1)
    if not await session.get(LicenseSnapshot, (previous, tenant)):
        return None, "no_previous_snapshot"
    prior = _roster(tenant, previous, False)
    since = start - timedelta(days=28)
    covered = select(roster.c.user_id).join(
        prior, prior.c.user_id == roster.c.user_id
    ).join(CollectionCoverage, CollectionCoverage.user_id == roster.c.user_id).where(
        CollectionCoverage.started_at < datetime.combine(since, time.min, timezone.utc),
        CollectionCoverage.ended_at >= datetime.combine(end + timedelta(days=1), time.min, timezone.utc),
    ).distinct().subquery()
    # Look beyond the two windows: returning after a quiet month isn't activation.
    events = _activity(replace(f, date_from=None), observed)
    people = select(
        covered.c.user_id, func.min(events.c.day).label("first_day"),
        _weeks(events.c.day, since).label("before"),
        _weeks(events.c.day, start).label("after"),
    ).outerjoin(events, covered.c.user_id == events.c.user_id).group_by(covered.c.user_id).subquery()
    row = (await session.execute(select(
        func.count().label("comparable"),
        func.count(case((people.c.first_day >= start.isoformat(), 1))).label("newly_activated"),
        func.count(case(((people.c.before >= 3) & (people.c.after < 3), 1))).label("lapsing"),
    ).select_from(people))).mappings().one()
    if row["comparable"] < minimum:
        return None, "insufficient_coverage"
    return {**row, "date_from": since, "date_to": previous}, None


async def cohorts(session: AsyncSession, *, f: metrics.TaskFilter, scope: str) -> dict:
    minimum = await metrics.min_group_size(session)
    f = metrics.exec_filter(f)
    f.cowork_only = scope == "cowork"
    config = await session.get(AppConfig, 1)
    demo = bool(config and config.demo_persona_user_id)
    observed = not demo and await observed_usage.active(session)
    tenant = DEMO_TENANT if demo else (config.tenant_id if config else None)
    if not demo and tenant == DEMO_TENANT:
        tenant = None
    result = {
        "scope": scope, "min_group": minimum, "date_from": None, "date_to": f.date_to,
        "basis": "prompts" if observed else "conversations",
        "total": None, "departments": [], "transitions": None, "snapshot_date": None,
    }
    end = f.date_to
    if tenant:
        if not end:
            today = datetime.now(timezone.utc).date()
            end = await session.scalar(select(func.max(LicenseSnapshot.recorded_date)).where(
                LicenseSnapshot.tenant_id == tenant, LicenseSnapshot.recorded_date < today
            )) or today
            if demo:
                result["date_to"] = end
        if not await session.get(LicenseSnapshot, (end, tenant)):
            return {**result, "reason": "missing_history"}
    roster = _roster(tenant, end, demo)
    if not end:
        # Even the inferred last activity date must not identify a tiny group.
        assigned = await session.scalar(select(func.count()).select_from(roster))
        if not assigned or assigned < minimum:
            return {**result, "reason": "withheld" if assigned else "no_snapshot"}
        events = _activity(f, observed)
        latest = await session.scalar(
            select(func.max(events.c.day)).join_from(
                events, roster, roster.c.user_id == events.c.user_id
            )
        )
        if not latest:
            return {**result, "reason": "no_activity"}
        end = date.fromisoformat(latest)
        result["date_to"] = end
    if (end - (f.date_from or date.min)).days < 27:
        return {**result, "reason": "short_range"}

    start = end - timedelta(days=27)
    f.date_from, f.date_to = start, end
    events = _activity(f, observed)
    use = select(
        events.c.user_id, _weeks(events.c.day, start).label("weeks")
    ).group_by(events.c.user_id).subquery()

    # Start from assignments, including those with no usage or directory entry.
    department = func.coalesce(func.nullif(func.trim(roster.c.department), ""), "Unknown")
    query = (
        select(
            department.label("department"), func.count().label("assigned"),
            func.count(use.c.user_id).label("active"),
            func.count(case((use.c.weeks >= 3, 1))).label("regular"),
        )
        .select_from(roster)
        .outerjoin(use, use.c.user_id == roster.c.user_id)
        .group_by(department)
    )
    rows = [dict(row) for row in (await session.execute(query)).mappings()]
    keys = ("assigned", "active", "regular")
    total = {k: sum(r[k] for r in rows) for k in keys}
    if total["assigned"] < minimum:
        return {**result, "reason": "withheld" if rows else "empty_snapshot" if tenant else "no_snapshot"}
    kept, folded = metrics._fold_small(rows, size_key="assigned", sum_keys=keys, min_group=minimum)
    if folded:
        # Do not leave a sub-threshold remainder recoverable by subtraction.
        if folded["assigned"] < minimum:
            extra = min(kept, key=lambda r: (r["assigned"], r["department"]))
            kept.remove(extra)
            for key in keys:
                folded[key] += extra[key]
            folded["departments"] += 1
        kept.append(folded)
    transitions, reason = await _transitions(session, f, observed, tenant, roster, minimum)
    return {**result, "total": total, "departments": kept, "date_from": start, "date_to": end,
            "snapshot_date": end if tenant else None, "transitions": transitions,
            "transition_reason": reason}
