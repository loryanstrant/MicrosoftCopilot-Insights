"""Collection engine.

Ties the Graph client and pure transforms to the database. A single async
process fans out over Copilot-licensed users with bounded concurrency, pulls
their Copilot interactions from **every** Copilot app, upserts messages
idempotently, rebuilds the conversations they belong to, keeps per-user
watermarks in ``ingest_state``, and records every run in ``job_runs``.

Nothing is filtered by app (phase 3, issue #18). An app class this product has
never seen is stored under its own name rather than dropped: losing a new
Copilot app's conversations silently is worse than an unfamiliar label.
"""
from __future__ import annotations

import asyncio
import logging
import re
from collections.abc import Callable
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta, timezone
from itertools import batched
from typing import Any, Protocol

from sqlalchemy import delete, func, select, tuple_
from sqlalchemy.ext.asyncio import AsyncSession

from shared.collection_coverage import record_spans, utc
from shared.config import settings
from shared.crypto import decrypt
from shared.demo_access import keep_local_admin_view
from shared.diagnostics import safe_error
from shared.models import (
    AppConfig,
    EntraUser,
    IngestState,
    JobRun,
    LicenseCount,
    LicenseAssignment,
    LicenseSnapshot,
    LicensedUser,
    Message,
    Conversation,
)
from shared.prompt_only import (
    PromptOnlyViolation,
    is_prompt_envelope,
    retained_envelope,
)
from shared.upsert import bulk_upsert
from worker.graph import GraphAuth, GraphClient, GraphError
from worker.licensing import (
    copilot_granting_skus,
    describe_granting_skus,
    has_copilot_license,
)
from worker.conversations import rebuild_conversations
from worker.transforms import (
    is_included_entra_user,
    transform_entra_user,
    transform_message,
    transform_subscribed_sku,
)

logger = logging.getLogger("worker.ingest")

# Look-back window applied the first time a scheduled/incremental run sees a
# user before any watermark exists. The durable catch-up planner widens this
# to the approved thirty-day baseline when no replay proof exists yet.
_INITIAL_INGEST_HOURS = 24

# Each incremental run re-reads this much before the stored watermark. Graph's
# interaction history is not instantly consistent, and a conversation keeps
# posting for minutes after it starts, so a run that stops exactly at the last
# watermark can miss a message that landed late. Upserts are idempotent, so the
# overlap costs a few repeat reads and never a duplicate.
OVERLAP = timedelta(hours=2)

# Per-user watermark key prefix. Was ``cowork:`` while collection was Cowork
# only; migration 0014 renames the stored keys, so a running deployment keeps
# its position rather than re-reading from scratch.
WATERMARK_PREFIX = "copilot:"

# In-flight user-day budget: wider catch-up windows use smaller account batches.
# A fetched window is memory until stored, so a month reread must not retain a
# whole month's data for the same 500 people as an ordinary short read.
_WRITE_CHUNK = 500

MESSAGE_UPDATE_KEYS = [
    "user_id",
    "tenant_id",
    "kind",
    "created_at",
    "text",
    "text_length",
    "word_count",
    "from_app_id",
    "attachment_count",
    "locale",
    "app_class",
    "conversation_type",
    "prompt_origin",
    "raw_json",
]
_ENTRA_UPDATE_KEYS = [
    "upn",
    "email",
    "display_name",
    "job_title",
    "company_name",
    "department",
    "office_location",
    "country",
    "manager_id",
    "account_enabled",
    "user_type",
    "has_copilot_license",
    *[f"extension_attribute_{i}" for i in range(1, 16)],
]

SessionFactory = Callable[[], AsyncSession]


class IngestError(RuntimeError):
    """Raised when ingestion cannot run (e.g. Graph not configured)."""


class GraphLike(Protocol):
    """Subset of :class:`~worker.graph.GraphClient` the engine depends on."""

    def iter_licensed_users(self, sku_ids: list[str]): ...
    def get_subscribed_skus(self): ...
    def iter_directory_users(self): ...
    def iter_enterprise_interactions(
        self,
        user_id: str,
        since: datetime,
        until: datetime,
        *,
        page_size: int = ...,
    ): ...
    async def aclose(self) -> None: ...


# --- configuration & client --------------------------------------------
async def load_app_config(session: AsyncSession) -> AppConfig | None:
    """Return the single admin-config row, or ``None`` if not yet saved."""
    return await session.get(AppConfig, 1)


def build_graph_client(config: AppConfig) -> GraphClient:
    """Construct a Graph client from stored (encrypted) credentials."""
    if not (config.tenant_id and config.client_id and config.client_secret_encrypted):
        raise IngestError("Graph credentials are not fully configured.")
    secret = decrypt(config.client_secret_encrypted)
    auth = GraphAuth(config.tenant_id, config.client_id, secret)
    return GraphClient(auth, concurrency=settings.ingest_concurrency)


# --- individual sync steps ---------------------------------------------
async def resolve_granting_skus(graph: GraphLike, config: AppConfig) -> set[str]:
    """Which of the tenant's SKUs grant Copilot.

    Asks the tenant rather than matching a hard-coded list, so E7 and any
    future Copilot-bearing SKU are covered without a code change. The stored
    ``copilot_sku_ids`` is honoured as a manual override when set.
    """
    skus = await graph.get_subscribed_skus()
    return copilot_granting_skus(skus, override=list(config.copilot_sku_ids or []))


