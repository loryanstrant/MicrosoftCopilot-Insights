"""Admin routes (admin role required).

Configure Graph and Azure OpenAI (secrets encrypted, write-only), test the
connections, trigger a collection run or backfill, and read run status. All
routes here are gated by :func:`api.auth.require_admin`.
"""
from __future__ import annotations

import asyncio
import logging
import re
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException
from sqlalchemy import and_, func, not_, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from api.auth import CurrentUser, require_admin
from api.oidc import reset_app_cache, reset_group_cache
from api.schemas import (
    AppConfigIn,
    AppConfigOut,
    IngestRunOut,
    JobRunOut,
    OpportunityDecisionIn,
    PermissionCheckOut,
    RefreshScheduleOut,
    StatusOut,
    UseCaseMergeIn,
    TestAoaiOut,
    TestConnectionOut,
    TestGroupsOut,
)
from shared.crypto import encrypt
from shared.db import SessionLocal, gather_reads, get_session
from shared.diagnostics import safe_error
from shared.language import NOT_VALIDATED_STATUS
from shared.llm import LLMError, normalise_endpoint
from shared.models import (
    COWORK_ONLY,
    AppConfig,
    AuditRecord,
    EntraUser,
    IngestState,
    JobRun,
    LicensedUser,
    Message,
    Conversation,
    ConversationAnalysis,
    ConversationAudit,
    ConversationInsight,
    UseCase,
    UseCaseLabel,
    Opportunity,
)
from shared.object_ids import object_id
from shared.refresh_schedule import clamp_interval_hours, read_schedule
from worker import analysis as analysis_mod
from worker import audit as audit_mod
from worker import catalogue as catalogue_mod
from worker import opportunities as opportunities_mod
from worker.insights import refresh_insights
from worker.frustration_job import frustration_quietly
from worker.aoai import test_aoai_connection
from worker.permissions import check_permissions, not_configured
from worker.backfill import (
    get_progress,
    is_running as backfill_running,
    request_cancel,
    run_backfill,
)
from worker.ingest import (
    IngestError,
    run_ingest,
    sync_users,
    test_graph_connection,
    test_group_config,
    user_sync_running,
)

logger = logging.getLogger("api.admin")

router = APIRouter(prefix="/admin", tags=["admin"], dependencies=[Depends(require_admin)])

# Empty means "detect from the tenant's subscriptions" — see
# worker.licensing. A populated list is a deliberate administrator override.
_DEFAULT_SKUS: list[str] = []
_ingest_lock = asyncio.Lock()
_user_sync_lock = asyncio.Lock()


def _half_hour(value: float) -> float:
    """Snap an hour-of-day to the nearest half hour.

    The Settings dropdowns only offer half hours, so this is about anything
    else that calls the API: a stored 8.37 would render as neither 8:00 nor
    8:30 and could not be chosen again from the form it came back to.
    """
    return round(float(value) * 2) / 2


def _to_out(cfg: AppConfig | None) -> AppConfigOut:
    if cfg is None:
        return AppConfigOut(copilot_sku_ids=_DEFAULT_SKUS)
    return AppConfigOut(
        tenant_id=cfg.tenant_id,
        client_id=cfg.client_id,
        has_client_secret=bool(cfg.client_secret_encrypted),
        copilot_sku_ids=list(cfg.copilot_sku_ids or []),
        report_access_group_id=cfg.report_access_group_id,
        org_view_group_id=cfg.org_view_group_id,
        exec_view_group_id=cfg.exec_view_group_id,
        prompt_reader_group_id=cfg.prompt_reader_group_id,
        admin_group_id=cfg.admin_group_id,
        backfill_days=cfg.backfill_days,
        # None, not a default: blank means "analyse everything collected", which
        # is a different answer from any number of days.
        analysis_backfill_days=cfg.analysis_backfill_days,
        schedule_interval_hours=cfg.schedule_interval_hours or 24,
        aoai_endpoint=cfg.aoai_endpoint,
        aoai_deployment=cfg.aoai_deployment or "gpt-5.4-mini",
        has_aoai_key=bool(cfg.aoai_key_encrypted),
        analysis_mode=cfg.analysis_mode or "merged",
        analysis_scope=cfg.analysis_scope or analysis_mod.DEFAULT_ANALYSIS_SCOPE,
        analysis_sample_per_week=cfg.analysis_sample_per_week or analysis_mod.DEFAULT_SAMPLE_PER_WEEK,
        time_zone=cfg.time_zone or "UTC",
        work_start_hour=cfg.work_start_hour if cfg.work_start_hour is not None else 8,
        work_end_hour=cfg.work_end_hour if cfg.work_end_hour is not None else 18,
        work_days=list(cfg.work_days or [0, 1, 2, 3, 4]),
        waiting_threshold_minutes=cfg.waiting_threshold_minutes or 10,
        exclusion_phrases=list(cfg.exclusion_phrases or []),
        opportunity_min_people=cfg.opportunity_min_people or 3,
        exec_use_case_min_people=cfg.exec_use_case_min_people or 5,
        min_group_size=cfg.min_group_size or 5,
        azure_subscription_ids=list(cfg.azure_subscription_ids or []),
        cost_resource_groups=list(cfg.cost_resource_groups or []),
        cost_meter_keywords=list(cfg.cost_meter_keywords or ["copilot"]),
        cost_window_days=cfg.cost_window_days or 10,
        credit_price=cfg.credit_price,
        cost_currency=cfg.cost_currency,
        aoai_configured=bool(cfg.aoai_endpoint and cfg.aoai_key_encrypted),
        configured=bool(
            cfg.tenant_id and cfg.client_id and cfg.client_secret_encrypted
        ),
        updated_at=cfg.updated_at,
        updated_by=cfg.updated_by,
    )


async def _get_config(session: AsyncSession) -> AppConfig | None:
    return await session.get(AppConfig, 1)


@router.get("/config", response_model=AppConfigOut)
async def get_config(session: AsyncSession = Depends(get_session)) -> AppConfigOut:
    return _to_out(await _get_config(session))


_ANALYSIS_FIELDS = (
    "time_zone", "work_start_hour", "work_end_hour", "work_days",
    "waiting_threshold_minutes", "exclusion_phrases",
)
_GUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")


async def _rederive() -> None:
    from worker.derive import derive_quietly
    from worker.taskcredits import match_task_credits_quietly

    await derive_quietly(SessionLocal, logger=logger)
    # Working time decides how a measured credit total is apportioned across
    # a person's tasks, and it just changed, so the matching has to re-run.
    await match_task_credits_quietly(SessionLocal, job_name="config-task-credits")


