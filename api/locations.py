"""Location counts from stored interaction-history prompts; no raw JSON leaves SQL."""
from __future__ import annotations

from dataclasses import replace
from datetime import date, datetime, time, timedelta, timezone
from typing import Literal

from sqlalchemy import String, case, func, literal, or_, select, union_all
from sqlalchemy.ext.asyncio import AsyncSession

from api.metrics import _clean
from api.usage import AppFilter, _message_query
from shared.copilot_apps import APP_NAMES, REPORT_EXCLUDED_APP_SUFFIXES, app_class, report_app_name, report_app_sql
from shared.models import EntraUser, Message
from shared.researcher import message_app_label

ChatType = Literal["Work", "Web", "Temporary"]
_APP_PREFIX = app_class("").lower()
_OFFICE = func.nullif(func.trim(EntraUser.office_location), "")
_RAW_APP = func.trim(func.coalesce(Message.app_class, ""))
_APP_SUFFIX = case(
    (func.substr(func.lower(_RAW_APP), 1, len(_APP_PREFIX)) == _APP_PREFIX,
     func.substr(_RAW_APP, len(_APP_PREFIX) + 1)),
    else_=_RAW_APP,
)
_APP_KEY = func.lower(_APP_SUFFIX)
_TYPE = func.lower(func.coalesce(Message.conversation_type, ""))
_CHAT_TYPE = case(
    (_TYPE.contains("bizchat") | (_APP_KEY == "bizchat"), "Work"),
    (_TYPE.contains("webchat") | (_APP_KEY == "webchat"), "Web"),
    (_APP_KEY == "privatechat", "Temporary"),
)
_APP = report_app_sql(case(
    (_APP_KEY.in_(("bizchat", "webchat", "privatechat")), "Copilot Chat"),
    *[(_APP_KEY == name.lower(), label) for name, label in APP_NAMES.items()
      if name not in {"BizChat", "WebChat"}],
    (_APP_KEY == "vivaengage", "Viva Engage"),
    (_APP_KEY == "officecopilotsearchanswer", "Copilot Search"),
    else_=func.coalesce(func.nullif(_APP_SUFFIX, ""), "Unknown"),
))
# Missing app metadata is not a chart group, but Usage still labels it Unknown.
_REPORT_APP = message_app_label(case((_APP_SUFFIX != "", _APP)))
_CONVERSATION_LOCATION = case((_TYPE.contains("appchat"), "App"), else_="Chat")
_TEAM_CONTEXT = func.lower(func.trim(Message.raw_json["contexts", 0, "contextType"].as_string()))


def _teams_location(dialect: str, raw_json=None):
    context = _TEAM_CONTEXT if raw_json is None else func.lower(func.trim(raw_json["contexts", 0, "contextType"].as_string()))
    # The Reporter accepts other Teams context kinds as well as Chat, Channel,
    # and Meeting. Derive the label from contextType, never contextReference.
    position = (func.instr if dialect == "sqlite" else func.strpos)(context, "teams")
    token = case((position > 0, func.substr(context, position + 5)), else_=context)
    token = (func.trim if dialect == "sqlite" else func.btrim)(token, " /\\:>-\t")
    return case((context.contains("team") & (token != ""),
                 func.upper(func.substr(token, 1, 1), type_=String).concat(func.substr(token, 2))))


_FILE_REFERENCE = func.lower(func.trim(Message.raw_json["contexts", 0, "contextReference"].as_string()))


def _file_location(dialect: str, raw_json=None):
    reference = _FILE_REFERENCE if raw_json is None else func.lower(func.trim(raw_json["contexts", 0, "contextReference"].as_string()))
    # Look at the host, not a SharePoint-looking URL in a path or query.
    authority = case(
        (reference.startswith("https://"), func.substr(reference, 9)),
        (reference.startswith("http://"), func.substr(reference, 8)),
    )
    authority = func.replace(func.replace(authority, "?", "/"), "#", "/")
    host = (
        func.substr(authority, 1, func.instr(authority + "/", "/") - 1)
        if dialect == "sqlite"
        else func.split_part(authority, "/", 1)
    )
    no_userinfo = ~host.contains("@")
    return case(
        (no_userinfo & host.like("%-my.sharepoint.com"), "OneDrive"),
        (no_userinfo & ((host == "sharepoint.com") | host.like("%.sharepoint.com")), "SharePoint"),
    )