async def sync_licensed_users(
    session: AsyncSession,
    graph: GraphLike,
    config: AppConfig,
    granting_skus: set[str] | None = None,
    *,
    roster: dict[str, str | None] | None = None,
) -> int:
    """Refresh the ``licensed_users`` snapshot from Graph."""
    if granting_skus is None:
        granting_skus = await resolve_granting_skus(graph, config)
    if not granting_skus:
        # No Copilot-bearing subscription in this tenant. Clearing the snapshot
        # is the honest answer: leaving yesterday's rows would report licences
        # that no longer exist, and asking Graph for "users holding nothing"
        # would ask for the whole directory.
        await session.execute(delete(LicensedUser))
        return 0
    rows: list[dict[str, Any]] = []
    async for user in graph.iter_licensed_users(sorted(granting_skus)):
        if not user.get("id") or not isinstance(user.get("assignedLicenses"), list):
            raise IngestError("Incomplete licence assignment record.")
        # The Graph filter matches the SKU; it cannot express "and the Copilot
        # plan is not disabled for this person", so that is checked here.
        if not has_copilot_license(user, granting_skus):
            continue
        uid = user.get("id")
        if uid:
            rows.append({"user_id": uid})
            if roster is not None:
                roster[uid] = None
    await session.execute(delete(LicensedUser))
    await bulk_upsert(
        session, LicensedUser, rows, index_elements=["user_id"], update_keys=[]
    )
    return len(rows)


async def sync_license_counts(
    session: AsyncSession,
    graph: GraphLike,
    config: AppConfig,
    now: datetime,
    granting_skus: set[str] | None = None,
) -> int:
    """Record today's Copilot license totals (idempotent per day).

    More than one SKU can grant Copilot, so this writes a row per granting
    subscription and callers must aggregate rather than assume a single row.
    """
    today = now.date()
    skus = await graph.get_subscribed_skus()
    target = (
        granting_skus
        if granting_skus is not None
        else copilot_granting_skus(skus, override=list(config.copilot_sku_ids or []))
    )
    await session.execute(
        delete(LicenseCount).where(LicenseCount.recorded_date == today)
    )
    count = 0
    for sku in skus:
        if sku.get("skuId") in target:
            session.add(LicenseCount(**transform_subscribed_sku(sku, today)))
            count += 1
    return count


async def _load_watermarks(session: AsyncSession) -> dict[str, datetime]:
    result = await session.execute(
        select(IngestState.key, IngestState.watermark).where(
            IngestState.key.like(f"{WATERMARK_PREFIX}%")
        )
    )
    # SQLite hands back naive datetimes; treat them as the UTC they were stored as.
    return {
        key: wm if wm.tzinfo else wm.replace(tzinfo=timezone.utc)
        for key, wm in result.all()
        if wm is not None
    }


class FetchedMessages(list):
    """Content rows plus the original envelopes of the prompts among them.

    Envelopes are filtered to ``userPrompt`` before they are collected here, so
    a reply is never held in a batch that is on its way to being persisted
    (``docs/specs/prompts-only-retention.md``). An interaction type this product
    has not seen is treated as not-a-prompt and its envelope is not kept: that
    is deliberately the opposite of the app-class rule above, because an
    unfamiliar app label is harmless and unfamiliar stored wording is not.
    """

    def __init__(self, user_id: str):
        super().__init__()
        self.user_id = user_id
        self.tenant_id: str | None = None
        self.source_records: list[dict[str, Any]] = []


async def fetch_messages(
    graph: GraphLike, user_id: str, since: datetime, until: datetime
) -> tuple[list[dict[str, Any]], bool]:
    """Return one user's prompts and whether the source returned no records.

    ``empty`` is about the **read**, not about the prompts: a window in which
    Graph returned only replies was still answered, and reporting it as an empty
    read would make a working collection look like a broken one.
    """
    rows = FetchedMessages(user_id)
    empty = True
    async for raw in graph.iter_enterprise_interactions(user_id, since, until):
        empty = False
        if is_prompt_envelope(raw):
            rows.source_records.append(retained_envelope(raw))
        row = transform_message(raw, user_id)
        if row:
            rows.append(row)
    return rows, empty


