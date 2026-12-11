"""What runs after every collection: Azure cost, the Copilot Credits read from
Graph, the spending policies, what each task cost, then analysis, the catalogue
and opportunities — each depends on the one before (opportunity evidence
includes credits), and none may undo the collection that triggered it."""
from __future__ import annotations

from datetime import datetime
from typing import Any

from worker.analysis import analyse_quietly
from worker.frustration_job import frustration_quietly
from worker.catalogue import catalogue_quietly
from worker.costs import costs_quietly
from worker.credits import collect_credits_quietly
from worker.ingest import SessionFactory
from worker.opportunities import opportunities_quietly
from worker.policies import collect_policies_quietly
from worker.taskcredits import match_task_credits_quietly


async def refresh_insights(
    session_factory: SessionFactory, *, prefix: str, analysis_since: datetime | None = None,
    include_azure_cost: bool = True,
) -> dict[str, Any]:
    """``prefix`` names the jobs in Run history: "scheduled", "manual", "backfill".

    ``analysis_since`` is the analysis lookback. Only a backfill passes one: it
    collects as far back as the administrator asked and judges only the part of
    that they asked to analyse, so older collected history is counted but not
    scored (``docs/consolidation.md`` → *Collection and analysis volume*).

    The scheduled analysis queue sets ``include_azure_cost=False`` because the
    worker reads Azure spend on an independent daily clock. Manual and backfill
    callers retain their cost read before matching and analysis.
    """
    result = {
        "azure_cost": (
            await costs_quietly(session_factory, job_name=f"{prefix}-azure-cost")
            if include_azure_cost else {"skipped": "Azure costs have an independent daily schedule."}
        ),
        # Read the credits from Graph before anything that reads what is stored:
        # the task-credit matching below works from the billing sessions this
        # writes, so collecting after it would use the previous run's figures.
        "credits_collected": await collect_credits_quietly(
            session_factory, job_name=f"{prefix}-credits"
        ),
        # The spending policies: the caps, and who they apply to. Read after the
        # credits and before anything that turns a cap into a remaining figure,
        # because a figure built on yesterday's audience would name the wrong
        # limit as the one binding somebody.
        "policies": await collect_policies_quietly(
            session_factory, job_name=f"{prefix}-policies"
        ),
        # What each Cowork task cost, matched against Microsoft's own billing
        # sessions. After the credits are collected, because it reads the
        # sessions they wrote.
        "task_credits": await match_task_credits_quietly(
            session_factory, job_name=f"{prefix}-task-credits"
        ),
        "analysis": await analyse_quietly(
            session_factory, job_name=f"{prefix}-analysis", since=analysis_since
        ),
    }
    brief = result["analysis"]
    paused = isinstance(brief, dict) and bool(brief.get("waiting_for_quota"))
    result["frustration"] = await frustration_quietly(
        session_factory, job_name=f"{prefix}-frustration", since=analysis_since,
        max_tasks=0 if paused else None,
    )
    # Catalogue/opportunity behaviour is unchanged; the new classifier does
    # not launch paid work after the existing judge reports quota pressure.
    result["catalogue"] = await catalogue_quietly(session_factory, job_name=f"{prefix}-catalogue")
    result["opportunities"] = await opportunities_quietly(session_factory, job_name=f"{prefix}-opportunities")
    return result
