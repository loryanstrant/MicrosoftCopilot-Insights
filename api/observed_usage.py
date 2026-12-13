"""Shared observed-prompt SQL population and organisation-only comparison data.

No route in this module collects or rebuilds anything. Validation reads select
only a completed comparison revision; existing reports retain their legacy
population until a separately gated active revision has been published.
"""
from __future__ import annotations

from datetime import date, datetime, time, timedelta, timezone
from dataclasses import replace
from typing import Any

from sqlalchemy import Text, and_, case, cast, distinct, exists, func, literal, or_, select, union_all
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncSession

from shared.copilot_apps import APP_NAMES, SAFE_USAGE_APP_NAMES, REPORT_EXCLUDED_APP_SUFFIXES, REPORT_APP_ALIASES, app_class, report_app_name, report_app_sql, usage_app_label
from shared.researcher import message_app_label, researcher_match
from shared.prompt_only import NOT_PROMPT
from shared.usage_facts import HOST_NAMES
from shared.models import (
    AppConfig, Conversation, ConversationInsight, EntraUser, LicensedUser, Message,
    UsageCandidate, UsageControl, UsagePrompt, UsageRevision, UsageSourceRead, UsageSourceRecord, UsageReportScope,
)


def selected_revision(*, validation: bool = False):
    column = UsageControl.comparison_revision if validation else UsageControl.active_revision
    q = select(column).where(UsageControl.id == 1)
    if not validation:
        q = q.where(UsageControl.reporting_enabled.is_(True))
    return q.scalar_subquery()


async def active(session: AsyncSession) -> bool:
    from shared import db, request_cache

    async def lookup():
        if db.reads_run_concurrently():
            # Do not make the caller retain a pool connection while its nested
            # gather waits for more connections. This is our own read-only
            # session; the caller's transaction is never committed/rolled back.
            async with AsyncSession(bind=session.bind) as own:
                return await own.scalar(select(selected_revision())) is not None
        return await session.scalar(select(selected_revision())) is not None

    return await request_cache.once("usage:active-revision-present", lookup)


async def report_metadata(session: AsyncSession) -> dict:
    revision = await session.scalar(select(selected_revision()))
    return {"mode": "active" if revision else "validation_only", "revision": revision,
        "note": ("Observed prompts combine both sources; prompt text availability is separate."
                 if revision else "These figures still use History. Combined-source reporting is validation-only.")}


def utc_day(column):
    # Dates are UTC in storage. PostgreSQL's session zone must not choose days.
    from shared.db import engine
    value = func.timezone("UTC", column) if engine.dialect.name == "postgresql" else column
    return func.substr(cast(value, Text), 1, 10)


def _history_app(column=Message.app_class):
    prefix = app_class("").lower()
    raw = func.trim(func.coalesce(column, ""))
    suffix = case((func.substr(func.lower(raw), 1, len(prefix)) == prefix,
                   func.substr(raw, len(prefix) + 1)), else_=raw)
    key = func.lower(suffix)
    label = case((key.in_(("bizchat", "webchat", "privatechat")), "Copilot Chat"),
        *[(key == k.lower(), v) for k, v in SAFE_USAGE_APP_NAMES.items() if k not in {"BizChat", "WebChat"}],
        (key == "vivaengage", "Viva Engage"), (key == "officecopilotsearchanswer", "Copilot Search"),
        else_=case((suffix == "", "Unknown"), else_="Unrecognised History app"))
    return key, case(
        *[(key == alias, name) for alias, name in REPORT_APP_ALIASES.items()],
        else_=report_app_sql(label))


def _researcher_evidence():
    key, _ = _history_app(UsagePrompt.metadata_["app_class"].as_string())
    return and_(key.not_in(REPORT_EXCLUDED_APP_SUFFIXES), researcher_match(
        UsagePrompt.tenant_id, UsagePrompt.user_id, UsagePrompt.thread_id,
        UsagePrompt.message_id, UsagePrompt.revision, identity=UsagePrompt.identity))


