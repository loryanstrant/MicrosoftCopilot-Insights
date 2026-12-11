"""Azure Cost Management, and what a Copilot Credit costs.

Two things live here:

* **Azure Cost Management** — daily actual cost per resource group and meter
  category, read with the same app registration (an Azure Resource Manager
  token; the app needs *Cost Management Reader* on each subscription). Cost
  restates as charges settle, so a trailing window is deleted and re-read.
* **The price of a credit** — :func:`credit_price`, which takes the price from
  Settings when there is one, otherwise divides Copilot Azure spend by the
  pay-as-you-go credits Microsoft reports for the same months, and otherwise
  falls back to the published list price.

Credits themselves are read from Graph by :mod:`worker.credits` and matched to
tasks by :mod:`worker.taskcredits`. Azure spend is never added to credits: it is
the same consumption expressed in currency (``docs/sources/copilot-credits.md``
→ *Keep separate*).
"""
from __future__ import annotations

import logging
import re
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from typing import Any

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from shared.diagnostics import safe_error
from shared.models import (
    AppConfig,
    AzureDailyCost,
    CreditFundingMonth,
    JobRun,
)
from shared.upsert import bulk_upsert
from worker.ingest import IngestError, SessionFactory, build_graph_client

logger = logging.getLogger("worker.costs")

DEFAULT_METER_KEYWORDS = ["copilot"]
# No MIN_WEIGHT_SECONDS. It was the floor on the working time a task counted for
# when a day's credits were shared out in proportion to how long each task
# worked, and that working time was measured from Copilot's replies. Credits are
# now shared equally and nothing weights a task at all
# (``worker.taskcredits``, ``docs/specs/prompts-only-retention.md``).
# Microsoft's pay-as-you-go list price per Copilot Credit — used for money
# when Settings has no price and Azure spend can't imply one.
LIST_PRICE = 0.01
LIST_CURRENCY = "USD"