async def store_messages(session: AsyncSession, rows: list[dict[str, Any]]) -> dict[str, int]:
    """Upsert prompt rows and rebuild every conversation they touch.

    The **write guard**: every row has to be a prompt, and a batch containing
    anything else is refused outright rather than filtered down to the prompts
    in it (``docs/specs/prompts-only-retention.md``). A caller handing this a
    reply has a bug, and quietly storing the rest of its batch would hide that
    bug behind a successful-looking collection. The database's own
    ``CHECK (kind = 'prompt')`` says the same thing one layer down, for the
    paths that never come through here.
    """
    from worker.usage_reconcile import lock_usage, store_source_records

    dropped = sum(1 for r in rows if not r)
    if dropped:
        # ``transform_message`` answers ``None`` for an interaction it will not
        # store, and the collector above filters those out before storing. A
        # batch still carrying them is a caller that did not, so name that
        # instead of failing on an attribute several lines further down.
        raise PromptOnlyViolation(
            f"{len(rows)} rows offered, {dropped} of them discarded by the "
            "transformer; filter those out before storing."
        )

    kinds = sorted({str(r.get("kind")) for r in rows if r.get("kind") != "prompt"})
    if kinds:
        # Kinds and counts only — never a row, an id or any text.
        raise PromptOnlyViolation(
            f"{len(rows)} rows offered with non-prompt kinds {kinds}; "
            "this product stores prompts only."
        )

    await lock_usage(session)
    cfg = await session.get(AppConfig, 1)
    tenant = getattr(rows, "tenant_id", None) or (cfg.tenant_id if cfg else None)
    originals = getattr(rows, "source_records", None)
    if tenant and originals is not None:
        await store_source_records(session, "history", originals, tenant_id=tenant,
                                   account_id=rows.user_id)
    elif tenant:
        for row in rows:
            if row.get("raw_json"):
                await store_source_records(session, "history", [row["raw_json"]],
                                           tenant_id=tenant, account_id=row["user_id"])
    if not rows:
        return {"messages": 0, "prompts": 0, "conversations": 0}
    # Legacy content keys omit the account. Never let a colliding owner replace
    # another person's content/access; the independent evidence retains both.
    existing = {}
    for start in range(0, len(rows), 250):
        keys = [(r["conversation_id"], r["message_id"]) for r in rows[start:start + 250]]
        existing.update({(thread, mid): (uid, tid) for thread, mid, uid, tid in (await session.execute(
            select(Message.conversation_id, Message.message_id, Message.user_id, Message.tenant_id).where(
                tuple_(Message.conversation_id, Message.message_id).in_(keys)))).all()})
    # Conversation's legacy key also omits account/tenant. Refuse a whole
    # conflicting thread, even when its message IDs differ, or a rollup could
    # transfer ownership and expose an earlier account's words.
    thread_owners = {}
    threads = sorted({r["conversation_id"] for r in rows})
    for start in range(0, len(threads), 250):
        chunk = threads[start:start + 250]
        for thread, owner in (await session.execute(select(Conversation.conversation_id, Conversation.user_id)
                                                    .where(Conversation.conversation_id.in_(chunk)))).all():
            thread_owners[thread] = owner
        for thread, owner, content_tenant in (await session.execute(select(Message.conversation_id, Message.user_id, Message.tenant_id)
                .where(Message.conversation_id.in_(chunk)).distinct())).all():
            if thread in thread_owners and thread_owners[thread] != owner:
                thread_owners[thread] = None
            else:
                thread_owners[thread] = owner
            if content_tenant is not None and content_tenant != tenant:
                thread_owners[thread] = None
    safe_rows = []
    for row in rows:
        key = (row["conversation_id"], row["message_id"])
        thread_owner = thread_owners.setdefault(row["conversation_id"], row["user_id"])
        row = {**row, "tenant_id": tenant}
        owner, content_tenant = existing.setdefault(key, (row["user_id"], tenant))
        if thread_owner == row["user_id"] and owner == row["user_id"] and (content_tenant is None or content_tenant == tenant):
            safe_rows.append(row)
    rows = safe_rows
    messages = await bulk_upsert(
        session,
        Message,
        rows,
        index_elements=["conversation_id", "message_id"],
        update_keys=MESSAGE_UPDATE_KEYS,
    )
    conversations = await rebuild_conversations(session, {r["conversation_id"] for r in rows})
    return {
        "messages": messages,
        # Every stored message is a prompt, so the two counts are the same
        # number. Both are still reported: callers and the Run history screen
        # read "prompts", and a missing key would read as nothing collected.
        "prompts": len(rows),
        "conversations": conversations,
    }