def _observed_app():
    # Earlier extraction deliberately stored unknown History classes in a safe
    # bucket. Recover only the explicit requested aliases, never arbitrary raw
    # class wording and never a replacement for confirmed/uncertain audit hosts.
    key, _ = _history_app(UsagePrompt.metadata_["app_class"].as_string())
    alias = case(*[(key == name, label) for name, label in REPORT_APP_ALIASES.items()], else_=UsagePrompt.app)
    base = report_app_sql(case((
        UsagePrompt.history.is_(True) & (UsagePrompt.app == "Unrecognised History app")
        & (UsagePrompt.app_status == "App not confirmed"), alias), else_=UsagePrompt.app))
    return case((_researcher_evidence(), "Researcher"), else_=base)


def _conditions(f, p, *, usage_rules: bool = True):
    conditions = []
    mappings = (("users", p.c.user_id), ("departments", p.c.department),
                ("managers", p.c.manager_id), ("countries", p.c.country), ("offices", p.c.office))
    for attr, column in mappings:
        values = [v for v in getattr(f, attr, []) if v]
        if values:
            conditions.append(column.in_(values))
    excluded_users = [v for v in getattr(f, "exclude_users", []) if v]
    if excluded_users:
        conditions += [p.c.user_id.not_in(excluded_users), p.c.user_id != ""]
    if f.date_from:
        conditions.append(p.c.report_at >= datetime.combine(f.date_from, time.min, timezone.utc))
    if f.date_to and f.date_to < date.max:
        conditions.append(p.c.report_at < datetime.combine(f.date_to + timedelta(days=1), time.min, timezone.utc))
    apps = [report_app_name(v) for v in getattr(f, "apps", []) if v]
    if apps:
        ordinary = [v for v in apps if v != "Copilot Chat (web)"]
        test = p.c.app.in_(ordinary)
        if "Copilot Chat (web)" in apps:
            test |= (p.c.app == "Copilot Chat") & (p.c.chat_type == "Web")
        conditions.append(test)
    kinds = [v for v in getattr(f, "kinds", []) if v]
    if kinds:
        # Unknown kind is unknown, not an invented typed prompt.
        conditions.append(p.c.kind.in_(kinds))
    chat_types = [v for v in getattr(f, "chat_types", []) if v]
    if chat_types:
        conditions.append(or_(p.c.chat_type.in_(chat_types), p.c.conversation_type.in_(chat_types)))
    if not getattr(f, "include_excluded", False):
        conditions.append(p.c.excluded.is_(False))
    if getattr(f, "cowork_only", False):
        conditions.append(p.c.is_cowork.is_(True))
    if usage_rules:
        conditions.append(p.c.usage_eligible.is_(True))
    return conditions


