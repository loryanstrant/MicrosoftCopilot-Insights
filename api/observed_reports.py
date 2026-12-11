"""Broad usage aggregates over the active canonical prompt population."""
from __future__ import annotations

from datetime import date

from sqlalchemy import case, distinct, func, select
from sqlalchemy.orm import aliased

from api.observed_usage import event_activity_users, prompt_population
from shared.models import EntraUser, LicensedUser


def _p(f):
    return prompt_population(f, usage_rules=False)


async def summary(session, f):
    from api.metrics import _pct, _round, licensed_count
    p = _p(f)
    r = (await session.execute(select(
        func.count().label("prompts"), func.count(distinct(p.c.conversation_id)).label("conversations"),
        func.count(distinct(p.c.user_id)).label("people"), func.count(distinct(p.c.app)).label("apps_used"),
        func.count(distinct(p.c.day)).label("active_days"),
        func.count(distinct(case((p.c.is_cowork, p.c.conversation_id)))).label("cowork"),
        func.count(distinct(case((p.c.user_id.in_(select(LicensedUser.user_id)), p.c.user_id)))).label("licensed_active"),
        func.coalesce(func.sum(case((p.c.prompt_origin == "typed", 1), else_=0)), 0).label("typed"),
        func.coalesce(func.sum(case((p.c.prompt_origin == "system", 1), else_=0)), 0).label("system"),
        func.coalesce(func.sum(case((p.c.content_available, 1), else_=0)), 0).label("content"),
    ))).one()
    licensed = await licensed_count(session, f)
    return {"conversations": r.conversations, "prompts": r.prompts, "people": r.people,
        "apps_used": r.apps_used, "active_days": r.active_days, "licensed_users": licensed,
        "licensed_active": r.licensed_active, "adoption_pct": _pct(r.licensed_active, licensed),
        "conversations_per_person": _round(r.conversations / r.people) if r.people else None,
        "prompts_per_conversation": _round(r.prompts / r.conversations) if r.conversations else None,
        "cowork_conversations": r.cowork, "cowork_pct": _pct(r.cowork, r.conversations),
        "typed_prompts": r.typed, "system_prompts": r.system, "content_available": r.content}


async def apps(session, f, total):
    from api.metrics import _pct
    p = _p(f)
    rows = [dict(r) for r in (await session.execute(select(p.c.app.label("app_name"),
        func.count().label("prompts"), func.count(distinct(p.c.conversation_id)).label("conversations"),
        func.count(distinct(p.c.user_id)).label("people"), func.min(p.c.day).label("first_date"),
        func.max(p.c.day).label("last_date")).group_by(p.c.app))).mappings()]
    for r in rows:
        r["share_pct"] = _pct(r["conversations"], total)
    return sorted(rows, key=lambda r: (-r["conversations"], r["app_name"]))


async def selected_months(session, f, *, today=None):
    from api.usage import _month_keys
    if f.date_from:
        return _month_keys(f, [], today=today)
    p = _p(f)
    earliest = await session.scalar(select(func.min(p.c.day)))
    return _month_keys(f, [earliest[:7]] if earliest else [], today=today)


async def month_counts(session, f):
    p = _p(f)
    month = func.substr(p.c.day, 1, 7)
    return [dict(r) for r in (await session.execute(select(month.label("month"), p.c.app.label("app_name"),
        func.count().label("prompts"), func.count(distinct(p.c.conversation_id)).label("conversations"))
        .where(p.c.day.is_not(None)).group_by(month, p.c.app).order_by(month, p.c.app))).mappings()]


async def monthly(session, f, apps, *, today=None):
    p = _p(f)
    month = func.substr(p.c.day, 1, 7)
    totals = [dict(r) for r in (await session.execute(select(month.label("month"),
        func.count(distinct(p.c.conversation_id)).label("conversations"), func.count(distinct(p.c.user_id)).label("people"))
        .where(p.c.day.is_not(None)).group_by(month))).mappings()]
    out = {r["month"]: {**r, **{a: 0 for a in apps}} for r in totals}
    for r in await month_counts(session, f):
        out[r["month"]][r["app_name"]] = r["conversations"]
    return [out.get(m, {"month": m, "conversations": 0, "people": 0, **{a: 0 for a in apps}})
            for m in await selected_months(session, f, today=today)]


async def engagement(session, f, *, licensed, licensed_active):
    from api.usage import BUCKETS, NONE_BUCKET, _band
    p = _p(f)
    counts = select(p.c.user_id, func.count(distinct(p.c.conversation_id)).label("n")).group_by(p.c.user_id).subquery()
    band = _band(counts.c.n)
    rows = {r.bucket: {"people": r.people, "conversations": r.conversations} for r in
        (await session.execute(select(band.label("bucket"), func.count().label("people"),
            func.sum(counts.c.n).label("conversations")).select_from(counts).group_by(band))).all()}
    out = [{"bucket": label, **rows.get(label, {"people": 0, "conversations": 0})} for *_, label in BUCKETS]
    if licensed:
        known = select(p.c.user_id).distinct()
        events = int(await session.scalar(select(func.count()).select_from(LicensedUser).where(
            LicensedUser.user_id.in_(event_activity_users(f)), LicensedUser.user_id.not_in(known))) or 0)
        out.insert(0, {"bucket": NONE_BUCKET, "people": max(licensed - licensed_active - events, 0), "conversations": 0})
        if events:
            out.append({"bucket": "Activity recorded; prompt count unavailable", "people": events, "conversations": None})
    return out