@router.put("/config", response_model=AppConfigOut)
async def put_config(
    body: AppConfigIn,
    background: BackgroundTasks,
    user: CurrentUser = Depends(require_admin),
    session: AsyncSession = Depends(get_session),
) -> AppConfigOut:
    # Refuse an endpoint the app would later refuse to call, before anything changes.
    if body.aoai_endpoint is not None and body.aoai_endpoint.strip():
        try:
            normalise_endpoint(body.aoai_endpoint)
        except LLMError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    cfg = await _get_config(session)
    if cfg is None:
        cfg = AppConfig(id=1, copilot_sku_ids=_DEFAULT_SKUS)
        session.add(cfg)

    if body.tenant_id is not None:
        cfg.tenant_id = body.tenant_id.strip() or None
    if body.client_id is not None:
        cfg.client_id = body.client_id.strip() or None
    # Client secret is write-only: only update when a value is supplied.
    if body.client_secret:
        cfg.client_secret_encrypted = encrypt(body.client_secret)
    if body.copilot_sku_ids is not None:
        cfg.copilot_sku_ids = [s.strip() for s in body.copilot_sku_ids if s.strip()]
    if body.report_access_group_id is not None:
        cfg.report_access_group_id = body.report_access_group_id.strip() or None
    if body.org_view_group_id is not None:
        cfg.org_view_group_id = body.org_view_group_id.strip() or None
    if body.exec_view_group_id is not None:
        cfg.exec_view_group_id = body.exec_view_group_id.strip() or None
    if body.prompt_reader_group_id is not None:
        cfg.prompt_reader_group_id = body.prompt_reader_group_id.strip() or None
    if body.admin_group_id is not None:
        cfg.admin_group_id = body.admin_group_id.strip() or None
    if body.backfill_days is not None:
        cfg.backfill_days = body.backfill_days
    if body.analysis_backfill_days is not None:
        # 0 clears it: "analyse everything that was collected".
        cfg.analysis_backfill_days = body.analysis_backfill_days or None
    # Clamped after both have been assigned, and run on every save rather than
    # only when the analysis span itself was sent: asking to analyse more days
    # than were ever collected is not a thing that can happen, and a save that
    # only lowered the collection span would otherwise leave the stored
    # analysis span above it, making the Settings page lie back. The ordering
    # is load-bearing — read cfg, never body, because either field may be absent
    # from this request.
    if cfg.analysis_backfill_days is not None and cfg.backfill_days:
        cfg.analysis_backfill_days = min(cfg.analysis_backfill_days, cfg.backfill_days)
    if body.schedule_interval_hours is not None:
        cfg.schedule_interval_hours = max(1, min(body.schedule_interval_hours, 24))
    # --- Azure OpenAI (analysis engine) ---
    if body.aoai_endpoint is not None:
        cfg.aoai_endpoint = body.aoai_endpoint.strip() or None
    if body.aoai_deployment is not None:
        cfg.aoai_deployment = body.aoai_deployment.strip() or None
    # AOAI key is write-only: only update when a value is supplied.
    if body.aoai_key:
        cfg.aoai_key_encrypted = encrypt(body.aoai_key)
    # Not in _ANALYSIS_FIELDS, and deliberately not part of an analysis's input
    # hash: both modes answer the same fields, so switching does not make any
    # existing analysis wrong and must not re-send every task at model cost.
    if body.analysis_mode is not None:
        cfg.analysis_mode = body.analysis_mode
    # Also deliberately outside the input hash: narrowing to a sample changes
    # which tasks are sent from now on, not whether an existing analysis is
    # right. Widening back to everything picks the skipped ones up on the next
    # run because they still have no analysis row.
    if body.analysis_scope is not None:
        cfg.analysis_scope = body.analysis_scope
    if body.analysis_sample_per_week is not None:
        cfg.analysis_sample_per_week = body.analysis_sample_per_week
    # --- analysis settings ---
    before = {f: getattr(cfg, f, None) for f in _ANALYSIS_FIELDS}
    if body.time_zone is not None:
        from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

        tz = body.time_zone.strip() or "UTC"
        try:
            ZoneInfo(tz)
        except (ZoneInfoNotFoundError, ValueError) as exc:
            raise HTTPException(
                status_code=422, detail=f"“{tz}” isn't a time zone name like Australia/Sydney."
            ) from exc
        cfg.time_zone = tz
    if body.work_start_hour is not None:
        cfg.work_start_hour = _half_hour(body.work_start_hour)
    if body.work_end_hour is not None:
        cfg.work_end_hour = _half_hour(body.work_end_hour)
    # ``is None``, never ``or``: both ends are now floats and midnight is 0.0,
    # which is falsy. The old ``(start or 0) >= (end or 24)`` read a start of
    # midnight as midnight by luck and would read an end of midnight as the end
    # of the day, which is a different day from the one that was asked for.
    start = cfg.work_start_hour if cfg.work_start_hour is not None else 8.0
    end = cfg.work_end_hour if cfg.work_end_hour is not None else 18.0
    if start >= end:
        raise HTTPException(status_code=422, detail="Working hours must end after they start.")
    if body.work_days is not None:
        cfg.work_days = sorted({d for d in body.work_days if 0 <= d <= 6})
    if body.waiting_threshold_minutes is not None:
        cfg.waiting_threshold_minutes = body.waiting_threshold_minutes
    if body.exclusion_phrases is not None:
        cfg.exclusion_phrases = [p.strip() for p in body.exclusion_phrases if p.strip()][:50]
    if body.opportunity_min_people is not None:
        cfg.opportunity_min_people = max(2, min(body.opportunity_min_people, 50))
    if body.exec_use_case_min_people is not None:
        cfg.exec_use_case_min_people = max(2, min(body.exec_use_case_min_people, 50))
    # The schema already refuses anything outside 3..50 with a 422; the clamp is
    # the second line of defence, and its floor is 3, not 2.
    if body.min_group_size is not None:
        cfg.min_group_size = max(3, min(body.min_group_size, 50))

    def _list(values: list[str], *, lower: bool = False) -> list[str]:
        out = []
        for v in values:
            for part in str(v).replace("\n", ",").split(","):
                part = part.strip()
                if part and (part.lower() if lower else part) not in out:
                    out.append(part.lower() if lower else part)
        return out[:50]

    if body.azure_subscription_ids is not None:
        subs = _list(body.azure_subscription_ids, lower=True)
        bad = [s for s in subs if not _GUID.fullmatch(s)]
        if bad:
            raise HTTPException(status_code=422, detail=f"“{bad[0]}” isn't a subscription ID (a GUID).")
        cfg.azure_subscription_ids = subs
    if body.cost_resource_groups is not None:
        cfg.cost_resource_groups = _list(body.cost_resource_groups, lower=True)
    if body.cost_meter_keywords is not None:
        cfg.cost_meter_keywords = _list(body.cost_meter_keywords, lower=True) or ["copilot"]
    if body.cost_window_days is not None:
        cfg.cost_window_days = body.cost_window_days
    if body.credit_price is not None:
        cfg.credit_price = body.credit_price or None
    if body.cost_currency is not None:
        cfg.cost_currency = body.cost_currency.strip().upper() or None
    changed = any(getattr(cfg, f, None) != before[f] for f in _ANALYSIS_FIELDS)
    cfg.updated_by = user.username

    await session.commit()
    await session.refresh(cfg)
    # Credentials or the access group may have changed, so drop anything cached
    # against the old values rather than serving stale sign-in decisions.
    reset_app_cache()
    reset_group_cache()
    if changed:
        # Working hours and exclusions change every label; recompute them.
        background.add_task(_rederive)
    return _to_out(cfg)