# --- Azure Cost Management ---------------------------------------------------------
def cost_rows(subscription_id: str, pages: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Positional Cost Management rows to dicts, summed per natural key."""
    out: dict[tuple, dict[str, Any]] = {}
    for page in pages:
        idx = {str(c.get("name")): i for i, c in enumerate(page.get("columns") or [])}

        def get(row: list, *names: str) -> Any:
            for n in names:
                i = idx.get(n)
                if i is not None and i < len(row):
                    return row[i]
            return None

        for row in page.get("rows") or []:
            day = _usage_date(get(row, "UsageDate"))
            if day is None:
                continue
            rg = str(get(row, "ResourceGroupName", "ResourceGroup") or "").lower()
            meter = str(get(row, "MeterCategory") or "")
            key = (day, subscription_id, rg, meter)
            item = out.setdefault(key, {
                "cost_date": day, "subscription_id": subscription_id, "resource_group": rg,
                "meter_category": meter, "cost": 0.0, "currency": get(row, "Currency"),
            })
            item["cost"] += float(get(row, "Cost", "PreTaxCost", "CostUSD") or 0)
    return list(out.values())


def _usage_date(value: Any) -> date | None:
    if value is None:
        return None
    s = str(value)
    try:
        if re.fullmatch(r"\d{8}", s):
            return date(int(s[:4]), int(s[4:6]), int(s[6:]))
        return datetime.fromisoformat(s.replace("Z", "+00:00")).date()
    except ValueError:
        return None


def is_copilot_cost(row: Any, cfg: AppConfig | None) -> bool:
    """Whether a cost row counts as Copilot spend under Settings."""
    groups = {g.lower() for g in (cfg.cost_resource_groups if cfg else None) or []}
    words = [w.lower() for w in ((cfg.cost_meter_keywords if cfg else None) or DEFAULT_METER_KEYWORDS)]
    rg = (row["resource_group"] if isinstance(row, dict) else row.resource_group) or ""
    meter = ((row["meter_category"] if isinstance(row, dict) else row.meter_category) or "").lower()
    if groups and rg.lower() not in groups:
        return False
    return any(w in meter for w in words) if words else True


async def collect_azure_costs(
    session_factory: SessionFactory, *, job_name: str = "azure-cost", client: Any = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Re-read the trailing window of daily cost for each configured subscription."""
    now = now or datetime.now(timezone.utc)
    async with session_factory() as session:
        cfg = await session.get(AppConfig, 1)
        subs = [s.strip() for s in (cfg.azure_subscription_ids if cfg else None) or [] if s.strip()]
        if not subs:
            return {"skipped": "No Azure subscriptions in Settings."}
        window = max(1, min((cfg.cost_window_days or 10), 90))
        job = JobRun(job_name=job_name, status="running")
        session.add(job)
        await session.commit()
        job_id = job.id
    owns = client is None
    stats: dict[str, Any] = {"subscriptions": len(subs), "window_days": window, "rows": 0}
    try:
        if owns:
            client = build_graph_client(cfg)
        start = now - timedelta(days=window)
        errors: list[str] = []
        for sub in subs:
            try:
                rows = cost_rows(sub, await client.query_daily_costs(sub, start, now))
            except Exception as exc:  # noqa: BLE001 - one subscription failing isn't all
                # Which subscription is ours to say; what Azure said about it is
                # not. The prefix is kept so the screen still names the
                # subscription that was refused, and the tail is the failure's
                # type, status and code rather than Cost Management's own
                # wording — this blob is stored on the run and read back in Run
                # history (``docs/specs/prompts-only-retention.md``).
                errors.append(f"{sub}: {safe_error(exc)}")
                continue
            async with session_factory() as session:
                await session.execute(delete(AzureDailyCost).where(
                    AzureDailyCost.subscription_id == sub, AzureDailyCost.cost_date >= start.date()
                ))
                stats["rows"] += await bulk_upsert(
                    session, AzureDailyCost, rows,
                    index_elements=["cost_date", "subscription_id", "resource_group", "meter_category"],
                    update_keys=["cost", "currency"],
                )
                await session.commit()
        if errors:
            stats["errors"] = errors
        async with session_factory() as session:
            job = await session.get(JobRun, job_id)
            # Three outcomes, not two. A run where one subscription of several
            # was refused used to be recorded as a plain success, so Run history
            # put a solid "Succeeded" against a cost figure that is quietly
            # missing a subscription — and the only way to find out was to open
            # the run and read its stats. "partial" says it on the row.
            if not errors:
                job.status = "success"
            elif len(errors) == len(subs):
                job.status = "failed"
            else:
                job.status = "partial"
            if errors:
                stats["error"] = errors[0]
            job.finished_at = datetime.now(timezone.utc)
            job.stats = stats
            await session.commit()
        return stats
    except Exception as exc:
        async with session_factory() as session:
            job = await session.get(JobRun, job_id)
            job.status = "failed"
            job.finished_at = datetime.now(timezone.utc)
            # Label, not message: the same reasoning as the per-subscription
            # errors above, and the same destination.
            job.stats = {**stats, "error": safe_error(exc)}
            await session.commit()
        raise
    finally:
        if owns and client is not None:
            await client.aclose()


async def costs_quietly(session_factory: SessionFactory, *, job_name: str) -> dict[str, Any] | None:
    try:
        return await collect_azure_costs(session_factory, job_name=job_name)
    except Exception as exc:  # noqa: BLE001 - never undo a collection
        logger.error("Azure cost collection failed: %s", safe_error(exc))
        return None


async def test_azure_cost(cfg: AppConfig) -> dict[str, Any]:
    """Read two days of cost from each subscription. Never raises."""
    subs = [s.strip() for s in (cfg.azure_subscription_ids or []) if s.strip()]
    result: dict[str, Any] = {"ok": False, "subscriptions": [], "detail": None}
    if not subs:
        result["detail"] = "Add at least one Azure subscription ID and save first."
        return result
    try:
        client = build_graph_client(cfg)
    except IngestError as exc:
        # Safe to show as written: nothing has been sent to Azure yet, so this is
        # our own sentence about the configuration, not a quoted reply
        # (the same case as ``worker.ingest.test_graph_connection``).
        result["detail"] = str(exc)
        return result
    now = datetime.now(timezone.utc)
    try:
        for sub in subs:
            try:
                rows = cost_rows(sub, await client.query_daily_costs(sub, now - timedelta(days=2), now))
                copilot = [r for r in rows if is_copilot_cost(r, cfg)]
                result["subscriptions"].append({
                    "subscription_id": sub, "ok": True, "rows": len(rows), "copilot_rows": len(copilot),
                    "meter_categories": sorted({r["meter_category"] for r in rows if r["meter_category"]})[:12],
                })
            except Exception as exc:  # noqa: BLE001 - reported per subscription
                # ``text`` is read to classify the failure and never stored:
                # deciding whether to offer the role hint is a question *about*
                # Azure's wording, which is allowed; keeping that wording is
                # not. What the administrator is shown is the label plus our own
                # sentence (``docs/specs/prompts-only-retention.md``) — the
                # 300-character cap it replaces kept the *beginning* of the
                # reply, which is where a quoted payload starts.
                text = str(exc)
                hint = (
                    " Grant the app registration the Cost Management Reader role on this subscription."
                    if "403" in text or "AuthorizationFailed" in text else ""
                )
                result["subscriptions"].append({
                    "subscription_id": sub, "ok": False, "detail": safe_error(exc) + hint,
                })
        result["ok"] = all(s["ok"] for s in result["subscriptions"])
        if not result["ok"]:
            result["detail"] = next(s["detail"] for s in result["subscriptions"] if not s["ok"])
    finally:
        await client.aclose()
    return result


# --- what a credit costs -------------------------------------------------------------
async def credit_price(session: AsyncSession) -> dict[str, Any]:
    """The price per credit to show money with, and where it came from.

    Settings wins. Otherwise, for months where both are known: Copilot Azure
    spend divided by the pay-as-you-go credits in Microsoft's own monthly
    funding report (:class:`CreditFundingMonth`, read from Graph — not an
    upload). Otherwise Microsoft's pay-as-you-go list price — always in US
    dollars, whatever currency Azure bills in, so it is never mislabelled.
    """
    cfg = await session.get(AppConfig, 1)
    currency = (cfg.cost_currency if cfg else None) or await session.scalar(
        select(AzureDailyCost.currency).where(AzureDailyCost.currency.is_not(None)).limit(1)
    )
    if cfg and cfg.credit_price:
        return {"price": float(cfg.credit_price), "currency": currency, "source": "settings", "months": []}
    costs = (await session.execute(select(AzureDailyCost))).scalars().all()
    spend: dict[str, float] = defaultdict(float)
    for c in costs:
        if is_copilot_cost(c, cfg):
            spend[c.cost_date.strftime("%Y-%m")] += c.cost or 0
    # ``partial`` marks a figure Microsoft returned in an unexpected unit, and a
    # figure in an unknown unit must never be used in arithmetic (spec 8a.9), so
    # those rows are excluded rather than counted as credits.
    funding = (await session.execute(select(CreditFundingMonth).where(
        CreditFundingMonth.funding_class == "payAsYouGo",
        CreditFundingMonth.partial.is_(False),
    ))).scalars().all()
    paygo: dict[str, float] = defaultdict(float)
    for r in funding:
        if r.consumed_quantity is None:
            continue
        # ``period_month`` is already "YYYY-MM" — the same key the spend dict uses.
        paygo[r.period_month] += r.consumed_quantity
    months = []
    for m in sorted(set(spend) & set(paygo)):
        if paygo[m] > 0 and spend[m] > 0:
            months.append({"month": m, "spend": round(spend[m], 2), "paygo_credits": round(paygo[m], 2),
                           "price": spend[m] / paygo[m]})
    if months:
        total_spend = sum(m["spend"] for m in months)
        total_credits = sum(m["paygo_credits"] for m in months)
        return {"price": total_spend / total_credits, "currency": currency, "source": "implied", "months": months}
    return {"price": LIST_PRICE, "currency": LIST_CURRENCY, "source": "list", "months": []}