def prompt_population(f, *, validation: bool = False, usage_rules: bool = True, anonymous: bool = False):
    """One row per selected canonical prompt, with content LEFT joined separately.

    Internal SQL includes context JSON for authorised aggregate consumers, not
    for returning to callers. Complete identity joins never use message ID alone.
    """
    revision = selected_revision(validation=validation)
    key, legacy_app = _history_app()
    legacy_app = message_app_label(legacy_app)
    original_type = func.coalesce(Message.conversation_type, UsagePrompt.metadata_["conversation_type"].as_string())
    ctype = func.lower(func.coalesce(original_type, ""))
    chat = case((ctype.contains("bizchat") | (key == "bizchat"), "Work"),
                (ctype.contains("webchat") | (key == "webchat"), "Web"), (key == "privatechat", "Temporary"))
    location = case((ctype.contains("appchat"), "App"),
                    (ctype.in_(("bizchat", "webchat", "coworkchat", "taskchat")), "Chat"))
    cfg_stamp = select(AppConfig.updated_at).where(AppConfig.id == 1).scalar_subquery()
    proof_eligible = and_(UsageReportScope.eligible.is_(True), UsageReportScope.evidence != "",
                          UsageReportScope.checked_at >= cfg_stamp)
    current_usage_eligible = case((UsagePrompt.history.is_(True), UsagePrompt.usage_eligible),
                                  else_=func.coalesce(proof_eligible, False))
    joins = (UsagePrompt.__table__
        .outerjoin(UsageReportScope, and_(UsageReportScope.tenant_id == UsagePrompt.tenant_id,
            UsageReportScope.user_id == UsagePrompt.user_id, UsageReportScope.thread_id == UsagePrompt.thread_id,
            UsageReportScope.message_id == UsagePrompt.message_id))
        .outerjoin(Message, and_(UsagePrompt.history.is_(True), Message.user_id == UsagePrompt.user_id,
            Message.conversation_id == UsagePrompt.thread_id, Message.message_id == UsagePrompt.message_id,
            Message.tenant_id == UsagePrompt.tenant_id))
        .outerjoin(Conversation, and_(Conversation.conversation_id == Message.conversation_id,
                                     Conversation.user_id == UsagePrompt.user_id))
        .outerjoin(ConversationInsight, ConversationInsight.conversation_id == Conversation.conversation_id)
        .outerjoin(EntraUser, EntraUser.user_id == UsagePrompt.user_id))
    common = [
        Message.conversation_id.label("history_conversation_id"), Message.message_id.label("history_message_id"),
        original_type.label("conversation_type"),
        func.coalesce(Conversation.is_cowork, UsagePrompt.metadata_["is_cowork"].as_boolean(), False).label("is_cowork"),
        func.coalesce(Message.prompt_origin, UsagePrompt.metadata_["prompt_origin"].as_string()).label("prompt_origin"),
        func.coalesce(Message.locale, UsagePrompt.metadata_["locale"].as_string()).label("locale"), Message.raw_json,
        EntraUser.display_name.label("name"), EntraUser.department, EntraUser.office_location.label("office"),
        EntraUser.country, EntraUser.manager_id, EntraUser.upn, EntraUser.email,
        case((Message.conversation_id.is_not(None), func.coalesce(ConversationInsight.kind, "typed"))).label("kind"),
        func.coalesce(ConversationInsight.excluded, False).label("excluded"),
        chat.label("chat_type"), location.label("conversation_location"),
    ]
    tenant = select(AppConfig.tenant_id).where(AppConfig.id == 1).scalar_subquery()
    canonical = select(
        UsagePrompt.tenant_id, UsagePrompt.user_id, UsagePrompt.conversation_key.label("conversation_id"),
        UsagePrompt.thread_id.label("source_conversation_id"), UsagePrompt.message_id,
        UsagePrompt.identity.label("prompt_id"), UsagePrompt.report_at, utc_day(UsagePrompt.report_at).label("day"),
        _observed_app().label("app"), UsagePrompt.app_status, UsagePrompt.history,
        or_(UsagePrompt.audit, _researcher_evidence()).label("audit"),
        UsagePrompt.content_available, current_usage_eligible.label("usage_eligible"), UsagePrompt.time_basis,
        *common,
    ).select_from(joins).where(UsagePrompt.revision == revision, UsagePrompt.valid.is_(True), and_(tenant.is_not(None), UsagePrompt.tenant_id == tenant))
    if validation:
        population = canonical.cte(None if anonymous else "observed_prompt_base")
    else:
        legacy = select(
            literal("").label("tenant_id"), Message.user_id, Message.conversation_id,
            Message.conversation_id.label("source_conversation_id"), Message.message_id,
            (Message.conversation_id + literal(":") + Message.message_id).label("prompt_id"),
            Message.created_at.label("report_at"), utc_day(Message.created_at).label("day"),
            legacy_app.label("app"), literal("App not confirmed").label("app_status"),
            literal(True).label("history"), literal(False).label("audit"),
            (Message.text.is_not(None) & (Message.text != "")).label("content_available"),
            key.not_in(REPORT_EXCLUDED_APP_SUFFIXES).label("usage_eligible"),
            literal("History send time").label("time_basis"),
            Message.conversation_id.label("history_conversation_id"), Message.message_id.label("history_message_id"),
            Message.conversation_type, func.coalesce(Conversation.is_cowork, False).label("is_cowork"),
            Message.prompt_origin, Message.locale, Message.raw_json,
            EntraUser.display_name.label("name"), EntraUser.department, EntraUser.office_location.label("office"),
            EntraUser.country, EntraUser.manager_id, EntraUser.upn, EntraUser.email,
            func.coalesce(ConversationInsight.kind, "typed").label("kind"),
            func.coalesce(ConversationInsight.excluded, False).label("excluded"),
            case((func.lower(func.coalesce(Message.conversation_type, "")).contains("bizchat") | (key == "bizchat"), "Work"),
                 (func.lower(func.coalesce(Message.conversation_type, "")).contains("webchat") | (key == "webchat"), "Web"),
                 (key == "privatechat", "Temporary")).label("chat_type"),
            case((func.lower(func.coalesce(Message.conversation_type, "")).contains("appchat"), "App"),
                 (Message.conversation_type.is_not(None), "Chat")).label("conversation_location"),
        ).select_from(Message).join(Conversation, and_(Conversation.conversation_id == Message.conversation_id,
                                                       Conversation.user_id == Message.user_id)) \
         .outerjoin(ConversationInsight, ConversationInsight.conversation_id == Conversation.conversation_id) \
         .outerjoin(EntraUser, EntraUser.user_id == Message.user_id) \
         .where(Message.kind == "prompt", revision.is_(None))
        population = union_all(canonical, legacy).cte(None if anonymous else "observed_prompt_base")
    return select(population).where(*_conditions(f, population, usage_rules=usage_rules)).cte(None if anonymous else "observed_prompts")