@router.post("/test-connection", response_model=TestConnectionOut)
async def test_connection(
    session: AsyncSession = Depends(get_session),
) -> TestConnectionOut:
    cfg = await _get_config(session)
    if cfg is None:
        return TestConnectionOut(ok=False, detail="Graph is not configured yet.")
    try:
        result = await test_graph_connection(cfg)
    except ValueError as exc:
        # MSAL rejects a tenant it can't find before any request is made.
        logger.warning("Graph connection test failed: %s", exc)
        return TestConnectionOut(
            ok=False,
            detail="Microsoft couldn't find that tenant. Check the Tenant ID (a GUID, or yourtenant.onmicrosoft.com).",
        )
    return TestConnectionOut(**result)


@router.post("/test-permissions", response_model=PermissionCheckOut)
async def test_permissions(
    session: AsyncSession = Depends(get_session),
) -> PermissionCheckOut:
    """Check the five Copilot Credits permissions by using each of them.

    The app can't read its own granted roles back — that needs
    ``Application.Read.All``, which this product deliberately doesn't ask for —
    so each permission is checked with the cheapest real call that needs it
    (``worker.permissions``). A read, like the other test routes: nothing is
    saved and no cache is dropped.
    """
    cfg = await _get_config(session)
    if cfg is None:
        # Still five rows by name, rather than an empty list: the card renders a
        # row per permission and names all five whether or not anything could be
        # checked.
        return PermissionCheckOut(**not_configured())
    return PermissionCheckOut(**await check_permissions(cfg))


@router.post("/test-groups", response_model=TestGroupsOut)
async def test_groups(
    session: AsyncSession = Depends(get_session),
) -> TestGroupsOut:
    """Check each access group named in the saved configuration, one row per role.

    A read, never a write: testing a group changes no setting and drops no
    cached sign-in decision.
    """
    result = await test_group_config(await _get_config(session))
    return TestGroupsOut(**result)


@router.post("/test-aoai", response_model=TestAoaiOut)
async def test_aoai(
    session: AsyncSession = Depends(get_session),
) -> TestAoaiOut:
    cfg = await _get_config(session)
    if cfg is None:
        return TestAoaiOut(ok=False, detail="Azure OpenAI is not configured yet.")
    result = await test_aoai_connection(cfg)
    return TestAoaiOut(**result)


@router.post("/seed-demo", response_model=IngestRunOut)
async def seed_demo(reset: bool = True) -> IngestRunOut:
    """Seed synthetic Microsoft Copilot activity so the dashboards render
    without live Microsoft Graph.

    Explicit action only — nothing is ever seeded automatically on deploy.
    Credentials and app user accounts are never touched.
    """
    from scripts.seed_demo import seed

    stats = await seed(reset)
    return IngestRunOut(
        status="seeded",
        detail=(
            f"Seeded {stats['cowork_tasks']} Cowork tasks and "
            f"{stats['chat_conversations']} conversations in the other Copilot apps "
            f"for {stats['people']} people, "
            f"{stats.get('analyses', 0)} sample analyses, {stats.get('opportunities', 0)} opportunities "
            f"and {stats['job_runs']} collection runs."
        ),
    )


@router.post("/clear-demo", response_model=IngestRunOut)
async def clear_demo() -> IngestRunOut:
    """Remove all seeded data, leaving credentials and accounts intact.

    Run this before your first production run so demo numbers can't be mistaken
    for real ones.

    Nobody loses a page over it. The demo persona binding goes with the data,
    and that binding is what lets a local password administrator see the
    organisation pages, so :func:`shared.demo_access.keep_local_admin_view`
    writes that access down as the account's own first — otherwise this button
    would take the only administrator's reporting away and leave no screen that
    could give it back. It is said out loud in ``detail`` when it happened,
    because a button that quietly changes who can see what is worse than one
    that says so.
    """
    from scripts.seed_demo import clear

    stats = await clear()
    detail = "Demo data removed. Run now to load live data from Microsoft Graph."
    if stats.get("local_admin_view_kept"):
        detail += (
            " Administrator sign-ins keep the access to the organisation pages "
            "they already had."
        )
    return IngestRunOut(status="cleared", detail=detail)


async def _run_audit(
    job_name: str,
    lookback_days: int | None = None,
    analysis_lookback_days: int | None = None,
) -> None:
    """Enrich from the audit log, then bring the insights up to date.

    ``lookback_days`` bounds the audit search. ``analysis_lookback_days`` is a
    separate span and only a backfill sets one: history older than that is
    collected and counted, but not scored (``docs/consolidation.md``).
    """
    if audit_mod.is_running():
        logger.info("Audit enrichment already running; %s skipped.", job_name)
        return
    since = None
    if lookback_days:
        since = datetime.now(timezone.utc) - timedelta(days=lookback_days)
    analysis_since = None
    if analysis_lookback_days:
        analysis_since = datetime.now(timezone.utc) - timedelta(days=analysis_lookback_days)
    try:
        await audit_mod.run_audit(SessionLocal, job_name=job_name, since=since)
    except Exception as exc:  # pragma: no cover - logged for observability
        logger.error("%s failed: %s", job_name, safe_error(exc))
    # Analysis goes last so the model sees what the audit log recorded; it only
    # calls Azure OpenAI for tasks that are new or changed. The catalogue and
    # opportunities follow it.
    if not analysis_mod.is_running():
        await refresh_insights(
            SessionLocal,
            prefix=job_name.removesuffix("-audit"),
            analysis_since=analysis_since,
        )


