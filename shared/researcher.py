"""Researcher attribution from exact retained Purview prompt identity."""

from __future__ import annotations

from sqlalchemy import (
    Boolean,
    JSON,
    and_,
    case,
    func,
    literal,
    literal_column,
    or_,
    select,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.ext.compiler import compiles
from sqlalchemy.sql.functions import FunctionElement

RESEARCHER = "Researcher"
RESEARCHER_PREFIX = "MicrosoftAgent.Researcher."
_JSON = JSONB().with_variant(JSON(), "sqlite")


def is_researcher_identity(value: object) -> bool:
    return (
        isinstance(value, str)
        and value.startswith(RESEARCHER_PREFIX)
        and bool(value[len(RESEARCHER_PREFIX) :].strip())
    )


class _MessageAt(FunctionElement):
    type = _JSON
    inherit_cache = True


@compiles(_MessageAt, "sqlite")
def _sqlite_message(element, compiler, **kw):
    payload, ordinal = element.clauses
    return "json_extract(%s, '$.auditData.CopilotEventData.Messages[' || %s || ']')" % (
        compiler.process(payload, **kw),
        compiler.process(ordinal, **kw),
    )


@compiles(_MessageAt)
def _postgres_message(element, compiler, **kw):
    payload, ordinal = element.clauses
    return "(%s -> 'auditData' -> 'CopilotEventData' -> 'Messages' -> %s)" % (
        compiler.process(payload, **kw),
        compiler.process(ordinal, **kw),
    )


class _FlagIs(FunctionElement):
    type = Boolean()
    inherit_cache = True


def _flag(element):
    payload, ordinal, field, truth = element.clauses
    assert field.name in ("'isPrompt'", "'isResponse'")
    assert truth.name in ("true", "false")
    return payload, ordinal, field.name[1:-1], truth.name


@compiles(_FlagIs, "sqlite")
def _sqlite_flag(element, compiler, **kw):
    payload, ordinal, field, truth = _flag(element)
    return (
        "(json_type(%s, '$.auditData.CopilotEventData.Messages[' || %s || '].%s') = '%s')"
        % (
            compiler.process(payload, **kw),
            compiler.process(ordinal, **kw),
            field,
            truth,
        )
    )


@compiles(_FlagIs)
def _postgres_flag(element, compiler, **kw):
    payload, ordinal, field, truth = _flag(element)
    return (
        "((%s -> 'auditData' -> 'CopilotEventData' -> 'Messages' -> %s -> '%s')::text = '%s')"
        % (
            compiler.process(payload, **kw),
            compiler.process(ordinal, **kw),
            field,
            truth,
        )
    )


def _flag_is(source, candidate, field, truth=True):
    return _FlagIs(
        source.c.payload,
        candidate.c.ordinal,
        literal_column("'" + field + "'"),
        literal_column("true" if truth else "false"),
    ).is_(True)


def _first(*values):
    # Match extraction's `outer or nested`, including an explicitly empty outer field.
    return func.coalesce(*(func.nullif(value, "") for value in values))


def evidence_revision():
    from shared.models import UsageControl

    return (
        select(
            case(
                (
                    UsageControl.reporting_enabled.is_(True),
                    UsageControl.active_revision,
                ),
                else_=UsageControl.comparison_revision,
            )
        )
        .where(UsageControl.id == 1)
        .scalar_subquery()
    )


def _reference(tenant, user, thread, message, revision):
    from shared.models import UsageCandidate, UsageSourceRecord

    c = UsageCandidate.__table__.alias()
    source = UsageSourceRecord.__table__.alias()
    audit = source.c.payload["auditData"]
    event = audit["CopilotEventData"]
    item = _MessageAt(source.c.payload, c.c.ordinal)
    application = _first(
        audit["AppIdentity"].as_string(), event["AppIdentity"].as_string()
    )
    agent = func.coalesce(
        _first(audit["AgentId"].as_string(), event["AgentId"].as_string()), ""
    )
    conditions = [
        c.c.revision == revision,
        c.c.source == "audit",
        c.c.tenant_id == tenant,
        c.c.user_id == user,
        c.c.thread_id == thread,
        c.c.message_id == message,
        source.c.tenant_id == tenant,
        source.c.source == "audit",
        _first(audit["OrganizationId"].as_string(), source.c.tenant_id) == tenant,
        audit["Workload"].as_string() == "Copilot",
        _first(
            audit["Operation"].as_string(), source.c.payload["operation"].as_string()
        )
        == "CopilotInteraction",
        ~func.lower(agent).startswith("copilotstudio.", autoescape=True),
        func.substr(application, 1, len(RESEARCHER_PREFIX)) == RESEARCHER_PREFIX,
        func.length(func.trim(func.substr(application, len(RESEARCHER_PREFIX) + 1)))
        > 0,
        event["ThreadId"].as_string() == thread,
        item["Id"].as_string() == message,
    ]
    return c, source, item, conditions


def researcher_match(tenant, user, thread, message, revision, *, identity=None):
    """Recheck the original reference and conflicting siblings without adding rows.

    An older outside-scope rejection may have masked bad flags or a contradictory
    reference. Only a still-valid published identity can receive this display label;
    source rows and publication validity are never rewritten by a report read.
    """
    from shared.models import UsagePrompt

    c, source, item, conditions = _reference(tenant, user, thread, message, revision)
    facts = UsagePrompt.__table__.alias()
    valid_identity = (
        select(literal(1))
        .select_from(facts)
        .where(
            facts.c.revision == c.c.revision,
            facts.c.identity == c.c.identity,
            facts.c.tenant_id == c.c.tenant_id,
            facts.c.user_id == c.c.user_id,
            facts.c.thread_id == c.c.thread_id,
            facts.c.message_id == c.c.message_id,
            facts.c.valid.is_(True),
        )
        .correlate(c)
        .exists()
    )
    sibling, sibling_source, sibling_item, sibling_conditions = _reference(
        c.c.tenant_id, c.c.user_id, c.c.thread_id, c.c.message_id, c.c.revision
    )
    conflicting = or_(
        _flag_is(sibling_source, sibling, "isPrompt", False),
        and_(
            _flag_is(sibling_source, sibling, "isPrompt"),
            _flag_is(sibling_source, sibling, "isResponse"),
        ),
        and_(
            sibling_item["ThreadId"].as_string().is_not(None),
            sibling_item["ThreadId"].as_string() != c.c.thread_id,
        ),
    )
    conflict = (
        select(literal(1))
        .select_from(
            sibling.join(sibling_source, sibling_source.c.id == sibling.c.record_id)
        )
        .where(
            *sibling_conditions,
            sibling.c.identity == c.c.identity,
            conflicting,
        )
        .correlate(c)
        .exists()
    )
    conditions.extend(
        [
            valid_identity,
            ~conflict,
            c.c.kind == "prompt",
            or_(c.c.reason.is_(None), c.c.reason == "outside_product_scope"),
            or_(
                item["ThreadId"].as_string().is_(None),
                item["ThreadId"].as_string() == thread,
            ),
            _flag_is(source, c, "isPrompt"),
            func.coalesce(_flag_is(source, c, "isResponse"), False).is_(False),
        ]
    )
    if identity is not None:
        conditions.append(c.c.identity == identity)
    return (
        select(literal(1))
        .select_from(c.join(source, source.c.id == c.c.record_id))
        .where(*conditions)
        .exists()
    )


def _history_class_allowed(column):
    from shared.copilot_apps import REPORT_EXCLUDED_APP_SUFFIXES, app_class

    excluded = [
        v
        for suffix in REPORT_EXCLUDED_APP_SUFFIXES
        for v in (suffix, app_class(suffix).lower())
    ]
    return func.lower(func.trim(func.coalesce(column, ""))).not_in(excluded)


def message_app_label(default):
    from shared.models import AppConfig, Message

    tenant = select(AppConfig.tenant_id).where(AppConfig.id == 1).scalar_subquery()
    matched = researcher_match(
        Message.tenant_id,
        Message.user_id,
        Message.conversation_id,
        Message.message_id,
        evidence_revision(),
    )
    return case(
        (
            and_(
                Message.tenant_id == tenant,
                _history_class_allowed(Message.app_class),
                matched,
            ),
            RESEARCHER,
        ),
        else_=default,
    )


def conversation_app_label(default, thread, user):
    """Construct once after model registration so GROUP BY reuses its parameters."""
    from shared.models import AppConfig, Message

    m = Message.__table__.alias()
    tenant = select(AppConfig.tenant_id).where(AppConfig.id == 1).scalar_subquery()
    matched = researcher_match(
        m.c.tenant_id,
        m.c.user_id,
        m.c.conversation_id,
        m.c.message_id,
        evidence_revision(),
    )
    population = select(m.c.message_id).where(
        m.c.conversation_id == thread,
        m.c.user_id == user,
        m.c.tenant_id == tenant,
        m.c.kind == "prompt",
    )
    matched = and_(_history_class_allowed(m.c.app_class), matched)
    any_researcher = population.where(matched).exists()
    any_other = population.where(~matched).exists()
    return case(
        (any_researcher & ~any_other, RESEARCHER),
        (any_researcher, "Multiple apps"),
        else_=default,
    )