async def departments(session, f, *, min_group, anonymous):
    from api.metrics import _fold_small
    p = _p(f)
    label = func.coalesce(p.c.department, "Unknown")
    rows = [dict(r) for r in (await session.execute(select(label.label("department"),
        func.count(distinct(p.c.conversation_id)).label("conversations"), func.count().label("prompts"),
        func.count(distinct(p.c.user_id)).label("people"), func.count(distinct(p.c.app)).label("apps_used"))
        .group_by(label))).mappings()]
    if anonymous:
        rows, folded = _fold_small(rows, size_key="people", sum_keys=("conversations", "prompts", "people"), min_group=min_group)
        if folded:
            rows.append(folded)
    return sorted(rows, key=lambda r: -r["conversations"])


async def people(session, f, *, limit=1000, offset=0, rank_by="conversations"):
    from api.metrics import _iso
    p = _p(f)
    activity = select(p.c.user_id, func.count(distinct(p.c.conversation_id)).label("conversations"),
        func.count().label("prompts"), func.count(distinct(p.c.app)).label("apps_used"),
        func.count(distinct(p.c.day)).label("active_days"), func.max(p.c.report_at).label("last_used_at"),
        func.count(distinct(case((p.c.is_cowork, p.c.conversation_id)))).label("cowork_conversations")) \
        .group_by(p.c.user_id).subquery()
    q = select(activity, EntraUser.display_name.label("name"), EntraUser.department, EntraUser.job_title,
        EntraUser.country).outerjoin(EntraUser, EntraUser.user_id == activity.c.user_id)
    q = q.order_by(activity.c[rank_by].desc(), activity.c.conversations.desc(), activity.c.user_id).offset(offset)
    if limit is not None:
        q = q.limit(limit)
    rows = [dict(r) for r in (await session.execute(q)).mappings()]
    for row in rows:
        row["name"] = row["name"] or row["user_id"]
        row["last_used_at"] = _iso(row["last_used_at"])
    total = int(await session.scalar(select(func.count()).select_from(activity)) or 0)
    return {"total": total, "rows": rows}


async def rollup(session, f, label, *, display=None, join=None, key="label", id_key=None):
    from api.metrics import _iso, _pct, _round
    from api.usage import _licensed_by
    p = _p(f)
    columns = [label.label("label"), func.count(distinct(p.c.conversation_id)).label("conversations"),
        func.count().label("prompts"), func.count(distinct(p.c.user_id)).label("people"),
        func.count(distinct(case((p.c.user_id.in_(select(LicensedUser.user_id)), p.c.user_id)))).label("licensed_active"),
        func.count(distinct(p.c.app)).label("apps_used"), func.max(p.c.report_at).label("last_used_at")]
    if display is not None:
        columns.append(func.max(display).label("display"))
    q = select(*columns).select_from(p).outerjoin(EntraUser, EntraUser.user_id == p.c.user_id)
    if join is not None:
        q = q.outerjoin(*join)
    rows = [dict(r) for r in (await session.execute(q.group_by(label))).mappings()]
    licensed = await _licensed_by(session, f, label, display=display, join=join)
    # Events establish activity but not a prompt count. Count only licence
    # holders without a validated prompt in this selection, within each group.
    eq = select(label.label("label"), func.count().label("n")).select_from(LicensedUser) \
        .outerjoin(EntraUser, EntraUser.user_id == LicensedUser.user_id)
    if join is not None:
        eq = eq.outerjoin(*join)
    from api.metrics import _people_conditions
    events = dict((await session.execute(eq.where(*_people_conditions(f),
        LicensedUser.user_id.in_(event_activity_users(f)), LicensedUser.user_id.not_in(select(p.c.user_id)))
        .group_by(label))).all())
    existing = {str(r["label"]) for r in rows}
    for name, holder in licensed.items():
        if name not in existing:
            rows.append({"label": name, "display": holder.get("display"), "conversations": 0, "prompts": 0,
                         "people": 0, "licensed_active": 0, "apps_used": 0, "last_used_at": None})
    result = []
    for r in rows:
        name = str(r.pop("label"))
        held = licensed.get(name, {}).get("licensed", 0)
        shown = r.pop("display", None) or name
        r.update({key: shown, "licensed": held, "adoption_pct": _pct(r["licensed_active"], held),
            "conversations_per_person": _round(r["conversations"] / r["people"]) if r["people"] else None,
            "last_used_at": _iso(r["last_used_at"]), "activity_recorded": int(events.get(name, 0))})
        if id_key:
            r[id_key] = name
        result.append(r)
    return sorted(result, key=lambda r: (-r["conversations"], str(r[key])))