async def _run_analysis(force: bool) -> None:
    brief_stats = None
    try:
        brief_stats = await analysis_mod.run_analysis(SessionLocal, job_name="manual-analysis", force=force)
    except Exception as exc:  # pragma: no cover - logged for observability
        logger.error("Manual analysis failed: %s", safe_error(exc))
    paused = isinstance(brief_stats, dict) and bool(brief_stats.get("waiting_for_quota"))
    await frustration_quietly(SessionLocal, job_name="manual-frustration", max_tasks=0 if paused else None)
    await catalogue_mod.catalogue_quietly(SessionLocal, job_name="manual-catalogue")
    await opportunities_mod.opportunities_quietly(SessionLocal, job_name="manual-opportunities")


async def _rebuild_catalogue() -> None:
    try:
        await catalogue_mod.run_catalogue(SessionLocal, rebuild=True, job_name="manual-catalogue")
    except Exception as exc:  # pragma: no cover - logged for observability
        logger.error("Catalogue rebuild failed: %s", safe_error(exc))
        return
    await opportunities_mod.opportunities_quietly(SessionLocal, job_name="manual-opportunities")


async def _run_opportunities(force: bool) -> None:
    try:
        await opportunities_mod.run_opportunities(SessionLocal, force=force, job_name="manual-opportunities")
    except Exception as exc:  # pragma: no cover - logged for observability
        logger.error("Opportunity assessment failed: %s", safe_error(exc))


def _busy() -> str | None:
    if analysis_mod.is_running():
        return "Task analysis is running — try again when it finishes."
    if catalogue_mod.is_running():
        return "The catalogue is being updated."
    if opportunities_mod.is_running():
        return "Opportunities are being assessed."
    return None


@router.post("/catalogue/rebuild", response_model=IngestRunOut)
async def catalogue_rebuild(background: BackgroundTasks) -> IngestRunOut:
    """Regroup every use-case label from scratch, then reassess opportunities."""
    if busy := _busy():
        return IngestRunOut(status="already_running", detail=busy)
    background.add_task(_rebuild_catalogue)
    return IngestRunOut(
        status="started",
        detail="Rebuilding the use-case catalogue, then reassessing opportunities. Run history shows both.",
    )


@router.post("/opportunities/run", response_model=IngestRunOut)
async def opportunities_run(
    background: BackgroundTasks, force: bool = False, session: AsyncSession = Depends(get_session)
) -> IngestRunOut:
    """Recommend routes for new or changed candidates; ``force`` reassesses all."""
    if busy := _busy():
        return IngestRunOut(status="already_running", detail=busy)
    cfg = await _get_config(session)
    if cfg is None or not (cfg.aoai_endpoint and cfg.aoai_key_encrypted):
        raise HTTPException(status_code=400, detail="Add your Azure OpenAI details in Settings first.")
    background.add_task(_run_opportunities, force)
    return IngestRunOut(status="started", detail="Assessing opportunities in the background.")


@router.put("/opportunities/{use_case_id}/decision")
async def opportunity_decision(
    use_case_id: str,
    body: OpportunityDecisionIn,
    user: CurrentUser = Depends(require_admin),
    session: AsyncSession = Depends(get_session),
) -> dict:
    """Record what the organisation decided. Kept across reassessments."""
    if await session.get(UseCase, use_case_id) is None:
        raise HTTPException(status_code=404, detail="Use case not found")
    opp = await session.get(Opportunity, use_case_id)
    if opp is None:
        # Not assessed yet: the decision is kept and the recommendation follows.
        opp = Opportunity(use_case_id=use_case_id, status="pending")
        session.add(opp)
    opp.decision = body.decision
    opp.decision_note = (body.note or "").strip() or None
    opp.decided_by = user.username
    opp.decided_at = datetime.now(timezone.utc)
    await session.commit()
    return {"use_case_id": use_case_id, "decision": opp.decision, "note": opp.decision_note}


@router.post("/use-cases/{use_case_id}/merge")
async def merge_use_case(
    use_case_id: str,
    body: UseCaseMergeIn,
    background: BackgroundTasks,
    session: AsyncSession = Depends(get_session),
) -> dict:
    """Fold one catalogue entry into another — for when the model kept apart
    work the organisation sees as the same. Labels move; a decision on the
    entry being folded is dropped. Kept until the catalogue is rebuilt."""
    if use_case_id == body.into:
        raise HTTPException(status_code=422, detail="Choose a different use case to merge into.")
    source = await session.get(UseCase, use_case_id)
    target = await session.get(UseCase, body.into)
    if source is None or target is None:
        raise HTTPException(status_code=404, detail="Use case not found")
    labels = (
        await session.execute(select(UseCaseLabel).where(UseCaseLabel.use_case_id == use_case_id))
    ).scalars().all()
    for label in labels:
        label.use_case_id = target.use_case_id
    target.source = "model" if source.source == "model" or target.source == "model" else target.source
    opp = await session.get(Opportunity, use_case_id)
    if opp is not None:
        await session.delete(opp)
    await session.delete(source)
    await session.commit()
    if not _busy():
        background.add_task(_run_opportunities, False)
    return {"merged": len(labels), "into": target.use_case_id, "name": target.name}


@router.post("/analysis/run", response_model=IngestRunOut)
async def analysis_run(
    background: BackgroundTasks, force: bool = False, session: AsyncSession = Depends(get_session)
) -> IngestRunOut:
    """Analyse new and changed tasks now; ``force`` re-analyses everything."""
    if analysis_mod.is_running():
        return IngestRunOut(status="already_running", detail="An analysis run is already in progress.")
    cfg = await _get_config(session)
    if cfg is None or not (cfg.aoai_endpoint and cfg.aoai_key_encrypted):
        raise HTTPException(status_code=400, detail="Add your Azure OpenAI details in Settings first.")
    background.add_task(_run_analysis, force)
    return IngestRunOut(
        status="started",
        detail=(
            "Re-analysing every task in the background."
            if force
            else "Analysing new and changed tasks in the background."
        ),
    )