async def sync_interactions(
    session: AsyncSession, graph: GraphLike, config: AppConfig, now: datetime
) -> dict[str, Any]:
    """Incrementally pull every Copilot app's messages for every licensed user.

    Fetches run with bounded concurrency; each user resumes from its stored
    watermark less :data:`OVERLAP`, widened by durable daily seven-day and
    weekly thirty-day catch-up plans. First sight establishes the month baseline.
    Deeper history remains the dedicated backfill's job. Per-person
    Graph failures leave that person's checkpoint and coverage unchanged while
    the rest are stored. Even a failed first read keeps its original retry start.
    """
    user_ids = [
        uid for (uid,) in (await session.execute(select(LicensedUser.user_id))).all()
    ]
    watermarks = await _load_watermarks(session)
    default_since = now - timedelta(hours=_INITIAL_INGEST_HOURS)
    retry_starts: dict[str, datetime] = {}
    for key, detail in (await session.execute(select(IngestState.key, IngestState.detail).where(
        IngestState.key.like(f"{WATERMARK_PREFIX}%"), IngestState.last_status == "failed"
    ))).all():
        try:
            start = datetime.fromisoformat((detail or {})["retry_since"])
            retry_starts[key] = start if start.tzinfo else start.replace(tzinfo=timezone.utc)
        except (KeyError, TypeError, ValueError):
            continue
    sem = asyncio.Semaphore(settings.ingest_concurrency)

    def normal_since_for(uid: str) -> datetime:
        key = f"{WATERMARK_PREFIX}{uid}"
        wm = watermarks.get(key)
        since = (wm - OVERLAP) if wm else default_since
        return min(since, retry_starts.get(key, since))

    from worker.replay import aware, fetch_batches, load_plans, remember_success
    plans = await load_plans(session, "history", config.tenant_id or "",
                             {uid: normal_since_for(uid) for uid in user_ids}, now)

    def since_for(uid: str) -> datetime:
        return plans[uid].since

    async def fetch(uid: str) -> tuple[str, list[dict[str, Any]]]:
        async with sem:
            rows, _ = await fetch_messages(graph, uid, since_for(uid), now)
            if isinstance(rows, FetchedMessages):
                rows.tenant_id = config.tenant_id
            return uid, rows

    totals: dict[str, Any] = {
        "users": len(user_ids), "users_succeeded": 0, "users_failed": 0,
        "messages": 0, "prompts": 0, "conversations": 0, "errors": [],
    }
    # **Fetched in chunks and written as each chunk lands**, rather than
    # gathering the whole tenant and then writing it. One gather over every
    # licensed user holds every person's messages in memory until the last
    # person's fetch returns — and a prompt row carries the whole Graph
    # envelope in ``raw_json``, so on a large tenant that is the single
    # biggest thing this process holds (issue #94).
    #
    # The chunk is fetched with the same bounded concurrency as before, and
    # written in ``user_ids`` order, so what lands in the database after a
    # successful run is identical to what the one big gather produced.
    #
    # **Each chunk is committed as it lands**, which is what makes a halfway
    # run resumable rather than only nearly resumable. Upserts are idempotent
    # and each person's watermark is written beside their own rows and in the
    # same transaction, so a chunk is either entirely stored and marked, or
    # entirely absent — the next run re-reads only the people it never got to.
    #
    # Leaving the chunks uncommitted used to work for a **fetch** failure,
    # because :func:`run_ingest` committed in its own ``except``. It did not
    # work for a **write** failure, which is the case this commit exists for:
    # a database error aborts the whole transaction, so the commit in that
    # ``except`` could not run and every earlier chunk was discarded with the
    # failing one (issue #94). Committing per chunk means a write failure now
    # costs the chunk it happened in and nothing before it.
    #
    # What this commits alongside the chunks is deliberate, not a side effect:
    # the ``job_runs`` row, the licence snapshot and the licence counts, all of
    # which the caller has already finished and all of which should survive a
    # later failure. The visible consequence is that a run killed outright —
    # the container stopped mid-collection — now leaves its row in Run history
    # reading *running* instead of leaving no row at all. That is the more
    # honest of the two, it is already what the historical backfill does, and
    # nothing in the product gates on a ``job_runs`` row saying *running*.
    for chunk in fetch_batches(plans, now, user_day_budget=_WRITE_CHUNK):
        # Wait for siblings before writing or closing the shared session. A
        # per-person Graph refusal must not discard the rest of this chunk.
        results = await asyncio.gather(*(fetch(uid) for uid in chunk), return_exceptions=True)
        for result in results:
            if isinstance(result, BaseException) and not isinstance(result, GraphError):
                raise result
        spans = []
        for uid, result in zip(chunk, results):
            if isinstance(result, GraphError):
                totals["users_failed"] += 1
                detail = {
                    # The label, never Graph's own words: this dict is written to
                    # ``ingest_state.detail`` and onto the run's statistics, and the
                    # interaction endpoint answers a refusal with a body that can
                    # echo what was sent to it
                    # (``docs/specs/prompts-only-retention.md``). The status and the
                    # codes beside it are what still say which refusal it was.
                    "status_code": result.status_code, "code": result.code,
                    "inner_code": result.inner_code, "error": safe_error(result),
                    "retry_since": since_for(uid).isoformat(),
                }
                if len(totals["errors"]) < 5:
                    totals["errors"].append({"user_id": uid, **detail})
                await bulk_upsert(session, IngestState, [{
                    "key": f"{WATERMARK_PREFIX}{uid}", "last_status": "failed",
                    "last_run_at": now, "detail": detail,
                }], index_elements=["key"], update_keys=["last_status", "last_run_at", "detail"])
                from worker.usage_reconcile import record_read
                await record_read(session, tenant_id=config.tenant_id or "", source="history", account_id=uid,
                    started_at=since_for(uid), ended_at=now, fetched_at=now,
                    status="refused" if result.status_code in (401, 403) else "failed")
                logger.warning("Copilot history refused for %s: %s", uid, safe_error(result))
                continue
            _, rows = result
            stored = await store_messages(session, rows)
            totals["users_succeeded"] += 1
            for k in ("messages", "prompts", "conversations"):
                totals[k] += stored[k]
            await remember_success(session, plans[uid], now)
            previous = await session.get(IngestState, f"{WATERMARK_PREFIX}{uid}", populate_existing=True)
            checkpoint = max(now, aware(previous.watermark)) if previous and previous.watermark else now
            await bulk_upsert(
                session,
                IngestState,
                [{
                    "key": f"{WATERMARK_PREFIX}{uid}",
                    "watermark": checkpoint,
                    "last_status": "ok",
                    "last_run_at": now,
                    "detail": None,
                }],
                index_elements=["key"],
                update_keys=["watermark", "last_status", "last_run_at", "detail"],
            )
            from worker.usage_reconcile import record_read
            await record_read(session, tenant_id=config.tenant_id or "", source="history", account_id=uid,
                started_at=since_for(uid), ended_at=now, fetched_at=now, records=len(rows))
            spans.append((uid, since_for(uid), now))
        await record_spans(session, spans)
        await session.commit()
        # Let the chunk's rows go before the next one is fetched, rather than
        # keeping them alive for the whole loop.
        del results
    return totals


async def sync_entra_users(
    session: AsyncSession,
    graph: GraphLike,
    config: AppConfig,
    granting_skus: set[str] | None = None,
    *,
    roster: dict[str, str | None] | None = None,
) -> int:
    """Upsert filtered directory users into ``entra_users``."""
    if granting_skus is None:
        granting_skus = await resolve_granting_skus(graph, config)
    batch: list[dict[str, Any]] = []
    count = 0

    async def flush() -> int:
        nonlocal batch
        if not batch:
            return 0
        n = await bulk_upsert(
            session,
            EntraUser,
            batch,
            index_elements=["user_id"],
            update_keys=_ENTRA_UPDATE_KEYS,
        )
        batch = []
        return n

    async for user in graph.iter_directory_users():
        if not is_included_entra_user(user):
            continue
        row = transform_entra_user(
            user, has_copilot_license=has_copilot_license(user, granting_skus)
        )
        if row.get("user_id"):
            batch.append(row)
            if roster is not None and row["user_id"] in roster:
                roster[row["user_id"]] = row.get("department")
        if len(batch) >= 500:
            count += await flush()
    count += await flush()
    return count