def _bucket_counts(group: str, prompts, name, chat_type=None, *, require_label: bool = False):
    # Group by session first to count one conversation per bucket without a
    # COUNT(DISTINCT ...) sort over all the message rows.
    columns = [name.label("name"), func.count().label("prompts")]
    if chat_type is not None:
        columns.append(chat_type.label("chat_type"))
    per_conversation = select(*columns).select_from(prompts).group_by(name, prompts.c.conversation_id)
    if chat_type is not None:
        per_conversation = per_conversation.group_by(chat_type)
    if require_label:
        per_conversation = per_conversation.where(name.is_not(None))
    grain = per_conversation.subquery()
    query = select(
        literal(group).label("bucket"), grain.c.name,
        (grain.c.chat_type if chat_type is not None else literal(None, String)).label("chat_type"),
        func.sum(grain.c.prompts).label("prompts"), func.count().label("conversations"),
    ).group_by(grain.c.name)
    return query.group_by(grain.c.chat_type) if chat_type is not None else query


async def locations(
    session: AsyncSession, *, f: AppFilter, offices: list[str], chat_types: list[ChatType],
    user_search: str | None = None,
) -> dict:
    """Four cuts of the same prompt selection, plus directory office choices."""
    from api.observed_usage import active, report_metadata
    if await active(session):
        result = await _observed_locations(session, f=f, offices=offices, chat_types=chat_types, user_search=user_search)
        result["source_reporting"] = await report_metadata(session)
        return result
    # Legacy dates narrow prompts, not the day their conversation first began.
    dialect = session.get_bind().dialect.name
    q = _message_query(
        replace(f, date_from=None, date_to=None, apps=[]),
        Message.conversation_id,
        _REPORT_APP.label("app"),
        _CHAT_TYPE.label("chat_type"),
        _CONVERSATION_LOCATION.label("conversation_location"),
        _teams_location(dialect).label("teams_location"),
        _file_location(dialect).label("file_location"),
    ).where(Message.kind == "prompt", _APP_KEY.not_in(REPORT_EXCLUDED_APP_SUFFIXES))
    if apps := _clean(f.apps):
        q = q.where(_REPORT_APP.in_([report_app_name(v) for v in apps]))
    if text := (user_search or "").strip():
        q = q.where(or_(*(column.icontains(text, autoescape=True) for column in (
            EntraUser.display_name, EntraUser.upn, EntraUser.email,
        ))))
    if f.date_from:
        q = q.where(Message.created_at >= datetime.combine(f.date_from, time.min, timezone.utc))
    if f.date_to:
        q = q.where(Message.created_at.is_not(None))
        if f.date_to < date.max:
            q = q.where(Message.created_at < datetime.combine(f.date_to + timedelta(days=1), time.min, timezone.utc))
    if office_values := _clean(offices):
        q = q.where(_OFFICE.in_(office_values))
    if chat_types:
        q = q.where(_CHAT_TYPE.in_(chat_types))

    prompts = q.cte("location_prompts")
    breakdown = select(prompts).where(prompts.c.app.is_not(None), prompts.c.chat_type.is_not(None)).subquery()
    query = union_all(
        _bucket_counts("apps", breakdown, breakdown.c.app, breakdown.c.chat_type),
        _bucket_counts("app_totals", prompts, prompts.c.app, require_label=True),
        _bucket_counts("conversation_locations", prompts, prompts.c.conversation_location),
        _bucket_counts("teams_locations", prompts, prompts.c.teams_location, require_label=True),
        _bucket_counts("file_locations", prompts, prompts.c.file_location, require_label=True),
    )
    out: dict[str, list] = {key: [] for key in (
        "apps", "app_totals", "conversation_locations", "teams_locations", "file_locations",
    )}
    for row in (await session.execute(query)).all():
        entry = {"name": row.name, "prompts": row.prompts, "conversations": row.conversations}
        if row.bucket == "apps":
            entry["chat_type"] = row.chat_type
        out[row.bucket].append(entry)
    for rows in out.values():
        rows.sort(key=lambda r: (-r["prompts"], r["name"], r.get("chat_type") or ""))
    # Keep the top eight app groups by prompt volume before plotting either
    # measure, as in the Reporter breakdown. There are only three chat types.
    app_sizes: dict[str, int] = {}
    for row in out["apps"]:
        app_sizes[row["name"]] = app_sizes.get(row["name"], 0) + row["prompts"]
    top_apps = set(sorted(app_sizes, key=lambda name: (-app_sizes[name], name))[:8])
    out["apps"] = [row for row in out["apps"] if row["name"] in top_apps]
    for key in ("teams_locations", "file_locations"):
        out[key] = out[key][:15]

    # Choices stay independent of report slicers, but must respect test activity.
    app_options = _message_query(AppFilter(include_excluded=f.include_excluded), _REPORT_APP).where(
        Message.kind == "prompt", _REPORT_APP.is_not(None), _APP_KEY.not_in(REPORT_EXCLUDED_APP_SUFFIXES),
    )
    out["app_options"] = list((await session.scalars(app_options.distinct().order_by(_REPORT_APP))).all())
    out["offices"] = list((await session.scalars(
        select(_OFFICE).where(_OFFICE.is_not(None)).distinct().order_by(_OFFICE)
    )).all())
    out["source_reporting"] = await report_metadata(session)
    return out


