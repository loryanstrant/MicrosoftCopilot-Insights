"""Executive projection and separate, administrator-only evidence editor."""
from datetime import datetime, timedelta, timezone
from hashlib import sha256
from typing import Annotated
from uuid import UUID, uuid4

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from api.auth import require_admin, require_exec_view
from api.outcomes import Target, report
from shared.db import get_session
from shared.models import AppConfig
from shared.outcome_models import TargetRevision as Revision

router = APIRouter(tags=["outcomes"], dependencies=[Depends(require_exec_view)])
Session = Annotated[AsyncSession, Depends(get_session)]
CONFLICT = "This target has changed. Reload before correcting it."


async def workspace(session: Session, response: Response) -> str | None:
    response.headers["Cache-Control"] = "private, no-store"
    cfg = await session.get(AppConfig, 1)
    if cfg and cfg.demo_persona_user_id:
        return None
    tenant = (cfg.tenant_id if cfg else None) or ""
    return sha256(tenant.strip().lower().encode()).hexdigest()


async def editor(space: Annotated[str | None, Depends(workspace)],
                 _=Depends(require_admin)) -> str:
    if space is None:
        raise HTTPException(403, "Customer evidence is unavailable in demo mode.")
    return space


Editor = Annotated[str, Depends(editor)]


def _demo_targets():
    """Independent fictional records, never written to a customer workspace."""
    today = datetime.now(timezone.utc).date()

    def ago(days):
        return today - timedelta(days=days)

    def period(age, value, *, pending=False, cash=None):
        return dict(start=ago(age + 20), end=ago(age), value=value, cash=cash,
                    source_type="operations", source="Service register",
                    validation="pending" if pending else "validated",
                    validated_on=None if pending else ago(age - 1),
                    validation_reference=None if pending else "Monthly reconciliation")

    cash = dict(currency="AUD", benefit=1560, actual_cost=1200,
                benefit_source="Recovered fees register", cost_source="Paid invoices",
                benefit_verified=True, cost_verified=True)
    targets = [
        Target(metric="Dispute turnaround", scope="Finance", unit="days", goal=5,
               direction="lower", active=True, due=ago(3), baseline=period(52, 8),
               interventions=[dict(on=ago(51), action="Introduce a dispute review checklist",
                                   owner="Finance lead")],
               follow_ups=[period(28, 6), period(3, 4, cash=cash)]),
        Target(metric="First-pass approvals", scope="Operations", unit="%", goal=90,
               direction="higher", active=True, due=ago(3), baseline=period(52, 76),
               interventions=[dict(on=ago(50), action="Coach reviewers on evidence and criteria",
                                   owner="Operations lead")],
               follow_ups=[period(3, 84)]),
        Target(metric="Reopened requests", scope="Service desk", unit="%", goal=6,
               direction="lower", active=True, due=ago(3), baseline=period(52, 9),
               follow_ups=[period(3, 5, pending=True)]),
    ]
    return [{"id": f"demo-{i}", "revision": 1, **report(t)} for i, t in enumerate(targets)]


@router.get("/metrics/outcomes")
async def read_report(session: Session, space: Annotated[str | None, Depends(workspace)],
                      mode_only: bool = False):
    if mode_only:
        return {"demo": space is None}
    if space is None:
        return {"demo": True, "targets": _demo_targets()}
    latest = (
        select(Revision.target_id, func.max(Revision.revision).label("version"))
        .where(Revision.workspace == space)
        .group_by(Revision.target_id).subquery()
    )
    rows = await session.scalars(
        select(Revision).join(latest, (Revision.target_id == latest.c.target_id)
                              & (Revision.revision == latest.c.version))
        .where(Revision.workspace == space)
        .order_by(Revision.recorded_at.desc(), Revision.target_id)
    )
    return {"demo": False, "targets": [
        {"id": row.target_id, "revision": row.revision, **report(Target.model_validate(row.document))}
        for row in rows
    ]}


async def current(session: AsyncSession, space: str, target_id: UUID) -> Revision:
    row = await session.scalar(
        select(Revision).where(Revision.workspace == space, Revision.target_id == str(target_id))
        .order_by(Revision.revision.desc()).limit(1)
    )
    if not row:
        raise HTTPException(404, "Target not found.")
    return row


@router.get("/admin/outcomes/{target_id}")
async def read_for_edit(target_id: UUID, session: Session, space: Editor):
    row = await current(session, space, target_id)
    return {"id": row.target_id, "revision": row.revision, "target": row.document}


async def store(session: AsyncSession, space: str, target_id: UUID, version: int, target: Target):
    session.add(Revision(workspace=space, target_id=str(target_id), revision=version,
                         document=target.model_dump(mode="json")))
    try:
        await session.flush()
    except IntegrityError as exc:
        # The composite primary key also catches simultaneous corrections.
        raise HTTPException(409, CONFLICT) from exc
    return {"id": str(target_id), "revision": version}


@router.post("/admin/outcomes", status_code=201)
async def create(target: Target, session: Session, space: Editor):
    return await store(session, space, uuid4(), 1, target)


@router.put("/admin/outcomes/{target_id}")
async def correct(target_id: UUID, revision: Annotated[int, Query(ge=1)],
                  target: Target, session: Session, space: Editor):
    row = await current(session, space, target_id)
    if row.revision != revision:
        raise HTTPException(409, CONFLICT)
    old = Target.model_validate(row.document)
    if old.baseline and any(getattr(old, key) != getattr(target, key)
                            for key in ("metric", "scope", "unit", "direction")):
        raise HTTPException(409, "Create a separate target for a different measure or scope.")
    return await store(session, space, target_id, revision + 1, target)