async def _publish_roster(
    session: AsyncSession, config: AppConfig, now: datetime, roster: dict[str, str | None]
) -> None:
    """Last complete refresh per UTC day. Never reread mutable tables across chunk commits."""
    tenant = config.tenant_id
    if not tenant:
        return
    now = utc(now)
    day = now.date()
    key = dict(recorded_date=day, tenant_id=tenant)
    # Failure recording can commit an otherwise healthy transaction. Keep
    # replacement and expiry atomic even if a Python exception interrupts us.
    async with session.begin_nested():
        if session.get_bind().dialect.name == "postgresql":
            await session.execute(select(func.pg_advisory_xact_lock(func.hashtextextended(tenant, 125))))
        previous = await session.get(LicenseSnapshot, key)
        if previous and utc(previous.captured_at) > now:
            return
        for model in (LicenseAssignment, LicenseSnapshot):
            await session.execute(delete(model).where(model.recorded_date <= day - timedelta(days=90)))
        await bulk_upsert(session, LicenseSnapshot, [{**key, "captured_at": now}],
                          index_elements=list(key), update_keys=["captured_at"])
        await session.execute(delete(LicenseAssignment).filter_by(**key))
        for batch in batched(roster, _WRITE_CHUNK):
            await session.execute(LicenseAssignment.__table__.insert(), [
                {**key, "user_id": uid, "department": roster[uid]} for uid in batch
            ])


# --- user-only sync (cheap; no interaction pull) ------------------------
# The directory and licence snapshots are what every "who exists" screen reads,
# and they are otherwise only written as a step of the full collection, which
# pulls every licensed user's Copilot history. This runs the user steps alone.
@dataclass
class UserSyncProgress:
    status: str = "idle"  # idle | running | completed | failed
    licensed_users: int = 0
    directory_users: int = 0
    updated_at: str | None = None
    detail: str | None = None


_user_sync = UserSyncProgress()


def get_user_sync_progress() -> dict[str, Any]:
    return asdict(_user_sync)


def user_sync_running() -> bool:
    return _user_sync.status == "running"