async def _observed_locations(session, *, f, offices, chat_types, user_search):
    from api.observed_usage import prompt_population
    dialect = session.get_bind().dialect.name
    p = prompt_population(replace(f, offices=offices, chat_types=chat_types))
    q = select(p.c.conversation_id, p.c.app, p.c.chat_type, p.c.conversation_location,
        _teams_location(dialect, p.c.raw_json).label("teams_location"),
        _file_location(dialect, p.c.raw_json).label("file_location"))
    if text := (user_search or "").strip():
        q = q.where(or_(*(column.icontains(text, autoescape=True) for column in (p.c.name, p.c.upn, p.c.email))))
    prompts = q.cte("location_prompts")
    breakdown = select(prompts).where(prompts.c.chat_type.is_not(None)).subquery()
    query = union_all(
        _bucket_counts("apps", breakdown, breakdown.c.app, breakdown.c.chat_type),
        _bucket_counts("app_totals", prompts, prompts.c.app, require_label=True),
        _bucket_counts("conversation_locations", prompts, prompts.c.conversation_location, require_label=True),
        _bucket_counts("teams_locations", prompts, prompts.c.teams_location, require_label=True),
        _bucket_counts("file_locations", prompts, prompts.c.file_location, require_label=True),
    )
    out = {key: [] for key in ("apps", "app_totals", "conversation_locations", "teams_locations", "file_locations")}
    for row in (await session.execute(query)).all():
        entry = {"name": row.name, "prompts": row.prompts, "conversations": row.conversations}
        if row.bucket == "apps":
            entry["chat_type"] = row.chat_type
        out[row.bucket].append(entry)
    for rows in out.values():
        rows.sort(key=lambda r: (-r["prompts"], r["name"], r.get("chat_type") or ""))
    top = sorted(out["app_totals"], key=lambda r: (-r["prompts"], r["name"]))[:8]
    out["apps"] = [r for r in out["apps"] if r["name"] in {r["name"] for r in top}]
    for key in ("teams_locations", "file_locations"):
        out[key] = out[key][:15]
    options = prompt_population(AppFilter(include_excluded=f.include_excluded))
    out["app_options"] = list((await session.scalars(select(options.c.app).distinct().order_by(options.c.app))).all())
    out["offices"] = list((await session.scalars(select(_OFFICE).where(_OFFICE.is_not(None)).distinct().order_by(_OFFICE))).all())
    out["source_note"] = "Observed prompts include both sources; context charts require recorded History context."
    return out