def _counts(p):
    both = p.c.history.is_(True) & p.c.audit.is_(True)
    total = lambda condition: func.coalesce(func.sum(case((condition, 1), else_=0)), 0)
    return [total(p.c.history).label("history"), total(p.c.audit).label("audit"), total(both).label("both"),
        func.count().label("combined"), total(p.c.history & ~p.c.audit).label("history_only"),
        total(p.c.audit & ~p.c.history).label("audit_only"), total(p.c.content_available).label("content_available")]


async def source_coverage(session: AsyncSession, f, *, now: datetime | None = None) -> dict:
    """A complete selection needs a continuous successful interval per account.

    Merge overlapping reads in SQL using gaps-and-islands. Bounding min/max alone
    never establishes coverage, and an old failure covered by a retry is not a
    permanent refusal. Account selection is licence holders plus observed owners.
    """
    now = now or datetime.now(timezone.utc)
    population = select(LicensedUser.user_id).outerjoin(EntraUser, EntraUser.user_id == LicensedUser.user_id)
    for attr, column in (("users", LicensedUser.user_id), ("departments", EntraUser.department),
                         ("managers", EntraUser.manager_id), ("countries", EntraUser.country),
                         ("offices", EntraUser.office_location)):
        if values := [v for v in getattr(f, attr, []) if v]:
            population = population.where(column.in_(values))
    observed = prompt_population(f, validation=True, usage_rules=False)
    # Activity owners already in the selected licence set cannot expand coverage.
    already_licensed = exists(population.where(LicensedUser.user_id == observed.c.user_id)).correlate(observed)
    additional_owners = select(observed.c.user_id).where(~already_licensed).distinct()
    accounts = population.union(additional_owners).cte("coverage_accounts")
    selected_count = select(func.count()).select_from(accounts).scalar_subquery()
    cfg = await session.get(AppConfig, 1)
    statements = []
    for source in ("history", "audit"):
        q = select(UsageSourceRead).where(UsageSourceRead.source == source,
            UsageSourceRead.tenant_id == (cfg.tenant_id if cfg else None))
        if source == "history":
            q = q.where(UsageSourceRead.account_id.in_(select(accounts.c.user_id)))
        lo = datetime.combine(f.date_from, time.min, timezone.utc) if f.date_from else None
        hi = datetime.combine(f.date_to + timedelta(days=1), time.min, timezone.utc) if f.date_to and f.date_to < date.max else None
        if lo:
            q = q.where(UsageSourceRead.ended_at > lo)
        if hi:
            q = q.where(UsageSourceRead.started_at < hi)
        reads = q.cte(source + "_coverage_reads")
        success = select(reads).where(reads.c.status == "complete").cte(source + "_coverage_success")
        bounds = select(func.min(success.c.started_at).label("start"),
            func.max(success.c.ended_at).label("end"), func.max(success.c.fetched_at).label("fetched"),
            func.count().label("reads")).cte(source + "_coverage_bounds")
        lower, upper = lo or bounds.c.start, hi or bounds.c.end
        previous_end = func.max(success.c.ended_at).over(partition_by=success.c.account_id,
            order_by=(success.c.started_at, success.c.ended_at), rows=(None, -1))
        ordered = select(success.c.account_id, success.c.started_at, success.c.ended_at,
                         previous_end.label("previous_end")).subquery()
        # History excludes both bounds, so adjacent reads do not prove coverage.
        overlap = ordered.c.started_at < ordered.c.previous_end if source == "history" else ordered.c.started_at <= ordered.c.previous_end
        island = func.sum(case((overlap, 0), else_=1)).over(partition_by=ordered.c.account_id,
            order_by=(ordered.c.started_at, ordered.c.ended_at), rows=(None, 0))
        marked = select(ordered, island.label("island")).subquery()
        spans = select(marked.c.account_id, func.min(marked.c.started_at).label("start"),
            func.max(marked.c.ended_at).label("end")).group_by(marked.c.account_id, marked.c.island).cte(source + "_coverage_spans")
        full = select(spans.c.account_id).where(
            spans.c.start < lower if source == "history" and lo else spans.c.start <= lower,
            spans.c.end >= upper).distinct().correlate(bounds)
        successful = select(func.count()).select_from(full.subquery()).scalar_subquery()
        if source == "audit":
            successful = case((successful > 0, selected_count), else_=0)
        covered_retry = exists(select(1).where(spans.c.account_id == reads.c.account_id,
            spans.c.start <= reads.c.started_at, spans.c.end >= reads.c.ended_at)).correlate(reads)
        failures = select(
            func.count(distinct(case((reads.c.status == "refused", reads.c.account_id)))).label("refused"),
            func.count().label("failed")).select_from(reads).where(
                reads.c.status != "complete", ~covered_retry).cte(source + "_coverage_failures")
        statements.append(select(literal(source).label("source"), selected_count.label("selected"),
            bounds.c.start, bounds.c.end, bounds.c.fetched, bounds.c.reads,
            successful.label("successful"), failures.c.refused, failures.c.failed)
            .select_from(bounds.join(failures, literal(True))))
    # Reuse account selection and read/span CTEs across both source calculations.
    measured = (await session.execute(union_all(*statements))).mappings().all()
    result = {}
    for row in measured:
        selected, successful = int(row["selected"]), int(row["successful"])
        state = "unavailable" if not row["reads"] else "partial" if row["failed"] or successful < selected else "complete"
        if row["fetched"] and state == "complete":
            fetched = row["fetched"] if row["fetched"].tzinfo else row["fetched"].replace(tzinfo=timezone.utc)
            if now - fetched > timedelta(days=2):
                state = "stale"
        result[row["source"]] = {"status": state, "window_start": _iso(row["start"]), "window_end": _iso(row["end"]),
            "fetched_at": _iso(row["fetched"]), "selected_accounts": selected,
            "successful_accounts": successful, "unread_accounts": max(selected - successful, 0), "refused_accounts": int(row["refused"])}

    return result