@router.get("/analysis/progress")
async def analysis_progress() -> dict:
    return analysis_mod.get_progress()


async def _run_manual_ingest() -> None:
    async with _ingest_lock:
        try:
            await run_ingest(SessionLocal, job_name="manual")
        except Exception as exc:  # pragma: no cover - logged for observability
            logger.error("Manual ingest failed: %s", safe_error(exc))
            return
    # Enrichment follows the collection, outside the lock: Purview searches take
    # minutes, and a second Run now should not have to wait for one.
    await _run_audit("manual-audit")


@router.post("/ingest/run", response_model=IngestRunOut)
async def ingest_run(background: BackgroundTasks) -> IngestRunOut:
    if _ingest_lock.locked():
        return IngestRunOut(
            status="already_running", detail="An ingest is already in progress."
        )
    background.add_task(_run_manual_ingest)
    return IngestRunOut(
        status="started",
        detail=(
            "Collection started. Audit enrichment (tools, models, files and "
            "approvals) follows and takes a few minutes — Run history shows both."
        ),
    )


@router.post("/audit/run", response_model=IngestRunOut)
async def audit_run(
    background: BackgroundTasks, lookback_days: int | None = None
) -> IngestRunOut:
    """Search the audit log on its own — e.g. after granting the permission."""
    if audit_mod.is_running():
        return IngestRunOut(
            status="already_running", detail="Audit enrichment is already in progress."
        )
    if lookback_days is not None:
        lookback_days = max(1, min(lookback_days, audit_mod.RETENTION_DAYS))
    background.add_task(_run_audit, "manual-audit", lookback_days)
    return IngestRunOut(status="started", detail="Audit enrichment started in the background.")


@router.get("/audit/progress")
async def audit_progress() -> dict:
    return audit_mod.get_progress()


async def _run_user_sync() -> None:
    async with _user_sync_lock:
        try:
            await sync_users(SessionLocal)
        except IngestError as exc:
            logger.info("User refresh skipped: %s", exc)
        except Exception as exc:  # pragma: no cover - logged for observability
            logger.error("User refresh failed: %s", safe_error(exc))


@router.post("/users/refresh", response_model=IngestRunOut)
async def users_refresh(background: BackgroundTasks) -> IngestRunOut:
    """Re-read the directory and licence lists only (no Copilot history pull).

    The cheap half of a collection run: it answers "who exists and who holds a
    Copilot licence" without fetching anyone's Cowork history, so a stale
    Tenant users page can be repaired in a minute.
    """
    if _user_sync_lock.locked() or user_sync_running():
        return IngestRunOut(
            status="already_running", detail="A user refresh is already in progress."
        )
    background.add_task(_run_user_sync)
    return IngestRunOut(
        status="started", detail="Refreshing users in the background."
    )


async def _run_backfill(
    lookback_days: int | None, analysis_lookback_days: int | None = None
) -> None:
    """Collect history, enrich it, then analyse the part that was asked for.

    Two spans, not one. ``lookback_days`` is how far back to **collect**;
    ``analysis_lookback_days`` is how many of those days to **analyse**, and
    ``None`` means all of them. Older collected history is counted but not
    scored (``docs/consolidation.md`` → *Collection and analysis volume*).
    """
    try:
        stats = await run_backfill(SessionLocal, lookback_days=lookback_days)
    except Exception as exc:  # pragma: no cover - logged for observability
        logger.error("Backfill failed: %s", safe_error(exc))
        return
    if stats.get("cancelled"):
        return
    # The run reports the span it actually used, which is the configured default
    # when the caller named none. The audit search follows it, capped at what
    # Purview still holds, and the analysis span is capped at it too: analysing
    # days that were never collected finds nothing and costs a run.
    collected = stats.get("lookback_days")
    analysis_days = analysis_lookback_days
    if analysis_days is None:
        async with SessionLocal() as session:
            cfg = await _get_config(session)
            analysis_days = cfg.analysis_backfill_days if cfg else None
    if analysis_days and collected:
        analysis_days = min(analysis_days, collected)
    await _run_audit("backfill-audit", collected, analysis_days or None)


@router.post("/backfill/run", response_model=IngestRunOut)
async def backfill_run(
    background: BackgroundTasks,
    lookback_days: int | None = None,
    analysis_lookback_days: int | None = None,
) -> IngestRunOut:
    """Collect ``lookback_days`` of history and analyse the most recent
    ``analysis_lookback_days`` of it.

    Leaving the analysis span out falls back to the saved setting, and leaving
    both out analyses everything collected.
    """
    if backfill_running():
        return IngestRunOut(
            status="already_running", detail="A backfill is already in progress."
        )
    if lookback_days is not None:
        lookback_days = max(1, min(lookback_days, 3650))
    if analysis_lookback_days is not None:
        # 0 is how the UI says "analyse all of it".
        analysis_lookback_days = max(0, min(analysis_lookback_days, 3650)) or None
        # Clamped here as well as inside the run, because the sentence below is
        # returned straight away and would otherwise promise more days than the
        # run will actually score. Only possible when the caller named the
        # collection span too; when they didn't, the real span is the saved
        # default and the run does the clamping.
        if analysis_lookback_days and lookback_days:
            analysis_lookback_days = min(analysis_lookback_days, lookback_days)
    background.add_task(_run_backfill, lookback_days, analysis_lookback_days)
    detail = "Backfill started in the background."
    if analysis_lookback_days:
        detail = (
            f"Backfill started in the background. The most recent "
            f"{analysis_lookback_days} days of it will be analysed; the rest is counted but not scored."
        )
    return IngestRunOut(status="started", detail=detail)


@router.get("/backfill/progress")
async def backfill_progress() -> dict:
    return get_progress()


@router.post("/backfill/cancel", response_model=IngestRunOut)
async def backfill_cancel() -> IngestRunOut:
    request_cancel()
    return IngestRunOut(status="cancelling", detail="Backfill cancellation requested.")


@router.get("/backfill/history")
async def backfill_history(
    session: AsyncSession = Depends(get_session),
) -> list[dict]:
    """Past historical-backfill runs, most recent first (for the audit table)."""
    rows = (
        await session.execute(
            select(JobRun)
            .where(JobRun.job_name == "backfill")
            .order_by(JobRun.started_at.desc())
            .limit(25)
        )
    ).scalars().all()
    return [
        {
            "id": r.id,
            "status": r.status,
            "started_at": r.started_at.isoformat() if r.started_at else None,
            "finished_at": r.finished_at.isoformat() if r.finished_at else None,
            "stats": r.stats,
        }
        for r in rows
    ]


