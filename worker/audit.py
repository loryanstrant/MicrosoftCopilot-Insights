"""Purview audit enrichment for Copilot conversations.

The interaction export (``worker.ingest``) gives each conversation's words; the
audit log gives what it *did* — the tools it called, the model that ran it, the
files it made, the approvals it needed and which agent answered. This module
pulls every ``CopilotInteraction`` audit record, stores it, and rebuilds the
per-conversation tables in :mod:`shared.models` from them.

Every Copilot app is kept (phase 3, issue #18). Until then the search was
narrowed on the server with the keyword ``cowork`` and anything else was
dropped; both are gone, so expect a larger result set per window — the records
are a superset of what was stored before, never a different shape.

Purview audit searches are asynchronous jobs that take minutes and are
throttled, so:

* each read's pages are retained as immutable source evidence; periodic rereads
  preserve changed envelopes, and derived tables rebuild locally;
* windows run one at a time, at most :data:`WINDOW_DAYS` long, and a run
  re-reads :data:`OVERLAP` before its watermark because the audit log can lag
  the activity by many hours.
"""
from __future__ import annotations

import asyncio
import logging
import uuid
from collections import Counter, defaultdict
from collections.abc import Iterable
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta, timezone
from typing import Any, Protocol

from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from shared.chunks import in_chunks
from shared.copilot_apps import agent_fields
from shared.diagnostics import safe_error
from shared.models import (
    AppConfig,
    AuditRecord,
    IngestState,
    JobRun,
    Conversation,
    ConversationApproval,
    ConversationAudit,
    ConversationFile,
    ConversationTool,
    UsageReadStaging,
)
from shared.prompt_only import strip_audit_text
from shared.tools import (
    approval_action,
    approval_outcome,
    classify_tool,
    file_direction,
    file_type,
    model_key,
)
from shared.upsert import bulk_upsert
from worker.ingest import IngestError, SessionFactory, build_graph_client, load_app_config
from worker.transforms import parse_datetime
from worker.replay import ReplayPlan

logger = logging.getLogger("worker.audit")

WATERMARK_KEY = "audit:tenant"
WINDOW_DAYS = 30
# Purview retains standard audit records for 180 days.
RETENTION_DAYS = 180
# The audit log can trail the activity by many hours; re-reading a day before
# the watermark costs one wider search and never a duplicate.
OVERLAP = timedelta(hours=24)
POLL_SECONDS = 20.0
MAX_WAIT = timedelta(minutes=30)

# Resource types in AccessedResources that are not files.
_NON_FILE_TYPES = {"browser", "websearchquery"}


class AuditLike(Protocol):
    async def create_audit_query(
        self, start: datetime, end: datetime, *, display_name: str, keyword: str | None = ...
    ) -> str: ...
    async def get_audit_query_status(self, query_id: str) -> str: ...
    def iter_audit_records(self, query_id: str): ...
    async def aclose(self) -> None: ...


# --- pure transforms ----------------------------------------------------
def _clean(value: Any) -> Any:
    """Drop ``@odata.type`` annotations, recursively."""
    if isinstance(value, dict):
        return {k: _clean(v) for k, v in value.items() if "@odata" not in k}
    if isinstance(value, list):
        return [_clean(v) for v in value]
    return value


def transform_audit_record(record: dict[str, Any]) -> dict[str, Any] | None:
    """A Graph ``auditLogRecord`` → an ``audit_records`` row, or ``None``.

    Every Copilot app is kept; only a record with no identifier at all is
    dropped. Which app and which agent it came from are stored on the row
    (``app_host``, ``app_identity``, ``agent_name``), so a page that wants one
    app asks in SQL rather than having collection throw the rest away.
    """
    audit = record.get("auditData") or {}
    ced = _clean(audit.get("CopilotEventData") or {})
    record_id = audit.get("Id") or record.get("id")
    if not record_id:
        return None
    return {
        "record_id": str(record_id),
        "tenant_id": audit.get("OrganizationId"),
        "raw_payload": record,
        "conversation_id": ced.get("ThreadId"),
        "user_id": audit.get("UserKey") or record.get("userId"),
        "user_principal_name": record.get("userPrincipalName") or audit.get("UserId"),
        "created_at": parse_datetime(audit.get("CreationTime") or record.get("createdDateTime")),
        **agent_fields(record),
        "event": ced,
    }