def _iso(value):
    if value is None:
        return None
    return (value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value).isoformat()


async def source_comparison(session: AsyncSession, f) -> dict:
    """Read one PostgreSQL publication snapshot without changing the caller's work."""
    if session.get_bind().dialect.name != "postgresql":
        return await _source_comparison(session, f)
    bind = session.bind
    engine = bind.engine if isinstance(bind, AsyncConnection) else bind
    if engine is None:
        raise ValueError("Source comparison needs a bound database session")
    # Pin both revision pointers and their mutable published facts. A revision
    # string alone cannot keep separate READ COMMITTED statements consistent.
    async with engine.connect() as connection:
        connection = await connection.execution_options(isolation_level="REPEATABLE READ")
        async with AsyncSession(bind=connection, expire_on_commit=False) as snapshot:
            return await _source_comparison(snapshot, f)


async def _source_comparison(session: AsyncSession, f) -> dict:
    if any(getattr(f, name, []) for name in ("kinds", "chat_types")):
        raise ValueError("Source comparison does not support task type or chat type filters")
    state = await session.get(UsageControl, 1)
    p = prompt_population(f, validation=True, usage_rules=False)
    config_stamp = select(AppConfig.updated_at).where(AppConfig.id == 1).scalar_subquery()
    # The complete scope primary key keeps this a one-to-one join, including
    # absent/stale proof, without a correlated lookup for every audit-only prompt.
    scoped = p.outerjoin(UsageReportScope, and_(UsageReportScope.tenant_id == p.c.tenant_id,
        UsageReportScope.user_id == p.c.user_id, UsageReportScope.thread_id == p.c.source_conversation_id,
        UsageReportScope.message_id == p.c.message_id))
    known_scope = func.coalesce(and_(UsageReportScope.evidence != "",
        UsageReportScope.checked_at >= config_stamp), False)
    gap = func.coalesce(func.sum(case(((p.c.history.is_(False) & ~known_scope), 1), else_=0)), 0)
    rows = [dict(r) for r in (await session.execute(select(p.c.app, p.c.app.label("label"), *_counts(p),
        gap.label("eligibility_gap")).select_from(scoped).group_by(p.c.app).order_by(p.c.app))).mappings()]
    eligibility_gap = sum(row.pop("eligibility_gap") for row in rows)
    summary = {column.key: sum(row[column.key] for row in rows) for column in _counts(p)}
    for row in rows:
        row["label"] = usage_app_label(row["app"])
    rows.sort(key=lambda row: (row["label"].casefold(), row["app"]))
    if f.apps:
        options = prompt_population(replace(f, apps=[]), validation=True, usage_rules=False)
        app_options = list((await session.scalars(select(options.c.app).distinct().order_by(options.c.app))).all())
    else:
        app_options = sorted(row["app"] for row in rows)
    coverage = await source_coverage(session, f)
    revision = state.comparison_revision if state else None
    # Diagnostics use the same person/date selection, but are not prompt totals.
    c = UsageCandidate
    facts = UsagePrompt
    diagnostic_reason = func.coalesce(c.reason, facts.reason, "population_scope_unproven")
    dq = select(c.record_id, c.ordinal, c.identity, c.kind, c.source, diagnostic_reason.label("reason")).select_from(c) \
        .outerjoin(facts, and_(facts.revision == c.revision, facts.identity == c.identity)) \
        .outerjoin(EntraUser, EntraUser.user_id == c.user_id) \
        .outerjoin(Conversation, and_(Conversation.conversation_id == c.thread_id, Conversation.user_id == c.user_id)) \
        .outerjoin(ConversationInsight, ConversationInsight.conversation_id == Conversation.conversation_id) \
        .where(c.revision == revision, c.kind.not_in(("response", NOT_PROMPT)), or_(c.reason.is_not(None),
            facts.identity.is_(None), facts.valid.is_(False)))
    cfg = await session.get(AppConfig, 1)
    dq = dq.where(c.tenant_id == (cfg.tenant_id if cfg else None))
    if not f.include_excluded:
        dq = dq.where(func.coalesce(ConversationInsight.excluded, False).is_(False))
    for attr, column in (("users", c.user_id), ("departments", EntraUser.department), ("managers", EntraUser.manager_id),
                         ("countries", EntraUser.country), ("offices", EntraUser.office_location)):
        if values := [v for v in getattr(f, attr, []) if v]:
            dq = dq.where(column.in_(values))
    if f.date_from:
        dq = dq.where(c.report_at >= datetime.combine(f.date_from, time.min, timezone.utc))
    if f.date_to and f.date_to < date.max:
        dq = dq.where(c.report_at < datetime.combine(f.date_to + timedelta(days=1), time.min, timezone.utc))
    # An event without message references has no prompt fact to filter on.
    # Only use its own recorded, allow-listed host and verified scope.
    host = case({key: report_app_name(name) for key, name in HOST_NAMES.items()},
                value=func.lower(c.host))
    event_host = case((and_(c.source == "audit", c.kind == "event", c.product_scope.is_(True),
                            c.population_scope.is_(True), c.reason == "messages_not_recorded"), host))
    by_event = dq.join(UsageSourceRecord, UsageSourceRecord.id == c.record_id).with_only_columns(
        UsageSourceRecord.source_id, func.min(event_host).label("app")
    ).where(c.kind == "event").group_by(UsageSourceRecord.source_id).having(
        func.count(distinct(event_host)) == 1).subquery()
    host_counts = (await session.execute(select(by_event.c.app, func.count())
        .group_by(by_event.c.app).order_by(by_event.c.app))).all()
    app_options = sorted(set(app_options).union(name for name, _ in host_counts))
    selected_apps = {report_app_name(v) for v in f.apps}
    event_hosts = [{"app": name, "events": count} for name, count in host_counts
                   if not selected_apps or name in selected_apps]
    if selected_apps:
        matching_events = select(by_event.c.source_id).where(by_event.c.app.in_(selected_apps))
        dq = dq.where(or_(_observed_app().in_(selected_apps), and_(c.kind == "event",
            event_host.in_(selected_apps), c.record_id.in_(select(UsageSourceRecord.id).where(
                UsageSourceRecord.source_id.in_(matching_events))))))
    diagnostics = dq.subquery()
    candidate_key = func.coalesce(diagnostics.c.identity,
        cast(diagnostics.c.record_id, Text) + literal(":") + cast(diagnostics.c.ordinal, Text))
    reasons = [dict(r) for r in (await session.execute(select(diagnostics.c.reason,
        func.count(distinct(case((diagnostics.c.kind != "event", candidate_key)))).label("count")).group_by(diagnostics.c.reason)
        .where(diagnostics.c.kind != "event").order_by(diagnostics.c.reason))).mappings()]
    events = select(UsageSourceRecord.source_id).join(diagnostics, diagnostics.c.record_id == UsageSourceRecord.id) \
        .where(diagnostics.c.source == "audit").distinct().subquery()
    unresolved = {"events": int(await session.scalar(select(func.count()).select_from(events)) or 0),
                  "candidates": sum(r["count"] for r in reasons), "reasons": reasons}
    for source in ("history", "audit"):
        if coverage[source]["status"] == "unavailable":
            for counts in [summary, *rows]:
                counts[source] = None
                counts["both"] = None
                counts["history_only"] = None
                counts["audit_only"] = None
    statuses = {v["status"] for v in coverage.values()}
    status = "unavailable" if statuses == {"unavailable"} or not revision else "complete" if statuses == {"complete"} else "partial"
    return {"mode": "active" if state and state.reporting_enabled and state.active_revision == revision else "validation_only",
        "revision": revision, "status": status, "summary": summary, "apps": rows, "app_options": app_options, "coverage": coverage,
        "report_eligibility_gap": eligibility_gap, "unresolved": unresolved, "event_hosts": event_hosts, "notes": [
            "Prompts found in both sources count once. Audit events are not prompt counts.",
            "Prompts with unconfirmed Usage/Where it's used eligibility remain in this comparison, but not those reports until confirmed.",
            "Content availability is separate from permission to read prompt wording.",
            "Successful-read bounds enclose recorded reads; gaps and publication completeness are not implied.",
            "Historical figures may be revised when History supplies send times or new evidence arrives.",
            "Validation-only figures do not replace the existing reports until the replay and scale gates pass.",
        ]}


