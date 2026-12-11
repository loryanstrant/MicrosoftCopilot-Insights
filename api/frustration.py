"""Prompt-level friction counts; wording is exposed only by protected detail routes."""
from __future__ import annotations

from decimal import Decimal, ROUND_HALF_UP
from typing import Literal

from sqlalchemy import and_, case, distinct, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from api import observed_usage
from shared.models import Message, PromptFrustration
from worker.frustration import VERSION, current_condition

Finding = Literal["all", "frustration", "correction", "not_assessable"]


GAP_LABELS = {
    "no_wording": "Missing wording",
    "language_not_validated": "Unsupported language",
    "target_truncated": "Complete-text limit",
    "no_earlier_request": "Missing earlier request",
    "context_incomplete": "Incomplete context",
    "unsupported_evidence": "Unsupported evidence",
    "no_answer": "Inconclusive judgement",
}


def population(f):
    p = observed_usage.prompt_population(f, usage_rules=False)
    # Freshness is asked once, in the join, and not once per label. A finding
    # from another classifier version or about the conversation as it used to be
    # simply does not join, and a prompt with no joined finding already reads as
    # pending — the same answer the labels gave when each one re-asked the
    # question for itself. Asking it in the labels made PostgreSQL build the
    # whole correlated check once per reference: eighteen copies in the counting
    # statement alone, which cost fifteen seconds of executor startup on a
    # tenant of 658 prompts (``tests/frustration_speed_on_postgres.py``).
    current = PromptFrustration.status == "ok"
    language = PromptFrustration.status == "language_not_validated"
    text = and_(p.c.content_available.is_(True), Message.text.is_not(None), func.trim(Message.text) != "")
    state = lambda column: case((~text, "not_assessable"), (language, "not_assessable"),
                                (current, column), else_="pending")
    def gap(dimension):
        reason = PromptFrustration.evidence["unassessable"][dimension].as_string()
        return case(
            (~text, "no_wording"), (language, "language_not_validated"),
            (current & (getattr(PromptFrustration, dimension) == "not_assessable"),
             case((reason.in_(tuple(GAP_LABELS)), reason), else_="no_answer")),
        )

    # Failure rows have no freshness watermark, so ask about the latest failed
    # attempt separately. The pending guard below prevents counting a settled hold.
    failed = select(1).where(
        PromptFrustration.conversation_id == Message.conversation_id,
        PromptFrustration.message_id == Message.message_id,
        PromptFrustration.classifier_version == VERSION,
        PromptFrustration.status == "failed",
    ).correlate(Message).exists()
    return select(
        p.c.conversation_id, p.c.history_conversation_id, p.c.user_id, p.c.message_id,
        p.c.report_at.label("created_at"), p.c.app, p.c.name.label("user_name"),
        state(PromptFrustration.frustration).label("frustration"),
        state(PromptFrustration.correction).label("correction"),
        and_(text, current).label("checked"),
        current.label("processed"),
        (~text).label("missing_wording"), failed.label("failed"),
        gap("frustration").label("frustration_gap"),
        gap("correction").label("correction_gap"),
    ).select_from(p).outerjoin(Message, and_(
        Message.conversation_id == p.c.history_conversation_id,
        Message.message_id == p.c.history_message_id, Message.user_id == p.c.user_id,
    )).outerjoin(PromptFrustration, and_(
        PromptFrustration.conversation_id == Message.conversation_id,
        PromptFrustration.message_id == Message.message_id,
        PromptFrustration.classifier_version == VERSION,
        current_condition(Message, PromptFrustration),
    )).where(func.coalesce(p.c.prompt_origin, "typed") != "system",
             func.coalesce(p.c.kind, "typed").not_in(("scheduled", "likely_scheduled"))).cte("frustration_population")


def summary_query(p):
    """The counting statement, separate so a measurement can explain it."""
    total = lambda c: func.coalesce(func.sum(case((c, 1), else_=0)), 0)
    return select(
        func.count().label("eligible"), total(p.c.checked).label("checked"),
        total(p.c.frustration == "present").label("frustration"),
        total(p.c.correction == "present").label("correction"),
        total(p.c.frustration.in_(("present", "absent"))).label("frustration_assessable"),
        total(p.c.correction.in_(("present", "absent"))).label("correction_assessable"),
        total(or_(p.c.frustration == "not_assessable", p.c.correction == "not_assessable")).label("not_assessable"),
        total(p.c.frustration == "pending").label("pending"),
        func.count(distinct(case((p.c.frustration.in_(("present", "absent")), p.c.user_id)))).label("people_assessable"),
        func.count(distinct(case((p.c.frustration == "present", p.c.user_id)))).label("people_with_frustration"),
    )