async def sync_users(
    session_factory: SessionFactory,
    *,
    graph: GraphLike | None = None,
    config: AppConfig | None = None,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Refresh only the licensed + directory user snapshots from Graph.

    Deliberately does **not** pull Copilot history: the point is a cheap way to
    re-read who exists and who holds a Copilot licence. Recorded as a ``users``
    job so Run history shows it.
    """
    now = now or datetime.now(timezone.utc)
    owns_graph = False
    # Counts are reset, not carried: a run that fails early would otherwise
    # report the previous run's totals beside a "failed" status.
    _user_sync.status = "running"
    _user_sync.licensed_users = 0
    _user_sync.directory_users = 0
    _user_sync.detail = "Reading licensed users…"
    _user_sync.updated_at = now.isoformat()

    def _fail(detail: str, at: datetime | None = None) -> None:
        _user_sync.status = "failed"
        _user_sync.detail = detail
        _user_sync.updated_at = (at or datetime.now(timezone.utc)).isoformat()

    async with session_factory() as session:
        # Everything after the status went to "running" is inside this try,
        # including building the client and inserting the job row. Half-configured
        # credentials make build_graph_client raise, and a sync that raised out
        # here without clearing the flag would leave user_sync_running() true for
        # the life of the process — every later refresh answering
        # "already_running" with nothing actually running.
        job: JobRun | None = None
        stats: dict[str, Any] = {}
        try:
            if config is None:
                config = await load_app_config(session)
                if config is None or not config.tenant_id:
                    raise IngestError("Graph is not configured yet.")
            if graph is None:
                graph = build_graph_client(config)
                owns_graph = True

            job = JobRun(job_name="users", status="running")
            session.add(job)
            await session.flush()

            # Resolved once and threaded through, as in run_ingest: which SKUs
            # grant Copilot is a per-tenant fact, not a per-step one.
            granting = await resolve_granting_skus(graph, config)
            stats["copilot_skus"] = len(granting)

            roster: dict[str, str | None] = {}
            stats["licensed_users"] = await sync_licensed_users(
                session, graph, config, granting, roster=roster
            )
            _user_sync.licensed_users = stats["licensed_users"]
            _user_sync.detail = "Recording licence totals…"
            _user_sync.updated_at = datetime.now(timezone.utc).isoformat()

            stats["license_counts"] = await sync_license_counts(
                session, graph, config, now, granting
            )
            _user_sync.detail = "Reading directory users…"
            _user_sync.updated_at = datetime.now(timezone.utc).isoformat()

            stats["entra_users"] = await sync_entra_users(
                session, graph, config, granting, roster=roster
            )
            _user_sync.directory_users = stats["entra_users"]

            job.status = "success"
            job.finished_at = datetime.now(timezone.utc)
            job.stats = stats
            await _publish_roster(session, config, now, roster)
            await session.commit()
            _user_sync.status = "completed"
            _user_sync.detail = None
            _user_sync.updated_at = job.finished_at.isoformat()
            logger.info("User sync complete: %s", stats)
            return stats
        except Exception as exc:  # noqa: BLE001 - persisted for observability
            # Clear the flag first: if persisting the failed job row throws in
            # turn, the refresh must still not look like it is running.
            # This is shown on the refresh panel and stored on the run, so an
            # ``IngestError`` is quoted as written — it is our own sentence about
            # the configuration and nothing Microsoft sent can reach that branch.
            # Everything else is reduced to a label: the handler is broad, and a
            # Graph refusal or a database error carries wording we may not keep
            # (``docs/specs/prompts-only-retention.md``).
            reason = str(exc) if isinstance(exc, IngestError) else safe_error(exc)
            _fail(reason)
            stats["error"] = reason
            if job is not None:
                # Same hazard as the full collection: a database failure leaves
                # a transaction that cannot be written to, so the record of the
                # failure has to go somewhere that still works.
                await _record_failed_run(
                    session_factory,
                    session,
                    job,
                    stats,
                    job_name="users",
                    started_at=now,
                )
            # No traceback: a database error's representation carries the
            # statement's bound parameters, and on this path those are people's
            # own wording (``docs/specs/prompts-only-retention.md``).
            logger.error("User sync failed: %s", reason)
            raise
        finally:
            # A cancellation — container shutting down mid-refresh — is a
            # BaseException, so it does not reach the except above. Nothing may
            # leave this function still claiming to be running, whatever path it
            # took out, or the button stays jammed.
            if _user_sync.status == "running":
                _fail("The refresh was interrupted before it finished.")
            if owns_graph and graph is not None:
                await graph.aclose()


# --- orchestrator -------------------------------------------------------
async def _record_failed_run(
    session_factory: SessionFactory,
    session: AsyncSession,
    job: JobRun,
    stats: dict[str, Any],
    *,
    job_name: str,
    started_at: datetime,
) -> None:
    """Record a failed run in ``job_runs``, even when its transaction is dead.

    A run can fail in two ways, and only one of them leaves a database that can
    still be written to.

    **The failure was outside the database** — Graph refused, a transform
    raised, a credential expired. The transaction is healthy, marking the job
    failed and committing works, and whatever has already been written is kept,
    which is wanted: upserts are idempotent and each person's watermark sits
    beside their own rows, so the next run resumes instead of re-reading the
    whole tenant.

    **The failure was the database itself.** PostgreSQL aborts the entire
    transaction on an error and refuses every further statement in it, so the
    ``UPDATE`` that marks the job failed cannot run and the commit raises in
    turn. Before this, that second exception travelled out in place of the real
    one and the run left **no record at all**: Run history showed nothing, so
    the administrator was told neither that collection had stopped nor why.

    **A commit that does not raise is not evidence the record landed**, which is
    why this checks rather than assumes. Measured against PostgreSQL 16 on
    2026-11-22, both ways: with pending work — which is the usual shape here,
    because the three attributes above are set immediately before the commit —
    the commit raises ``InternalError``. With nothing pending, ``COMMIT`` is
    answered with ``ROLLBACK``, succeeds silently, and discards every row it was
    meant to keep. The second case is not this call site's normal path, and it
    is the reason a quiet commit is still verified rather than believed: the
    difference between the two is whether the ORM happened to have work to
    flush, which is not a thing this function should have to reason about. So
    the row is read back through a fresh session afterwards and written there if
    it is missing — one extra ``SELECT``, on a path that is already failing.
    ``tests/ingest_on_postgres.py`` drives the whole thing against a real
    PostgreSQL, because SQLite aborts nothing and cannot show it.

    Nothing here is allowed to raise. This runs inside an ``except`` whose job is
    to re-raise the real failure, and an exception escaping from the recording of
    that failure would replace it — which is the bug being fixed. Each step logs
    and carries on.
    """
    # Read first: a rollback expires the object, and the identifier is what finds
    # the row again on the other side of one.
    job_id = job.id
    try:
        job.status = "failed"
        job.finished_at = datetime.now(timezone.utc)
        job.stats = stats
        await session.commit()
    except Exception as exc:  # noqa: BLE001 - the real failure is the caller's
        # Labels rather than tracebacks throughout this function: what fails
        # here is the database, and a SQLAlchemy error's representation carries
        # the statement's bound parameters — on these paths, people's own
        # wording (``docs/specs/prompts-only-retention.md``). The traceback is
        # given up deliberately and the cost is ours: a bug in the recording of
        # a failed run has to be placed from the job name and the step alone.
        logger.error(
            "Could not record the failed '%s' run in its own transaction: %s",
            job_name,
            safe_error(exc),
        )

    # Harmless after a commit that worked; the only way back to a usable session
    # after one that did not.
    try:
        await session.rollback()
    except Exception as exc:  # noqa: BLE001 - nothing better to do than note it
        logger.error(
            "Rolling back the failed '%s' run also failed: %s", job_name, safe_error(exc)
        )

    try:
        async with session_factory() as fresh:
            recorded = await fresh.get(JobRun, job_id) if job_id is not None else None
            if recorded is not None and recorded.status == "failed":
                return
            if recorded is None:
                # The row was still uncommitted when the transaction died, so it
                # went down with it. A new one carries the same facts.
                fresh.add(
                    JobRun(
                        job_name=job_name,
                        status="failed",
                        started_at=started_at,
                        finished_at=datetime.now(timezone.utc),
                        stats=stats,
                    )
                )
            else:
                # Committed earlier — by a chunk of the collection — and still
                # reading "running". It is the same run, so it is updated rather
                # than duplicated.
                recorded.status = "failed"
                recorded.finished_at = datetime.now(timezone.utc)
                recorded.stats = stats
            await fresh.commit()
    except Exception as exc:  # noqa: BLE001 - last resort; the log is the record
        logger.error(
            "The failed '%s' run could not be recorded at all: %s. Its only "
            "trace is this log.",
            job_name,
            safe_error(exc),
        )


async def run_ingest(
    session_factory: SessionFactory,
    *,
    graph: GraphLike | None = None,
    config: AppConfig | None = None,
    job_name: str = "daily",
    now: datetime | None = None,
) -> dict[str, Any]:
    """Run a full ingest cycle and record it as a ``job_runs`` row.

    ``graph``/``config`` may be injected (tests); otherwise they are loaded from
    the database and built from stored credentials.
    """
    now = now or datetime.now(timezone.utc)
    owns_graph = False

    async with session_factory() as session:
        if config is None:
            config = await load_app_config(session)
            if config is None or not config.tenant_id:
                raise IngestError("Graph is not configured yet.")
        if graph is None:
            graph = build_graph_client(config)
            owns_graph = True

        job = JobRun(job_name=job_name, status="running")
        session.add(job)
        await session.flush()
        stats: dict[str, Any] = {}
        try:
            # Resolved once and threaded through: every step needs the same
            # answer, and subscribedSkus is a per-tenant fact, not a per-step one.
            granting = await resolve_granting_skus(graph, config)
            stats["copilot_skus"] = len(granting)
            roster: dict[str, str | None] = {}
            stats["licensed_users"] = await sync_licensed_users(
                session, graph, config, granting, roster=roster
            )
            stats["license_counts"] = await sync_license_counts(
                session, graph, config, now, granting
            )
            stats["copilot"] = await sync_interactions(session, graph, config, now)
            failed = stats["copilot"]["users_failed"]
            if failed:
                stats["error"] = (
                    f"Copilot history could not be read for {failed} of "
                    f"{stats['copilot']['users']} people. Their unread dates will be retried."
                )
            stats["entra_users"] = await sync_entra_users(
                session, graph, config, granting, roster=roster
            )
            # A real ingest has happened, so the demo persona binding has to go:
            # otherwise an operator who forgets to clear demo data keeps seeing a
            # fictional person's conversations as their own personal page, against
            # live tenant data. Only the binding is dropped — clearing the seeded
            # rows themselves stays an explicit action.
            if config.demo_persona_user_id:
                logger.info("Retiring the demo persona after a successful ingest.")
                # The binding is also the only thing letting a local password
                # admin open the organisation pages, and that account has no
                # directory identity for a group to admit. Write that access
                # down as its own before the binding goes, or the first
                # successful collection silently locks the administrator out of
                # the product it just filled with their data
                # (:mod:`shared.demo_access`).
                kept = await keep_local_admin_view(session)
                cfg = await session.get(AppConfig, 1)
                if cfg is not None:
                    cfg.demo_persona_user_id = None
                stats["demo_persona_retired"] = True
                stats["local_admin_view_kept"] = kept

            if not failed:
                job.status = "success"
            else:
                job.status = "partial" if stats["copilot"]["users_succeeded"] else "failed"
            job.finished_at = datetime.now(timezone.utc)
            job.stats = stats
            await session.commit()
            # Re-label every conversation now there is more history (schedules are
            # recognised retroactively). Never fails the collection.
            from worker.derive import derive_quietly

            stats["analysis"] = await derive_quietly(session_factory, logger=logger)
            job.stats = dict(stats)
            if not failed:
                await _publish_roster(session, config, now, roster)
            await session.commit()
            logger.info("Ingest '%s' complete: %s", job_name, stats)
            return stats
        except Exception as exc:  # noqa: BLE001 - persisted for observability
            # Recorded as a label rather than a message: this lands in
            # ``job_runs.stats`` and is read back in Run history, and a Graph
            # refusal's body quotes the request
            # (``docs/specs/prompts-only-retention.md``).
            safe = safe_error(exc)
            stats["error"] = safe
            await _record_failed_run(
                session_factory,
                session,
                job,
                stats,
                job_name=job_name,
                started_at=now,
            )
            logger.error("Ingest '%s' failed: %s", job_name, safe)
            raise
        finally:
            if owns_graph and graph is not None:
                await graph.aclose()


async def test_graph_connection(config: AppConfig) -> dict[str, Any]:
    """Validate stored Graph credentials and permissions with light calls.

    Acquires a token, reads ``subscribedSkus`` (Directory.Read.All) and counts
    Copilot-licensed users. Never raises: failures are reported in the result.
    """
    result: dict[str, Any] = {
        "ok": False,
        "token_acquired": False,
        "subscribed_skus": False,
        "directory_read": False,
        "audit_read": False,
        "copilot_licensed_users": None,
        "copilot_skus": [],
        "detail": None,
    }
    try:
        graph = build_graph_client(config)
    except IngestError as exc:
        # Safe to show as written: nothing has been sent to Graph yet, so this is
        # our own sentence about the configuration, not a quoted reply.
        result["detail"] = str(exc)
        return result
    try:
        await graph.acquire_token()
        result["token_acquired"] = True
        skus = await graph.get_subscribed_skus()
        result["subscribed_skus"] = True
        granting = copilot_granting_skus(
            skus, override=list(config.copilot_sku_ids or [])
        )
        # Report every subscription with whether it counts, so an administrator
        # can see a SKU was considered and rejected rather than overlooked.
        result["copilot_skus"] = describe_granting_skus(skus, granting)
        count = 0
        async for user in graph.iter_licensed_users(sorted(granting)):
            if has_copilot_license(user, granting):
                count += 1
        result["copilot_licensed_users"] = count
        result["directory_read"] = True
        result["ok"] = True
        # Checked last and separately: without it collection still works, so a
        # missing audit permission is reported rather than failing the test.
        try:
            result["audit_read"] = await graph.can_read_audit()
        except Exception as exc:  # noqa: BLE001 - reported to caller
            # Our own sentence, then the failure's label — never Graph's wording,
            # which can quote the request (``docs/specs/prompts-only-retention.md``).
            result["audit_detail"] = (
                "AuditLogsQuery.Read.All is missing or not consented, so tools, "
                f"models, files and approvals can't be read. ({safe_error(exc)})"
            )
    except Exception as exc:  # noqa: BLE001 - reported to caller
        result["detail"] = safe_error(exc)
    finally:
        await graph.aclose()
    return result


# --- access groups ------------------------------------------------------
# The five access roles, in the order the "Who can see what" card lists them,
# paired with the configuration column each one reads (docs/specs/access-model.md).
_GROUP_ROLES: tuple[tuple[str, str], ...] = (
    ("report_access", "report_access_group_id"),
    ("exec_view", "exec_view_group_id"),
    ("org_view", "org_view_group_id"),
    ("prompt_reader", "prompt_reader_group_id"),
    ("admin", "admin_group_id"),
)

# The group fields are plain text taking a name or an object identifier, so a
# value shaped like a GUID is looked up by id and anything else by display name.
_OBJECT_ID = re.compile(
    r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}", re.IGNORECASE
)

_NOT_CONFIGURED = (
    "Microsoft 365 isn't configured yet, so groups can't be looked up. Add the "
    "tenant and app registration details, then test again."
)


def _group_problem(exc: Exception) -> dict[str, Any]:
    """Turn a failed lookup into a sentence an administrator can act on.

    The error itself is logged, never returned: a Graph status code or an
    exception repr as the whole message tells the reader nothing they can do.
    """
    status = exc.status_code if isinstance(exc, GraphError) else None
    text = str(exc)
    if status in (401, 403) or "Authorization_RequestDenied" in text:
        return {
            "state": "no_permission",
            "detail": (
                "We don't have permission to read groups. Check the directory "
                "permission in setup."
            ),
        }
    if status == 404:
        return {
            "state": "not_found",
            "detail": "We couldn't find a group with that name.",
        }
    # ``text`` above only decides which sentence to show; what gets written down
    # is the label, because a Graph refusal can quote what we sent it
    # (``docs/specs/prompts-only-retention.md``).
    logger.warning("Access group test failed: %s", safe_error(exc))
    return {
        "state": "error",
        "detail": (
            "We couldn't check that group just now. Test the Microsoft 365 "
            "connection, then try again."
        ),
    }


async def _check_group(graph: GraphClient, value: str) -> dict[str, Any]:
    """Resolve one configured group and count it, as a row's state and detail."""
    try:
        if _OBJECT_ID.fullmatch(value):
            group = await graph.get_group(value)
            if group is None:
                return {
                    "state": "not_found",
                    "detail": "We couldn't find a group with that identifier.",
                }
        else:
            matches = await graph.find_groups_by_display_name(value)
            if not matches:
                return {
                    "state": "not_found",
                    "detail": "We couldn't find a group with that name.",
                }
            if len(matches) > 1:
                # Two groups of the same name admit different people, and we
                # would be guessing which one this setting means.
                return {
                    "state": "error",
                    "detail": (
                        f"More than one group is called “{value}”. Use the "
                        "group's object ID instead, so there's no doubt which "
                        "one admits people."
                    ),
                }
            group = matches[0]
        return {
            "state": "found",
            "member_count": await graph.count_group_members(str(group.get("id"))),
        }
    except Exception as exc:  # noqa: BLE001 - reported to the caller as prose
        # MSAL raises ValueError for an authority it can't reach and Graph
        # raises GraphError; neither may escape and cost the other four rows.
        return _group_problem(exc)


async def test_group_config(config: AppConfig | None) -> dict[str, Any]:
    """Check every configured access group against the directory.

    One row per role, always five and always in card order, whether or not a
    group is set — the card renders a result beside each input, so a missing row
    reads as a bug rather than as "nothing to say". A blank group is reported as
    blank and not as a failure: for the four restricting roles that is a true
    statement about access. Never raises, and never writes anything: testing is
    a read.
    """
    values = [
        (role, (getattr(config, field, None) or "").strip())
        for role, field in _GROUP_ROLES
    ]

    graph: GraphClient | None = None
    if config is not None:
        try:
            graph = build_graph_client(config)
        except IngestError as exc:
            logger.info("Access group test could not reach Graph: %s", exc)
    if graph is None:
        # A fresh install, before Microsoft 365 is connected. A blank group is
        # still honestly blank; a named one cannot be checked, and says so.
        return {
            "rows": [
                {"role": role, "group_id": None, "state": "blank"}
                if not value
                else {
                    "role": role,
                    "group_id": value,
                    "state": "error",
                    "detail": _NOT_CONFIGURED,
                }
                for role, value in values
            ]
        }

    # Several roles usually name the same group, and five tests of one group are
    # four Graph calls nobody asked for. Keyed on the value as typed, folded for
    # case, because Graph matches a display name case-insensitively anyway.
    checked: dict[str, dict[str, Any]] = {}
    rows: list[dict[str, Any]] = []
    try:
        for role, value in values:
            if not value:
                rows.append({"role": role, "group_id": None, "state": "blank"})
                continue
            key = value.casefold()
            if key not in checked:
                checked[key] = await _check_group(graph, value)
            rows.append({"role": role, "group_id": value, **checked[key]})
    finally:
        await graph.aclose()
    return {"rows": rows}