def event_activity_users(f):
    """Verified in-scope events, never asserted unused or automatically coached."""
    c = UsageCandidate
    tenant = select(AppConfig.tenant_id).where(AppConfig.id == 1).scalar_subquery()
    q = select(c.user_id).outerjoin(EntraUser, EntraUser.user_id == c.user_id) \
        .outerjoin(Conversation, and_(Conversation.conversation_id == c.thread_id, Conversation.user_id == c.user_id)) \
        .outerjoin(ConversationInsight, ConversationInsight.conversation_id == Conversation.conversation_id) \
        .where(c.revision == selected_revision(), c.source == "audit", c.product_scope.is_(True),
            c.population_scope.is_(True), c.user_id.is_not(None), and_(tenant.is_not(None), c.tenant_id == tenant))
    if not f.include_excluded:
        q = q.where(func.coalesce(ConversationInsight.excluded, False).is_(False))
    for attr, column in (("users", c.user_id), ("departments", EntraUser.department), ("managers", EntraUser.manager_id),
                         ("countries", EntraUser.country), ("offices", EntraUser.office_location)):
        if values := [v for v in getattr(f, attr, []) if v]:
            q = q.where(column.in_(values))
    if f.date_from:
        q = q.where(c.report_at >= datetime.combine(f.date_from, time.min, timezone.utc))
    if f.date_to and f.date_to < date.max:
        q = q.where(c.report_at < datetime.combine(f.date_to + timedelta(days=1), time.min, timezone.utc))
    # A carried task/chat/app cut cannot be established from event-only metadata;
    # retain these people as unknown activity rather than label them unused.
    return q.distinct()