def percentage(part: int, whole: int) -> float | None:
    return float((Decimal(part) * 100 / whole).quantize(Decimal("0.1"), rounding=ROUND_HALF_UP)) if whole else None


async def summary(session: AsyncSession, p) -> tuple[dict, int]:
    row = (await session.execute(summary_query(p))).mappings().one()
    values = {key: int(row[key]) for key in row}
    values["percentage"] = percentage(values["frustration"], values["frustration_assessable"])
    values["people_percentage"] = percentage(values["people_with_frustration"], values["people_assessable"])
    return values, values["people_assessable"]


async def report(session: AsyncSession, f, *, finding: Finding = "all", limit: int = 200, offset: int = 0, personal: bool = False) -> dict:
    p = population(f)
    totals, _ = await summary(session, p)
    conditions = []
    if personal:
        conditions.append(or_(p.c.frustration == "present", p.c.correction == "present"))
    if finding in ("frustration", "correction"):
        conditions.append(p.c[finding] == "present")
    elif finding == "not_assessable":
        conditions.append(or_(p.c.frustration == "not_assessable", p.c.correction == "not_assessable"))
    query = select(p.c.conversation_id, p.c.message_id, p.c.created_at, p.c.app, p.c.user_name, p.c.frustration, p.c.correction).where(*conditions)
    count = int(await session.scalar(select(func.count()).select_from(query.subquery())) or 0)
    rows = [dict(r) for r in (await session.execute(query.order_by(p.c.created_at.desc(), p.c.conversation_id, p.c.message_id)
                                               .limit(limit).offset(offset))).mappings()]
    for row in rows:
        if personal:
            row.pop("user_name", None)
        row["created_at"] = row["created_at"].isoformat() if row["created_at"] else None
    return {"summary": totals, "rows": rows, "total_rows": count}


async def executive(session: AsyncSession, f, *, min_group: int) -> dict:
    totals, people = await summary(session, population(f))
    # The checked population, not directory size, protects a small assessment sample.
    withheld = people < min_group
    fields = ("frustration", "correction", "frustration_assessable", "correction_assessable",
              "percentage", "people_with_frustration", "people_assessable", "people_percentage")
    return {"summary": None if withheld else {k: totals[k] for k in fields},
            "withheld": withheld, "min_group": min_group}


async def operational_status(session: AsyncSession) -> dict:
    """Admin counts only: never return findings, evidence, identities or error prose."""
    from api.metrics import TaskFilter

    p = population(TaskFilter(cowork_only=False))
    total = lambda c: func.coalesce(func.sum(case((c, 1), else_=0)), 0)
    pending = p.c.frustration == "pending"
    columns = [func.count().label("eligible"), total(p.c.processed).label("processed"),
               total(pending).label("waiting"), total(p.c.missing_wording).label("missing_wording"),
               total(pending & p.c.failed).label("failed"),
               total(p.c.frustration == "not_assessable").label("frustration_not_assessable"),
               total(p.c.correction == "not_assessable").label("correction_not_assessable")]
    for dimension in ("frustration", "correction"):
        for reason in GAP_LABELS:
            columns.append(total(p.c[f"{dimension}_gap"] == reason).label(f"{dimension}_{reason}"))
    row = (await session.execute(select(*columns).select_from(p))).mappings().one()
    result = {key: int(row[key]) for key in ("eligible", "processed", "waiting", "missing_wording",
              "failed", "frustration_not_assessable", "correction_not_assessable")}
    result["gaps"] = [{"reason": reason, "label": label,
        **{dimension: int(row[f"{dimension}_{reason}"]) for dimension in ("frustration", "correction")}}
        for reason, label in GAP_LABELS.items()]
    return result


async def conversation_labels(session: AsyncSession, conversation_id: str) -> dict[str, dict]:
    """Safe labels plus literal evidence quotations; caller applies wording redaction."""
    rows = (await session.execute(select(PromptFrustration).join(Message, and_(
        Message.conversation_id == PromptFrustration.conversation_id,
        Message.message_id == PromptFrustration.message_id,
    )).where(PromptFrustration.conversation_id == conversation_id,
             PromptFrustration.classifier_version == VERSION,
             PromptFrustration.status.in_(("ok", "language_not_validated")),
             Message.kind == "prompt", Message.text.is_not(None), func.trim(Message.text) != "",
             current_condition(Message, PromptFrustration)))).scalars()
    return {r.message_id: {
        "frustration": r.frustration if r.status == "ok" else "not_assessable",
        "correction": r.correction if r.status == "ok" else "not_assessable",
        "evidence": r.evidence if r.status == "ok" else None,
        "classifier_version": r.classifier_version,
    } for r in rows}