def summarise_audit(conversation_id: str, events: list[dict[str, Any]]) -> dict[str, Any]:
    """Build the per-conversation enrichment rows from the conversation's audit events.

    Returns ``{"audit": {...}, "tools": [...], "files": [...], "approvals": [...]}``.
    Pure, so it is tested directly.
    """
    tools: dict[str, dict[str, Any]] = {}
    files: dict[str, dict[str, Any]] = {}
    approvals: dict[str, Counter] = defaultdict(Counter)
    models: Counter = Counter()
    tool_calls = 0

    for ev in events:
        for plugin in ev.get("AISystemPlugin") or []:
            raw = plugin.get("Name") or plugin.get("Id") or ""
            if not raw:
                continue
            t = classify_tool(raw)
            tool_calls += 0 if t.hidden else 1
            row = tools.setdefault(
                t.key,
                {
                    "conversation_id": conversation_id,
                    "tool_key": t.key,
                    "raw_name": raw,
                    "tool_group": t.group,
                    "label": t.label,
                    "plugin_id": t.plugin_id,
                    "hidden": t.hidden,
                    "uses": 0,
                },
            )
            row["uses"] += 1
        for m in ev.get("ModelTransparencyDetails") or []:
            key = model_key(m.get("ModelName"))
            if key:
                models[key] += 1
        for res in ev.get("AccessedResources") or []:
            rtype = (res.get("Type") or "").strip()
            outcome = approval_outcome(rtype)
            if outcome:
                action = approval_action(res.get("Name"))
                approvals[action][outcome] += 1
                continue
            if rtype.lower() in _NON_FILE_TYPES:
                continue
            name = res.get("Name") or res.get("Id")
            if not name:
                continue
            files.setdefault(
                name,
                {
                    "conversation_id": conversation_id,
                    "name": name,
                    "direction": file_direction(name),
                    "file_type": file_type(name, rtype),
                },
            )

    visible = [t for t in tools.values() if not t["hidden"]]
    groups = {t["tool_group"] for t in tools.values()}
    approval_rows = [
        {
            "conversation_id": conversation_id,
            "action": action,
            "requested": c["requested"],
            "granted_once": c["granted_once"],
            "granted_always": c["granted_always"],
            "reused_grant": c["reused_grant"],
            "preempted": c["preempted"],
            "denied": c["denied"],
        }
        for action, c in approvals.items()
    ]
    ranked = [k for k, _ in models.most_common()]
    return {
        "audit": {
            "conversation_id": conversation_id,
            "records": len(events),
            "models": ranked,
            "primary_model": ranked[0] if ranked else None,
            "tool_calls": tool_calls,
            "distinct_tools": len(visible),
            "files_created": sum(1 for f in files.values() if f["direction"] == "created"),
            "files_read": sum(1 for f in files.values() if f["direction"] != "created"),
            "approvals_requested": sum(a["requested"] for a in approval_rows),
            "approvals_reused": sum(a["reused_grant"] for a in approval_rows),
            "used_skills": "Skills" in groups,
            "used_subagents": any(
                t["tool_group"] == "Sub-agents" and not t["hidden"] for t in tools.values()
            ),
            # The schedule tool appears as mcp__host__SetupScheduledPrompt or
            # under its own server; older conversations show only its approval.
            "set_up_schedule": any(
                t["tool_key"].endswith("/setupscheduledprompt") for t in tools.values()
            ) or any(a.startswith("scheduled_prompt/") for a in approvals),
        },
        "tools": list(tools.values()),
        "files": list(files.values()),
        "approvals": approval_rows,
    }


# --- derived tables -------------------------------------------------------
_AUDIT_KEYS = [
    "records", "models", "primary_model", "tool_calls", "distinct_tools",
    "files_created", "files_read", "approvals_requested", "approvals_reused",
    "used_skills", "used_subagents", "set_up_schedule",
]


