"""Run the independent prompt classifier through existing analysis configuration."""
from __future__ import annotations

import logging
from datetime import datetime

from shared.llm import DEFAULT_MODEL
from shared.models import AppConfig
from worker.aoai import build_provider

logger = logging.getLogger("worker.frustration")


async def frustration_quietly(session_factory, *, job_name: str, since: datetime | None = None, max_tasks: int | None = None):
    try:
        async with session_factory() as session:
            cfg = await session.get(AppConfig, 1)
            if cfg is None or not (cfg.aoai_endpoint and cfg.aoai_key_encrypted):
                return None
            provider = build_provider(cfg)
            model = cfg.aoai_deployment or DEFAULT_MODEL
            scope = cfg.analysis_scope or "everything"
            per_week = cfg.analysis_sample_per_week or 10
        from worker.frustration import FrustrationError, run_frustration

        try:
            return await run_frustration(session_factory, provider=provider, model=model,
                                         since=since, scope=scope, sample_per_week=per_week,
                                         job_name=job_name, max_tasks=max_tasks)
        except FrustrationError as exc:
            # A hold, not a failure: the classifier definition is waiting to be
            # approved, or a run is already in progress. Nothing was sent, so
            # nothing is owed — reporting a failure and a backlog here would put
            # a red cross in Run history for working as designed. The message is
            # our own wording and carries nothing anybody typed.
            logger.info("Frustrated-prompt analysis not run: %s", exc)
            return None
    except Exception:
        # Provider diagnostics can repeat supplied conversation text. The
        # classifier records safe failure counts; never put raw exceptions here.
        logger.warning("Frustrated-prompt analysis did not complete; next analysis run will retry.")
        return {"failed": 1, "backlog": 1}