@router.get("/backfill/coverage")
async def backfill_coverage(session: AsyncSession = Depends(get_session)) -> dict:
    """Return stored prompt dates separately from per-user read boundaries."""
    earliest_prompt = await session.scalar(
        select(Message.created_at)
        .where(Message.kind == "prompt", Message.created_at.is_not(None))
        .order_by(Message.created_at)
        .limit(1)
    )
    earliest = await session.scalar(
        select(func.min(IngestState.watermark)).where(
            IngestState.key.like("backfillstart:%")
        )
    )
    earliest_conversation = await session.scalar(select(func.min(Conversation.conversation_date)))
    total_conversations = await session.scalar(select(func.count()).select_from(Conversation)) or 0
    last = await session.scalar(
        select(JobRun)
        .where(JobRun.job_name == "backfill")
        .order_by(JobRun.started_at.desc())
        .limit(1)
    )
    # Keep the mixed watermark/conversation fields for existing API clients.
    # The Settings page uses the independent dates instead.
    now = datetime.now(timezone.utc)
    reaches = []
    if earliest is not None:
        # SQLite hands the watermark back without a zone; treat it as UTC, as
        # every other reader of a stored timestamp here does.
        aware = earliest if earliest.tzinfo else earliest.replace(tzinfo=timezone.utc)
        reaches.append(((now - aware).days, aware.date()))
    if earliest_conversation is not None:
        reaches.append(((now.date() - earliest_conversation).days, earliest_conversation))
    lookback_days, history_from = max(reaches) if reaches else (None, None)
    return {
        "earliest_covered": earliest.isoformat() if earliest else None,
        "earliest_prompt": earliest_prompt.isoformat() if earliest_prompt else None,
        "earliest_conversation": earliest_conversation.isoformat() if earliest_conversation else None,
        "history_from": history_from.isoformat() if history_from else None,
        "lookback_days": lookback_days,
        "total_conversations": total_conversations,
        "has_run": last is not None,
        "last_run_at": last.started_at.isoformat() if last and last.started_at else None,
    }


@router.get("/run-history")
async def run_history(
    limit: int = 100,
    session: AsyncSession = Depends(get_session),
) -> list[dict]:
    """Every collection, user refresh and backfill run, newest first.

    Admin-only: a failed row carries its error detail.
    """
    from api import metrics

    return await metrics.run_history(session, limit=max(1, min(limit, 500)))


@router.get("/refresh-schedule", response_model=RefreshScheduleOut)
async def refresh_schedule(session: AsyncSession = Depends(get_session)) -> RefreshScheduleOut:
    cfg = await _get_config(session)
    if not (cfg and cfg.tenant_id and cfg.client_id and cfg.client_secret_encrypted):
        return RefreshScheduleOut(configured=False)
    return RefreshScheduleOut(
        configured=True,
        next_refresh_at=await read_schedule(session, clamp_interval_hours(cfg.schedule_interval_hours)),
    )


@router.get("/status", response_model=StatusOut)
async def status(session: AsyncSession = Depends(get_session)) -> StatusOut:
    cfg = await _get_config(session)
    last = await session.scalar(
        select(JobRun).order_by(JobRun.started_at.desc()).limit(1)
    )
    conversations = await session.scalar(select(func.count()).select_from(Conversation)) or 0
    messages = await session.scalar(select(func.count()).select_from(Message)) or 0
    prompts = (
        await session.scalar(
            select(func.count()).select_from(Message).where(Message.kind == "prompt")
        )
        or 0
    )
    enriched = await session.scalar(
        select(func.count()).select_from(ConversationAudit).where(
            ConversationAudit.conversation_id.in_(select(Conversation.conversation_id))
        )
    ) or 0
    audit_records = await session.scalar(select(func.count()).select_from(AuditRecord)) or 0
    analysed = await session.scalar(
        select(func.count()).select_from(ConversationAnalysis).where(
            ConversationAnalysis.status == "ok", ConversationAnalysis.conversation_id.in_(select(Conversation.conversation_id))
        )
    ) or 0
    licensed = await session.scalar(select(func.count()).select_from(LicensedUser)) or 0
    entra = await session.scalar(select(func.count()).select_from(EntraUser)) or 0

    last_out = (
        JobRunOut(
            id=last.id,
            job_name=last.job_name,
            status=last.status,
            started_at=last.started_at,
            finished_at=last.finished_at,
            stats=last.stats,
        )
        if last is not None
        else None
    )
    return StatusOut(
        configured=bool(
            cfg and cfg.tenant_id and cfg.client_id and cfg.client_secret_encrypted
        ),
        last_run=last_out,
        conversations=conversations,
        prompts=prompts,
        messages=messages,
        conversations_enriched=enriched,
        audit_records=audit_records,
        tasks_analysed=analysed,
        licensed_users=licensed,
        entra_users=entra,
    )


# Run-history job names, grouped into the jobs an administrator thinks in.
_JOB_FAMILIES: list[tuple[str, str]] = [
    ("collection", "Collection"),
    ("audit", "Audit enrichment"),
    ("analysis", "Analysis"),
    ("catalogue", "Use cases and opportunities"),
    ("azure-cost", "Azure cost"),
    ("backfill", "Backfill"),
]


def _job_family(job_name: str) -> str:
    name = job_name or ""
    # Collection refreshes the directory too; "users" is the manual refresh alone.
    if name in ("scheduled", "manual", "users"):
        return "collection"
    if name.endswith("-opportunities"):
        return "catalogue"
    for key, _ in _JOB_FAMILIES:
        if name == key or name.endswith(f"-{key}"):
            return key
    return "other"


async def _earliest_latest_conversation(
    session: AsyncSession,
) -> tuple[datetime | None, datetime | None]:
    """Earliest and latest ``started_at`` across every held conversation, as
    one row from one query — fetched here, inside the job, rather than handed
    back as an unconsumed ``Result`` that :func:`shared.db.gather_reads` may
    have run against a connection already closed by the time the caller looks
    at it.
    """
    return (
        await session.execute(
            select(func.min(Conversation.started_at), func.max(Conversation.started_at))
        )
    ).one()