async def rebuild_conversation_audit(session: AsyncSession, conversation_ids: Iterable[str]) -> int:
    """Recompute enrichment for each conversation from its stored audit records."""
    ids = sorted({t for t in conversation_ids if t})
    for i in range(0, len(ids), 500):
        chunk = ids[i : i + 500]
        rows = (
            await session.execute(
                select(AuditRecord.conversation_id, AuditRecord.event)
                .where(AuditRecord.conversation_id.in_(chunk))
                .order_by(AuditRecord.created_at)
            )
        ).all()
        events: dict[str, list[dict[str, Any]]] = defaultdict(list)
        for conversation_id, event in rows:
            events[conversation_id].append(event or {})
        for model in (ConversationTool, ConversationFile, ConversationApproval):
            await session.execute(delete(model).where(model.conversation_id.in_(chunk)))
        built = [summarise_audit(tid, evs) for tid, evs in events.items()]
        await bulk_upsert(
            session, ConversationAudit, [b["audit"] for b in built],
            index_elements=["conversation_id"], update_keys=_AUDIT_KEYS,
        )
        await bulk_upsert(
            session, ConversationTool, [r for b in built for r in b["tools"]],
            index_elements=["conversation_id", "tool_key"], update_keys=[],
        )
        await bulk_upsert(
            session, ConversationFile, [r for b in built for r in b["files"]],
            index_elements=["conversation_id", "name"], update_keys=[],
        )
        await bulk_upsert(
            session, ConversationApproval, [r for b in built for r in b["approvals"]],
            index_elements=["conversation_id", "action"], update_keys=[],
        )
    return len(ids)


# --- collection -------------------------------------------------------------
@dataclass
class AuditProgress:
    status: str = "idle"  # idle | running | completed | failed
    windows_total: int = 0
    windows_done: int = 0
    current_window: str | None = None
    query_status: str | None = None
    scanned: int = 0
    records_stored: int = 0
    conversations_enriched: int = 0
    started_at: str | None = None
    updated_at: str | None = None
    detail: str | None = None


_progress = AuditProgress()


def get_progress() -> dict[str, Any]:
    return asdict(_progress)


def is_running() -> bool:
    return _progress.status == "running"


def windows(start: datetime, end: datetime, days: int = WINDOW_DAYS) -> list[tuple[datetime, datetime]]:
    out: list[tuple[datetime, datetime]] = []
    cur = start
    while cur < end:
        nxt = min(cur + timedelta(days=days), end)
        out.append((cur, nxt))
        cur = nxt
    return out


