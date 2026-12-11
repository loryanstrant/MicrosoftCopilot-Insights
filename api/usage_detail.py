"""The Usage screen's figures, grouped from stored prompts rather than replies."""
from dataclasses import replace
from datetime import date, datetime, time, timedelta, timezone
from typing import Any

from sqlalchemy import Text, case, cast, distinct, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from api.collection_coverage import monthly_coverage
from api.locations import _APP, _APP_KEY, _CHAT_TYPE
from api.metrics import _clean
from api.usage import AppFilter, _message_query, _month_keys
from shared.copilot_apps import REPORT_EXCLUDED_APP_SUFFIXES
from shared.db import gather_reads
from shared.models import EntraUser, LicensedUser, Message


def _midnight(day: date) -> datetime:
    return datetime.combine(day, time.min, timezone.utc)


def _prompt_rows(session: AsyncSession, f: AppFilter):
    from api.observed_usage import prompt_population
    p = prompt_population(f)
    return select(p.c.user_id, p.c.conversation_id, p.c.day, p.c.app, p.c.name, p.c.department).where(
        p.c.report_at.is_not(None)).cte("usage_prompt_selection")


async def _detail(session: AsyncSession, f: AppFilter, today: date) -> dict[str, Any]:
    p = _prompt_rows(session, f).c
    prompts = func.count().label("prompts")
    conversations = func.count(distinct(p.conversation_id)).label("conversations")
    last_day = func.max(p.day).label("last_use")
    month = func.substr(p.day, 1, 7).label("month")

    async def rows(q):
        return [dict(r) for r in (await session.execute(q)).mappings()]

    trends = await rows(select(month, p.app.label("app_name"), prompts, conversations)
                        .group_by(month, p.app).order_by(month, p.app))
    apps = await rows(select(p.app.label("app_name"), prompts, conversations,
                             func.count(distinct(p.user_id)).label("users"), last_day)
                      .group_by(p.app).order_by(prompts.desc(), p.app))
    users = await rows(select(p.user_id, p.name, p.department, prompts, conversations, last_day)
                       .group_by(p.user_id, p.name, p.department)
                       .order_by(prompts.desc(), p.user_id).limit(200))
    for row in apps + users:
        row["avg"] = round(row["prompts"] / row["conversations"], 1)
    for row in users:
        row["name"] = row["name"] or row["user_id"]
        row["days_since_last"] = (today - date.fromisoformat(row["last_use"])).days
    profile = await rows(select(p.department, p.app, prompts, conversations)
                         .where(p.department.is_not(None)).group_by(p.department, p.app)
                         .order_by(prompts.desc(), p.department, p.app))
    months = _month_keys(f, [r["month"] for r in trends], today=today)
    coverage = await monthly_coverage(session, f, months, select(p.user_id).distinct())
    return {"rows": trends, "monthly_coverage": coverage, "apps": apps, "users": users, "profile": profile}


async def _engagement(session: AsyncSession, today: date) -> list[dict[str, Any]]:
    # Like the reference, this tenant-wide chart is always trailing 30 days.
    p = _prompt_rows(session, AppFilter(date_from=today - timedelta(days=29), date_to=today)).c
    counts = select(p.user_id, func.count().label("n")).group_by(p.user_id).subquery()
    n = func.coalesce(counts.c.n, 0)
    from api.observed_usage import event_activity_users
    recorded = LicensedUser.user_id.in_(event_activity_users(AppFilter(date_from=today - timedelta(days=29), date_to=today)))
    activity_label = "Activity recorded; prompt count unavailable"
    band = case(((n == 0) & recorded, activity_label), (n == 0, "0"), (n < 10, "1-9"), (n <= 50, "10-50"),
                (n <= 100, "51-100"), else_=">100")
    rows = dict((await session.execute(select(band, func.count()).select_from(LicensedUser)
                .outerjoin(counts, counts.c.user_id == LicensedUser.user_id).group_by(band))).all())
    labels = ["0", "1-9", "10-50", "51-100", ">100"]
    if rows.get(activity_label):
        labels.append(activity_label)
    return [{"category": label, "users": rows.get(label, 0)} for label in labels]


async def usage_detail(session: AsyncSession, f: AppFilter, *, today: date | None = None) -> dict[str, Any]:
    today = today or datetime.now(timezone.utc).date()
    detail, engagement = await gather_reads(
        session, lambda s: _detail(s, f, today), lambda s: _engagement(s, today),
    )
    from api.observed_usage import report_metadata
    return {**detail, "engagement": engagement, "source_reporting": await report_metadata(session)}


async def usage_options(session: AsyncSession, *, include_excluded: bool = False) -> dict[str, list[str]]:
    prompts = _prompt_rows(session, AppFilter(include_excluded=include_excluded))
    apps = await session.scalars(select(prompts.c.app).distinct().order_by(prompts.c.app))
    offices = await session.scalars(select(EntraUser.office_location).distinct().order_by(EntraUser.office_location))
    return {"apps": list(apps), "offices": [office for office in offices if office]}
