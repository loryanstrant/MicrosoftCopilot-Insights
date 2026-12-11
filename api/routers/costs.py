"""The Azure Cost Management connection, and what has been loaded from it.

Admin only: test the connection, read the trailing cost window on demand, and
report how much daily cost is held and what a credit is priced at. Copilot
Credits themselves come from Graph (``worker.credits``), not from here, and
there are no uploads.
"""
from __future__ import annotations

import logging

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from api.auth import require_admin
from api.schemas import IngestRunOut
from shared.db import SessionLocal, get_session
from shared.diagnostics import safe_error
from shared.models import AppConfig, AzureDailyCost
from worker import costs as costs_mod

logger = logging.getLogger("api.costs")

router = APIRouter(prefix="/admin/costs", tags=["costs"], dependencies=[Depends(require_admin)])


@router.post("/azure/test")
async def test_azure(session: AsyncSession = Depends(get_session)) -> dict:
    """Read two days of cost from each configured subscription."""
    cfg = await session.get(AppConfig, 1)
    if cfg is None:
        return {"ok": False, "subscriptions": [], "detail": "Save your Microsoft Graph settings first."}
    return await costs_mod.test_azure_cost(cfg)


async def _collect() -> None:
    try:
        await costs_mod.collect_azure_costs(SessionLocal, job_name="manual-azure-cost")
    except Exception as exc:  # pragma: no cover - logged for observability
        logger.error("Manual Azure cost collection failed: %s", safe_error(exc))


@router.post("/azure/run", response_model=IngestRunOut)
async def run_azure(background: BackgroundTasks, session: AsyncSession = Depends(get_session)) -> IngestRunOut:
    cfg = await session.get(AppConfig, 1)
    if not (cfg and cfg.azure_subscription_ids):
        raise HTTPException(status_code=400, detail="Add at least one Azure subscription ID and save first.")
    background.add_task(_collect)
    return IngestRunOut(status="started", detail="Reading Azure cost in the background — Run history shows the result.")


@router.get("/status")
async def cost_status(session: AsyncSession = Depends(get_session)) -> dict:
    """How much Azure cost is loaded, and the credit price, for Settings."""
    first, last, rows = (await session.execute(
        select(func.min(AzureDailyCost.cost_date), func.max(AzureDailyCost.cost_date), func.count())
    )).one()
    price = await costs_mod.credit_price(session)
    return {
        "azure_rows": int(rows or 0),
        "azure_from": first.isoformat() if first else None,
        "azure_to": last.isoformat() if last else None,
        "price": price,
    }