def _aware(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def _retry_bounds(detail: Any, fallback_end: datetime) -> tuple[datetime | None, datetime]:
    detail = detail if isinstance(detail, dict) else {}
    try:
        raw_start, raw_end = detail.get("retry_since"), detail.get("retry_until")
        start = _aware(parse_datetime(raw_start)) if isinstance(raw_start, str) else None
        end = (_aware(parse_datetime(raw_end)) if isinstance(raw_end, str) else None) or fallback_end
    except (TypeError, ValueError):
        return None, fallback_end
    return start, max(start, end) if start else end


def _remaining_retry(previous: IngestState | None, start: datetime, end: datetime,
                     now: datetime) -> dict | None:
    lower, upper = _retry_bounds(previous.detail if previous else None, now)
    if lower is None or upper <= now - timedelta(days=RETENTION_DAYS):
        return None
    lower = max(lower, now - timedelta(days=RETENTION_DAYS))
    if start <= lower < end:
        if end >= upper:
            return None
        lower = end
    return {"retry_since": lower.isoformat(), "retry_until": upper.isoformat()}


async def _normal_since(session: AsyncSession, now: datetime) -> datetime:
    """Where an incremental run starts.

    From the watermark less the overlap; on the very first run, from the
    oldest conversation collected so far (so enrichment covers what the backfill
    already loaded), never further back than Purview keeps records.
    """
    floor = now - timedelta(days=RETENTION_DAYS)
    wm = _aware(
        await session.scalar(
            select(IngestState.watermark).where(IngestState.key == WATERMARK_KEY)
        )
    )
    detail = await session.scalar(select(IngestState.detail).where(IngestState.key == WATERMARK_KEY))
    retry, retry_end = _retry_bounds(detail, now)
    if retry_end <= floor:
        retry = None
    if wm is not None:
        start = max(wm - OVERLAP, floor)
    else:
        oldest = _aware(await session.scalar(select(func.min(Conversation.started_at))))
        start = max(oldest - timedelta(hours=1), floor) if oldest else now - timedelta(days=1)
    return max(min(start, retry) if retry else start, floor)



async def _catchup_plan(session: AsyncSession, now: datetime, tenant_id: str) -> "ReplayPlan":
    from worker.replay import load_plans
    start = await _normal_since(session, now)
    return (await load_plans(session, "audit", tenant_id, {"": start}, now))[""]


async def default_since(session: AsyncSession, now: datetime, *, tenant_id: str | None = None) -> datetime:
    """Normal unread bounds widened by the durable daily/weekly catch-up clock."""
    if tenant_id is None:
        cfg = await session.get(AppConfig, 1)
        tenant_id = cfg.tenant_id if cfg else ""
    return (await _catchup_plan(session, now, tenant_id or "")).since


async def _wait(graph: AuditLike, query_id: str, sleep=asyncio.sleep) -> None:
    deadline = datetime.now(timezone.utc) + MAX_WAIT
    while True:
        status = await graph.get_audit_query_status(query_id)
        _progress.query_status = status
        _progress.updated_at = datetime.now(timezone.utc).isoformat()
        if status == "succeeded":
            return
        if status in ("failed", "cancelled"):
            raise IngestError(f"The Purview audit search {status}.")
        if datetime.now(timezone.utc) > deadline:
            raise IngestError("The Purview audit search did not finish within 30 minutes.")
        await sleep(POLL_SECONDS)


async def run_audit(
    session_factory: SessionFactory,
    *,
    graph: AuditLike | None = None,
    config: AppConfig | None = None,
    since: datetime | None = None,
    until: datetime | None = None,
    job_name: str = "audit",
    now: datetime | None = None,
    sleep=asyncio.sleep,
) -> dict[str, Any]:
    """Search the audit log for Copilot records and enrich the matching conversations."""
    now = now or datetime.now(timezone.utc)
    owns_graph = False
    tenant_id = config.tenant_id if config is not None else ""
    read_id = None
    _progress.status = "running"
    _progress.windows_done = 0
    _progress.scanned = 0
    _progress.records_stored = 0
    _progress.conversations_enriched = 0
    _progress.query_status = None
    _progress.detail = None
    _progress.started_at = now.isoformat()
    _progress.updated_at = now.isoformat()

    async with session_factory() as session:
        job: JobRun | None = None
        job_id: int | None = None
        stats: dict[str, Any] = {}
        try:
            if config is None:
                config = await load_app_config(session)
                if config is None or not config.tenant_id:
                    raise IngestError("Graph is not configured yet.")
            tenant_id = config.tenant_id or ""
            if graph is None:
                graph = build_graph_client(config)  # type: ignore[assignment]
                owns_graph = True

            periodic = since is None and (until is None or until == now)
            replay_plan = await _catchup_plan(session, now, tenant_id) if periodic else None
            until = until or now
            start = since if since is not None else (replay_plan.since if replay_plan else await _normal_since(session, now))
            start = max(start, now - timedelta(days=RETENTION_DAYS))
            spans = windows(start, until)
            _progress.windows_total = len(spans)

            job = JobRun(job_name=job_name, status="running")
            session.add(job)
            await session.commit()

            job_id = job.id
            touched: set[str] = set()
            # Audit fields removed as text, by field name. Names and counts
            # only — the value is what is not being kept.
            text_fields: Counter = Counter()
            for w_start, w_end in spans:
                _progress.current_window = f"{w_start.date()} → {w_end.date()}"
                # No keyword: the record type filter is the whole filter, so
                # every Copilot app's records come back (phase 3, issue #18).
                query_id = await graph.create_audit_query(
                    w_start, w_end,
                    display_name=f"copilot-insights-{w_start:%Y%m%d}-{w_end:%Y%m%d}",
                )
                await _wait(graph, query_id, sleep)
                from worker.usage_reconcile import lock_usage, record_read, store_source_records
                read_id = str(uuid.uuid4())
                batch = []
                staged_count = 0

                async def stage_batch():
                    nonlocal staged_count
                    async with session_factory() as stage:
                        stage.add_all(UsageReadStaging(read_id=read_id, ordinal=staged_count + i, payload=raw)
                                      for i, raw in enumerate(batch))
                        await stage.commit()
                    staged_count += len(batch)
                    batch.clear()

                # Network pagination never holds the publication lock or a
                # source-data transaction. Batches are durable but unpublished.
                async for record in graph.iter_audit_records(query_id):
                    _progress.scanned += 1
                    # Minimised here, before anything durable holds it: staging
                    # is a real table, so an audit record carrying interaction
                    # wording must not reach it even between a read and its
                    # publication (``docs/specs/prompts-only-retention.md``).
                    # ``store_source_records`` applies the same rule, which
                    # covers replay and import; this is the collector's end of
                    # it. Field names and counts are reported, values are not.
                    minimised, removed = strip_audit_text(record)
                    text_fields.update(removed)
                    batch.append(minimised)
                    if len(batch) >= 250:
                        await stage_batch()
                if batch:
                    await stage_batch()
                await lock_usage(session)
                window_conversations: set[str] = set()
                window_count = 0
                stream = await session.stream_scalars(select(UsageReadStaging).where(
                    UsageReadStaging.read_id == read_id).order_by(UsageReadStaging.ordinal))
                async for staged in stream.partitions(250):
                    originals = [r.payload for r in staged]
                    await store_source_records(session, "audit", originals, tenant_id=tenant_id, observed_at=now)
                    rows = [row for raw in originals if (row := transform_audit_record(raw))]
                    await bulk_upsert(session, AuditRecord, rows, index_elements=["record_id"],
                        update_keys=["conversation_id", "user_id", "user_principal_name", "created_at",
                                     "app_identity", "agent_name", "agent_id", "agent_version", "app_host", "event",
                                     "tenant_id", "raw_payload"])
                    window_count += len(rows)
                    window_conversations.update(r["conversation_id"] for r in rows if r["conversation_id"]
                        and (not r["tenant_id"] or r["tenant_id"] == tenant_id))
                await rebuild_conversation_audit(session, window_conversations)
                touched |= window_conversations
                await record_read(session, tenant_id=tenant_id, source="audit",
                    started_at=w_start, ended_at=w_end, fetched_at=now, records=window_count)
                await session.execute(delete(UsageReadStaging).where(UsageReadStaging.read_id == read_id))
                # Explicit historic reads cannot rewind a newer scheduled checkpoint.
                previous = await session.get(IngestState, WATERMARK_KEY, populate_existing=True)
                checkpoint = max(w_end, _aware(previous.watermark)) if previous and previous.watermark else w_end
                retry_detail = _remaining_retry(previous, w_start, w_end, now)
                if replay_plan is not None and w_end == now:
                    from worker.replay import remember_success
                    await remember_success(session, replay_plan, now)
                # Publish the successful window, its checkpoint and replay clock together.
                await bulk_upsert(
                    session, IngestState,
                    [{"key": WATERMARK_KEY, "watermark": checkpoint, "last_status": "ok", "last_run_at": now, "detail": retry_detail}],
                    index_elements=["key"],
                    update_keys=["watermark", "last_status", "last_run_at", "detail"],
                )
                await session.commit()
                _progress.windows_done += 1
                _progress.records_stored += window_count
                _progress.conversations_enriched = len(touched)
                logger.info(
                    "Audit window %s: %d records", _progress.current_window, window_count
                )

            matched = 0
            # ``touched`` is every conversation named by any window's records,
            # and a first run covers Purview's whole retention period — far more
            # ids than one statement may carry a parameter for. Counted a chunk
            # at a time and added up, which is the same number.
            for chunk in in_chunks(touched):
                matched += await session.scalar(
                    select(func.count()).select_from(Conversation).where(
                        Conversation.conversation_id.in_(chunk)
                    )
                ) or 0
            stats = {
                "windows": len(spans),
                "scanned": _progress.scanned,
                "audit_records": _progress.records_stored,
                "conversations": len(touched),
                # Records whose conversation has not been collected (yet): usually a
                # person who is not, or no longer, Copilot-licensed.
                "unmatched_conversations": len(touched) - int(matched),
                "from": start.date().isoformat(),
                "to": until.date().isoformat(),
                # Usually empty. A name appearing here means this tenant's
                # audit records carry text where the product expected metadata,
                # and it was removed rather than stored.
                "text_fields_removed": dict(sorted(text_fields.items())),
            }
            # Approvals and files feed the wastage analysis, so re-run it.
            from worker.derive import derive_quietly

            stats["analysis"] = await derive_quietly(session_factory, logger=logger)
            job.status = "success"
            job.finished_at = datetime.now(timezone.utc)
            job.stats = stats
            await session.commit()
            _progress.status = "completed"
            _progress.updated_at = job.finished_at.isoformat()
            logger.info("Audit enrichment '%s' complete: %s", job_name, stats)
            return stats
        except Exception as exc:  # noqa: BLE001 - persisted for observability
            _progress.status = "failed"
            # Our own sentence where it is ours, a label for everything else.
            # Every ``IngestError`` raised in this module is a literal about the
            # configuration or about the state the Purview search reported, so
            # it is safe to show as written. The handler is broad, though, and
            # this module reads Graph and Purview directly: their refusals come
            # back quoting the request, and a database error's representation
            # carries the statement's bound parameters, which on this path are
            # people's own wording (``docs/specs/prompts-only-retention.md``).
            # Both the progress line and the run's statistics are read back on
            # screen, so both get the reduced form.
            reason = str(exc) if isinstance(exc, IngestError) else safe_error(exc)
            _progress.detail = reason
            _progress.updated_at = datetime.now(timezone.utc).isoformat()
            stats["error"] = reason
            await session.rollback()
            if "w_start" in locals() and config is not None:
                from worker.usage_reconcile import lock_usage, record_read
                await lock_usage(session)
                previous = await session.get(IngestState, WATERMARK_KEY, populate_existing=True)
                old_start, old_end = _retry_bounds(previous.detail if previous else None, now)
                retry_start = min(w_start, old_start) if old_start else w_start
                retry_end = max(until, old_end) if old_start else until
                await record_read(session, tenant_id=tenant_id, source="audit",
                    started_at=w_start, ended_at=w_end, fetched_at=now, status="failed")
                await bulk_upsert(session, IngestState, [{
                    "key": WATERMARK_KEY, "last_status": "failed", "last_run_at": now,
                    "detail": {"retry_since": retry_start.isoformat(), "retry_until": retry_end.isoformat()},
                }], index_elements=["key"], update_keys=["last_status", "last_run_at", "detail"])
                await session.commit()
            if job is not None:
                await session.rollback()
                job = await session.get(JobRun, job_id)
                if job is not None:
                    job.status = "failed"
                    job.finished_at = datetime.now(timezone.utc)
                    job.stats = stats
                    await session.commit()
            # The label, not a traceback: a traceback would put back exactly the
            # wording the lines above withhold. Given up deliberately, and the
            # cost is ours — a bug in this handler is harder to place from the
            # log alone, so the window and the job name are kept to say which
            # run it was.
            logger.error("Audit enrichment '%s' failed: %s", job_name, reason)
            raise
        finally:
            if _progress.status == "running":
                _progress.status = "failed"
                _progress.detail = "The audit run was interrupted before it finished."
            # Cancellation can bypass the Exception handler while a local
            # publication transaction still owns staging-row locks. Release this
            # collector-owned transaction before a fresh cleanup session writes.
            if session.in_transaction():
                await session.rollback()
            if read_id is not None:
                async with session_factory() as cleanup:
                    await cleanup.execute(delete(UsageReadStaging).where(UsageReadStaging.read_id == read_id))
                    await cleanup.commit()
            if owns_graph and graph is not None:
                await graph.aclose()