async def _recent_runs(session: AsyncSession, since: datetime) -> list[JobRun]:
    """Every run started since ``since``, newest first — fetched with
    ``.all()`` here for the same reason as :func:`_earliest_latest_conversation`:
    a ``ScalarResult`` is not safe to walk after its own job's session closes.

    The rows themselves outlive that session, which is safe for the reason set
    out in :func:`shared.db.gather_reads`: nothing in ``shared/models.py``
    declares a ``relationship``, so every attribute of a :class:`JobRun` is a
    column already loaded by the query above.
    """
    return list(
        await session.scalars(
            select(JobRun).where(JobRun.started_at >= since).order_by(JobRun.started_at.desc())
        )
    )


@router.get("/overview")
async def overview(session: AsyncSession = Depends(get_session)) -> dict:
    """What an administrator needs at a glance: is it set up, is it running, how much is there.

    Administrators see no reporting data, so this carries counts, dates and run
    outcomes only: no names, departments or conversation content.
    """
    from api.metrics import HAS_TYPED_PROMPT, JOB_STATUS_STATE
    from shared.version import APP_VERSION, BUILD_DATE, BUILD_TIME

    now = datetime.now(timezone.utc)

    # Every Copilot app, deliberately: this page reports what collection holds,
    # so it is the one surface that does not carry ``COWORK_ONLY``. Everything
    # labelled "Cowork" here is the Cowork subset of the same total.
    _cowork_stmt = select(func.count()).select_from(Conversation).where(COWORK_ONLY)
    # Analysis covers every Copilot app, so this counts every app. Measured
    # against the Cowork subset instead it would read past 100% and "waiting"
    # would sit at zero for ever, the moment one chat conversation was judged.
    #
    # The guard is "the conversation it analysed is still here": an analysis row
    # outlives the conversation it was about, and counting one of those would
    # make this read higher than the conversation count above it. Asked as a
    # correlated ``EXISTS`` rather than ``IN (SELECT every conversation id)``,
    # which is the same question and the same answer, but stops at the first
    # matching row instead of building the whole tenant's id list for each
    # count (issue #93 — this page measured 6.7 seconds).
    _analysed_stmt = select(func.count()).select_from(ConversationAnalysis).where(
        ConversationAnalysis.status == "ok",
        select(Conversation.conversation_id)
        .where(Conversation.conversation_id == ConversationAnalysis.conversation_id)
        .exists(),
    )
    # Work genuinely owed, asked as a question rather than worked out by
    # subtraction: the conditions are the ones ``worker.analysis.candidates``
    # uses, so what this calls "waiting" is what the next run would pick up.
    # Mirroring them in SQL rather than calling ``candidates()`` is deliberate —
    # that function reads every conversation in the tenant into memory, which is
    # the worker's job once a run and not something an admin page should do on
    # every load — but it means the two have to be kept in step, and a count
    # that can never reach zero is as misleading as one that is always zero.
    # Three conditions, each matching one of its refusals:
    #
    # * Test activity is never sent (``excluded``).
    # * A conversation whose prompts were all raised by something other than a
    #   person has no brief to judge, so it is never sent and never will be.
    #   Only applies where a score is owed — a scheduled run's words are
    #   Cowork's, and it is classified rather than scored.
    # * A recurring schedule is judged once, on its newest run; the earlier runs
    #   borrow that analysis and are never candidates. Counting them would leave
    #   a tenant with active schedules permanently "waiting" on work no run will
    #   ever do.
    #
    # One already held back because its language is unproven counts as settled,
    # not waiting: nothing is owed until ``VALIDATED_LANGUAGES`` widens.
    #
    # Under the *sample* scope some of these will never be sent: the scope caps
    # how many of a person's chat conversations are judged each week. They are
    # still counted here — they are collected, eligible and unjudged, which is
    # what an administrator is asking about.
    _settled = select(ConversationAnalysis.conversation_id).where(
        ConversationAnalysis.status.in_(("ok", NOT_VALIDATED_STATUS))
    ).scalar_subquery()
    # "Did a person actually type anything into this?" is asked by importing
    # :data:`api.metrics.HAS_TYPED_PROMPT`, never by writing it out again here.
    # This page used to have its own copy, worded ``prompt_origin IS NULL OR
    # prompt_origin <> 'system'`` where that one says ``coalesce(...)``. Same
    # meaning, same number — and no use of ``ix_messages_typed_prompt``, because
    # a planner decides a partial index applies by matching the expression
    # rather than by understanding it. That wording cost this page 5.9 of its
    # 6.1 seconds (issue #93).
    # Whether a score is owed at all, in the same shape as ``candidates()``: a
    # run of a schedule is classified, anything else is scored.
    _scored = or_(
        ConversationInsight.kind.is_(None),
        ConversationInsight.kind.not_in(analysis_mod.CLASSIFIED_KINDS),
        and_(ConversationInsight.kind == "scheduled", ConversationInsight.schedule_id.is_(None)),
    )
    _run, _run_insight = aliased(Conversation), aliased(ConversationInsight)
    # A later run of the same schedule, in the order ``candidates()`` walks:
    # newest first, conversation id breaking a tie so both agree on which one of
    # two runs stamped at the same instant is the representative.
    _superseded = (
        select(_run.conversation_id)
        .join(_run_insight, _run_insight.conversation_id == _run.conversation_id)
        .where(
            _run_insight.schedule_id == ConversationInsight.schedule_id,
            _run_insight.kind.in_(analysis_mod.CLASSIFIED_KINDS),
            or_(
                _run.started_at > Conversation.started_at,
                and_(
                    _run.started_at == Conversation.started_at,
                    _run.conversation_id > Conversation.conversation_id,
                ),
            ),
        )
        .exists()
    )
    # Everything both halves of the count have in common. A ``Select`` is
    # immutable, so calling ``.where()`` on it twice below builds two statements
    # and changes neither.
    _awaiting_base = (
        select(func.count()).select_from(Conversation)
        .outerjoin(
            ConversationInsight,
            ConversationInsight.conversation_id == Conversation.conversation_id,
        )
        .where(
            Conversation.first_prompt_id.is_not(None),
            or_(ConversationInsight.excluded.is_(None), ConversationInsight.excluded.is_(False)),
            Conversation.conversation_id.not_in(_settled),
        )
    )
    # Asked as two counts added together rather than as one ``OR``, and the
    # database adds them — the figure is still a single number out of SQL.
    #
    # The two halves are exactly the two sides of ``_scored``, which is never
    # NULL: its first term is ``kind IS NULL``, so one side is true for every
    # row and never both. The sum is therefore the same number the single
    # statement gave, not an approximation of it. What holds that true is
    # ``tests/test_cowork_only.py::test_waiting_to_be_analysed_is_what_the_next_run_would_pick_up``,
    # which checks this figure against what the next run's ``candidates()`` and
    # ``build_inputs()`` would actually pick up — an answer worked out the long
    # way round rather than a copy of the statement below. The shape itself,
    # two counts and the index-matching wording, is held by
    # ``tests/test_counted_in_sql.py``.
    #
    # Why bother: an ``EXISTS`` underneath an ``OR`` is one PostgreSQL will not
    # convert into a semi-join, so it re-ran the typed-prompt test once per
    # conversation — 637,267 times on the 25,000-person load test. Split out,
    # each half is a plain conjunction and the planner uses the index. Measured
    # on that database, this count went from 5.53 s to 1.51 s.
    _awaiting_stmt = select(
        _awaiting_base.where(_scored, HAS_TYPED_PROMPT).scalar_subquery()
        + _awaiting_base.where(
            not_(_scored),
            or_(ConversationInsight.schedule_id.is_(None), not_(_superseded)),
        ).scalar_subquery()
    )
    # Same guard and the same reasoning as ``analysed`` above: audit enrichment
    # for a conversation that is no longer held is not enrichment of anything
    # this page is counting, and the question is asked as a correlated
    # ``EXISTS``.
    _enriched_stmt = select(func.count()).select_from(ConversationAudit).where(
        select(Conversation.conversation_id)
        .where(Conversation.conversation_id == ConversationAudit.conversation_id)
        .exists()
    )

    # Eleven questions about the same snapshot of the database, and none of
    # them needs another's answer — each is either a plain count/row lookup or
    # a statement built above from model columns alone, with no Python value
    # from an earlier query anywhere in it. Run together, the page waits for
    # the slowest one rather than the sum of all eleven (issue #93).
    #
    # Two of the eleven hand back ORM rows rather than numbers — the settings
    # row and the run history — and those rows outlive the session that loaded
    # them. That is safe here rather than safe by luck: ``shared/models.py``
    # declares no ``relationship`` at all, so there is no attribute on either
    # of them that could try to go back to a closed connection to find its
    # value. :func:`shared.db.gather_reads` says so as a rule for every caller.
    (
        cfg,
        conversations,
        cowork_tasks,
        people,
        earliest_latest,
        analysed,
        awaiting,
        enriched,
        licensed,
        directory,
        runs,
    ) = await gather_reads(
        session,
        lambda s: _get_config(s),
        lambda s: s.scalar(select(func.count()).select_from(Conversation)),
        lambda s: s.scalar(_cowork_stmt),
        lambda s: s.scalar(select(func.count(func.distinct(Conversation.user_id)))),
        lambda s: _earliest_latest_conversation(s),
        lambda s: s.scalar(_analysed_stmt),
        lambda s: s.scalar(_awaiting_stmt),
        lambda s: s.scalar(_enriched_stmt),
        lambda s: s.scalar(select(func.count()).select_from(LicensedUser)),
        lambda s: s.scalar(select(func.count()).select_from(EntraUser)),
        lambda s: _recent_runs(s, now - timedelta(days=30)),
    )
    conversations = conversations or 0
    cowork_tasks = cowork_tasks or 0
    people = people or 0
    earliest, latest = earliest_latest
    analysed = analysed or 0
    awaiting = awaiting or 0
    enriched = enriched or 0
    licensed = licensed or 0
    directory = directory or 0

    latest_by_family: dict[str, JobRun] = {}
    failures_7d = 0
    for r in runs:
        fam = _job_family(r.job_name)
        latest_by_family.setdefault(fam, r)
        started = r.started_at if r.started_at.tzinfo else r.started_at.replace(tzinfo=timezone.utc)
        if JOB_STATUS_STATE.get(r.status) == "failed" and started >= now - timedelta(days=7):
            failures_7d += 1
    jobs = []
    for key, label in _JOB_FAMILIES:
        r = latest_by_family.get(key)
        jobs.append(
            {
                "key": key,
                "label": label,
                "status": JOB_STATUS_STATE.get(r.status, r.status) if r else None,
                "started_at": r.started_at.isoformat() if r and r.started_at else None,
                "finished_at": r.finished_at.isoformat() if r and r.finished_at else None,
            }
        )

    def _set(value: str | None) -> bool:
        return bool((value or "").strip())

    def _group(value: str | None) -> bool:
        # A saved name admits nobody, exactly as an unset group does.
        return object_id(value) is not None

    return {
        "version": APP_VERSION,
        "build_date": BUILD_DATE,
        "build_time": BUILD_TIME,
        "setup": {
            "microsoft_365": bool(
                cfg and cfg.tenant_id and cfg.client_id and cfg.client_secret_encrypted
            ),
            "azure_openai": bool(cfg and cfg.aoai_endpoint and cfg.aoai_key_encrypted),
            "azure_cost": bool(cfg and cfg.azure_subscription_ids),
            "admin_group": _group(cfg.admin_group_id if cfg else None),
            "org_view_group": _group(cfg.org_view_group_id if cfg else None),
            "exec_view_group": _group(cfg.exec_view_group_id if cfg else None),
            "prompt_reader_group": _group(cfg.prompt_reader_group_id if cfg else None),
            # Not _group: here unset means anyone can sign in, and a saved name
            # means nobody can, so it must not read as unset. The second value
            # is what tells the two apart from a group that works.
            "report_access_group": _set(cfg.report_access_group_id if cfg else None),
            "report_access_needs_id": bool(
                cfg
                and _set(cfg.report_access_group_id)
                and not _group(cfg.report_access_group_id)
            ),
            "demo_data": bool(cfg and cfg.demo_persona_user_id),
            "schedule_interval_hours": cfg.schedule_interval_hours if cfg else None,
        },
        "data": {
            "conversations": conversations,
            "cowork_tasks": cowork_tasks,
            "people_with_conversations": people,
            "licensed_users": licensed,
            "directory_users": directory,
            "tasks_analysed": analysed,
            "tasks_awaiting_analysis": awaiting,
            "conversations_enriched": enriched,
            "earliest_conversation": earliest.isoformat() if earliest else None,
            "latest_conversation": latest.isoformat() if latest else None,
        },
        "jobs": jobs,
        "failures_last_7_days": failures_7d,
    }


@router.get("/frustration-status")
async def frustration_status(session: AsyncSession = Depends(get_session)) -> dict:
    """Operational coverage only; administrator rights never grant sentiment access."""
    from api.frustration import operational_status
    return await operational_status(session)
