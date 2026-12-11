"""Bounded, restartable source reconciliation; all entry points are local-only.

The PostgreSQL transaction lock serialises source publication and revision
pointers, not network reads. A staging revision catches up to the locked source
high-water mark before publication. Readers select a single pointer in SQL.
"""
from __future__ import annotations

import json
import uuid
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import delete, false, func, select, tuple_, update
from sqlalchemy.ext.asyncio import AsyncSession

from shared.models import (
    AppConfig, AuditRecord, EntraUser, Message, UsageAccountAlias, UsageAccountScope,
    UsageCandidate, UsageControl, UsageInvalidatedDay, UsageObservation, UsagePrompt,
    UsagePromptSource, UsageRevision, UsageSourceRead, UsageSourceRecord, UsageReportScope,
)
from shared.prompt_only import retained_envelopes, strip_audit_text
from shared.upsert import bulk_upsert
from shared.usage_facts import RULE_VERSION, extract, identity_key, opaque, reconcile, utc_time

CHUNK = 250
_LOCK = 813402019


async def lock_usage(session: AsyncSession) -> None:
    if session.get_bind().dialect.name == "postgresql":
        await session.execute(select(func.pg_advisory_xact_lock(_LOCK)))
    else:
        await session.execute(update(UsageControl).where(false()).values(id=UsageControl.id))


async def control(session: AsyncSession) -> UsageControl:
    await bulk_upsert(session, UsageControl, [{"id": 1, "reporting_enabled": False}], index_elements=["id"], update_keys=[])
    row = await session.get(UsageControl, 1, populate_existing=True)
    assert row is not None
    return row


async def record_read(session: AsyncSession, *, tenant_id: str, source: str, account_id: str = "",
                      started_at: datetime, ended_at: datetime, fetched_at: datetime,
                      status: str = "complete", records: int | None = None) -> None:
    session.add(UsageSourceRead(tenant_id=tenant_id, source=source, account_id=account_id,
        started_at=started_at, ended_at=ended_at, fetched_at=fetched_at, status=status, records=records))
    await session.flush()


def _json(value: Any) -> str:
    return json.dumps(value, sort_keys=True, ensure_ascii=True, separators=(",", ":"), default=str)


async def store_source_records(session: AsyncSession, source: str, records: list[dict], *,
                               tenant_id: str, observed_at: datetime | None = None,
                               account_id: str | None = None) -> int:
    """Append immutable envelopes and maintain published revisions in the same transaction.

    Callers commit only complete source windows. No watermark is advanced here.
    The supplied account_id is authoritative only for History's per-account API.

    **This is the single point every retained envelope passes through**, so the
    prompts-only filter lives here rather than only at the collector: the legacy
    import and source replay also arrive here, and a filter at one entrance is
    not a filter (``docs/specs/prompts-only-retention.md``). History envelopes
    are reduced to the user prompts among them; audit payloads keep the tool,
    model, file and approval metadata this product reports on and lose the named
    text-bearing fields, in case a tenant's records carry wording in one.
    """
    if not records:
        return 0
    if source == "history":
        records = retained_envelopes(records)
    elif source == "audit":
        records = [strip_audit_text(raw)[0] for raw in records]
    if not records:
        # Everything offered was a reply. Nothing is written and nothing is
        # counted, and the caller's read is still a complete read.
        return 0
    await lock_usage(session)
    now = observed_at or datetime.now(timezone.utc)
    rows = []
    for raw in records:
        audit = raw.get("auditData") or {} if source == "audit" else {}
        actual_tenant = opaque(audit.get("OrganizationId")) or tenant_id
        # An envelope explicitly belonging to a different tenant stays retained
        # under that tenant, never rebound to the configured tenant.
        source_id = opaque(audit.get("Id") or raw.get("id")) or identity_key(_json(raw))
        owner = account_id if source == "history" else opaque(audit.get("UserKey") or raw.get("userId"))
        rows.append({"fingerprint": identity_key(actual_tenant, source, source_id, owner or "", _json(raw)),
            "tenant_id": actual_tenant, "source": source, "source_id": source_id,
            "account_id": owner, "payload": raw, "observed_at": now})
    await bulk_upsert(session, UsageSourceRecord, rows, index_elements=["fingerprint"], update_keys=[])
    ids = list((await session.scalars(select(UsageSourceRecord.id).where(
        UsageSourceRecord.fingerprint.in_([r["fingerprint"] for r in rows])))).all())
    await bulk_upsert(session, UsageObservation, [{"record_id": rid, "observed_at": now} for rid in ids],
        index_elements=["record_id", "observed_at"], update_keys=[])
    state = await control(session)
    # Maintain compatible rollback revisions too. Older rule versions stay
    # frozen; retained source evidence feeds a fresh current-rule rebuild.
    revisions = {state.comparison_revision, state.active_revision, state.previous_revision} - {None}
    for revision in sorted(revisions):
        published = await session.get(UsageRevision, revision)
        if published is None or published.rule_version != RULE_VERSION:
            continue
        for start in range(0, len(ids), CHUNK):
            await _process(session, revision, ids[start:start + CHUNK])
        if source == "history":
            # A stable History API owner can establish the directory-key namespace
            # for earlier unresolved audit evidence. UPN-only history is never
            # inferred by this path. Stream the backlog in bounded DB partitions.
            owners = {r["account_id"] for r in rows if r["account_id"]}
            tenants = {r["tenant_id"] for r in rows}
            pending = select(UsageSourceRecord.id).join(UsageCandidate,
                UsageCandidate.record_id == UsageSourceRecord.id).where(
                    UsageCandidate.revision == revision, UsageCandidate.user_id.is_(None),
                    UsageSourceRecord.source == "audit", UsageSourceRecord.account_id.in_(owners),
                    UsageSourceRecord.tenant_id.in_(tenants)).distinct().order_by(UsageSourceRecord.id)
            result = await session.stream_scalars(pending)
            async for batch in result.partitions(CHUNK):
                await _process(session, revision, list(batch))
        if published:
            published.cursor = max(published.cursor, max(ids))
            published.highwater = max(published.highwater, max(ids))
    return len(set(ids))


async def _resolved_account(session: AsyncSession, record: UsageSourceRecord) -> tuple[str | None, str | None]:
    if record.source == "history":
        return opaque(record.account_id), None
    audit = record.payload.get("auditData") or {}
    direct = opaque(record.account_id)
    # A key is a stable directory key only when the stored directory or collected
    # History API owner confirms the namespace. An email-looking UserKey is not.
    if direct and "@" not in direct:
        known = await session.scalar(select(EntraUser.user_id).where(EntraUser.user_id == direct))
        if known is None:
            known = await session.scalar(select(UsageSourceRecord.id).where(
                UsageSourceRecord.tenant_id == record.tenant_id,
                UsageSourceRecord.source == "history", UsageSourceRecord.account_id == direct).limit(1))
        if known is not None:
            return direct, None
    upn = opaque(record.payload.get("userPrincipalName") or audit.get("UserId"))
    stamp = utc_time(audit.get("CreationTime") or record.payload.get("createdDateTime"))
    if upn and stamp:
        aliases = set((await session.scalars(select(UsageAccountAlias.user_id).where(
            UsageAccountAlias.tenant_id == record.tenant_id,
            func.lower(UsageAccountAlias.upn) == upn.lower(),
            UsageAccountAlias.valid_from <= stamp, UsageAccountAlias.valid_until > stamp,
            UsageAccountAlias.evidence != ""))).all())
        if len(aliases) == 1:
            resolved = aliases.pop()
            if direct and "@" not in direct and direct != resolved:
                return None, "account_identity_conflict"
            return resolved, None
        if len(aliases) > 1:
            return None, "historical_account_ambiguous"
        return None, "historical_account_unproven"
    return None, "account_unresolved"


async def _process(session: AsyncSession, revision: str, ids: list[int]) -> None:
    records = list((await session.scalars(select(UsageSourceRecord).where(
        UsageSourceRecord.id.in_(ids)).order_by(UsageSourceRecord.id))).all())
    identities = set((await session.scalars(select(UsageCandidate.identity).where(
        UsageCandidate.revision == revision, UsageCandidate.record_id.in_(ids),
        UsageCandidate.identity.is_not(None)))).all())
    await session.execute(delete(UsageCandidate).where(UsageCandidate.revision == revision, UsageCandidate.record_id.in_(ids)))
    rows = []
    cfg = await session.get(AppConfig, 1)
    for record in records:
        uid, account_reason = await _resolved_account(session, record)
        candidates = extract(record.source, record.payload, tenant_id=record.tenant_id, account_id=uid)
        for row in candidates:
            if account_reason:
                row["reason"] = account_reason
            row.update(revision=revision, record_id=record.id)
            if record.source == "audit" and uid and row["report_at"]:
                row["population_scope"] = bool(await session.scalar(select(UsageAccountScope.id).where(
                    UsageAccountScope.tenant_id == record.tenant_id, UsageAccountScope.user_id == uid,
                    UsageAccountScope.valid_from <= row["report_at"], UsageAccountScope.valid_until > row["report_at"],
                    UsageAccountScope.evidence != "").limit(1)))
            if record.source == "audit" and row["identity"]:
                proof = await session.get(UsageReportScope, (row["tenant_id"], uid, row["thread_id"], row["message_id"]))
                def aware(value):
                    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
                fresh = proof and proof.evidence and cfg and cfg.updated_at and aware(proof.checked_at) >= aware(cfg.updated_at)
                row["metadata_"]["usage_scope_verified"] = bool(fresh)
                row["metadata_"]["usage_eligible"] = bool(fresh and proof.eligible)
            if row["identity"]:
                identities.add(row["identity"])
            rows.append(row)
    if rows:
        # ORM's attribute name differs from the reserved metadata column name.
        session.add_all(UsageCandidate(**r) for r in rows)
        await session.flush()
    cfg = await session.get(AppConfig, 1)
    exclusions = bool(cfg and cfg.exclusion_phrases)
    for key in sorted(identities):
        candidates = list((await session.scalars(select(UsageCandidate).where(
            UsageCandidate.revision == revision, UsageCandidate.identity == key)
            .order_by(UsageCandidate.record_id, UsageCandidate.ordinal))).all())
        dictionaries = [{c.name if c.name != "metadata" else "metadata_": getattr(r, c.name if c.name != "metadata" else "metadata_")
                         for c in UsageCandidate.__table__.columns} for r in candidates]
        fact = reconcile(dictionaries, exclusion_phrases=exclusions)
        old = await session.get(UsagePrompt, (revision, key))
        old_day = old.report_at.date().isoformat() if old and old.report_at else None
        new_day = fact["report_at"].date().isoformat() if fact and fact["report_at"] else None
        if old_day != new_day:
            await bulk_upsert(session, UsageInvalidatedDay,
                [{"revision": revision, "day": day} for day in {old_day, new_day} - {None}],
                index_elements=["revision", "day"], update_keys=[])
        if fact:
            if old:
                for field, value in fact.items():
                    setattr(old, field, value)
            else:
                session.add(UsagePrompt(revision=revision, **fact))
        elif old:
            await session.delete(old)
        await session.execute(delete(UsagePromptSource).where(
            UsagePromptSource.revision == revision, UsagePromptSource.identity == key))
        session.add_all(UsagePromptSource(revision=revision, identity=key, record_id=r.record_id, ordinal=r.ordinal)
                        for r in candidates)
    await session.flush()


async def start_rebuild(session: AsyncSession, *, revision: str | None = None) -> str:
    await lock_usage(session)
    revision = revision or str(uuid.uuid4())
    if await session.get(UsageRevision, revision):
        return revision
    highwater = int(await session.scalar(select(func.max(UsageSourceRecord.id))) or 0)
    session.add(UsageRevision(revision=revision, rule_version=RULE_VERSION,
                             status="building", cursor=0, highwater=highwater))
    await session.flush()
    return revision


async def rebuild_chunk(session: AsyncSession, revision: str, *, chunk: int = CHUNK) -> dict:
    """One bounded transaction; caller commits the cursor and facts together."""
    if not 1 <= chunk <= 1000:
        raise ValueError("chunk must be between 1 and 1000")
    await lock_usage(session)
    row = await session.get(UsageRevision, revision, populate_existing=True)
    if row is None or row.rule_version != RULE_VERSION:
        raise ValueError("Unknown revision or unsupported rule version")
    if row.status == "ready":
        return {"revision": revision, "status": row.status, "cursor": row.cursor, "highwater": row.highwater}
    latest = int(await session.scalar(select(func.max(UsageSourceRecord.id))) or 0)
    row.highwater = max(row.highwater, latest)
    ids = list((await session.scalars(select(UsageSourceRecord.id).where(
        UsageSourceRecord.id > row.cursor, UsageSourceRecord.id <= row.highwater)
        .order_by(UsageSourceRecord.id).limit(chunk))).all())
    if ids:
        await _process(session, revision, ids)
        row.cursor = max(ids)
    if row.cursor >= row.highwater:
        row.status = "ready"
        row.completed_at = datetime.now(timezone.utc)
        state = await control(session)
        state.comparison_revision = revision
    await session.flush()
    return {"revision": revision, "status": row.status, "cursor": row.cursor, "highwater": row.highwater}


async def rebuild(session_factory, *, revision: str | None = None, chunk: int = CHUNK) -> str:
    async with session_factory() as session:
        revision = await start_rebuild(session, revision=revision)
        await session.commit()
    while True:
        async with session_factory() as session:
            result = await rebuild_chunk(session, revision, chunk=chunk)
            await session.commit()
        if result["status"] == "ready":
            return revision


async def promote(session: AsyncSession, revision: str) -> None:
    """Activation is impossible without persisted release-gate evidence."""
    await lock_usage(session)
    row = await session.get(UsageRevision, revision, populate_existing=True)
    if row and row.rule_version != RULE_VERSION:
        raise ValueError("Rebuild the unsupported rule version before promotion")
    evidence = row.validation if row else None
    required = ("identity_validated", "replay_adequate", "scale_passed", "reports_verified")
    if not row or row.status != "ready" or not evidence or not all(evidence.get(k) is True for k in required):
        raise ValueError("Reporting stays validation-only until identity, replay, scale and report gates pass")
    if not evidence.get("replay_policy") or not evidence.get("evidence_reference"):
        raise ValueError("Measured replay policy and evidence reference are required")
    latest = int(await session.scalar(select(func.max(UsageSourceRecord.id))) or 0)
    if row.cursor < latest:
        raise ValueError("Revision has not caught up with source writes")
    state = await control(session)
    state.previous_revision, state.active_revision = state.active_revision, revision
    state.reporting_enabled = True
    await session.flush()


async def rollback(session: AsyncSession) -> None:
    await lock_usage(session)
    state = await control(session)
    previous = await session.get(UsageRevision, state.previous_revision) if state.previous_revision else None
    if state.previous_revision and (previous is None or previous.rule_version != RULE_VERSION):
        raise ValueError("Rebuild the unsupported rule version before rollback")
    state.active_revision, state.previous_revision = state.previous_revision, state.active_revision
    state.reporting_enabled = state.active_revision is not None
    await session.flush()


_FOREIGN_CONTENT = ("Stored content belongs to a tenant other than the verified attestation; "
                    "import stopped")


async def _attested_tenant(session: AsyncSession, tenant_id: str) -> None:
    """Confirm the attested tenant is still the configured one, or refuse.

    Re-read for every chunk rather than once: a configuration changed halfway
    through an import must not let the remaining chunks bind stored content to
    a tenant the operator is no longer attesting to.
    """
    # Match collection's lock order before reading any content. The row lock
    # also prevents settings changing after validation but before this commit.
    await lock_usage(session)
    cfg = await session.get(AppConfig, 1, populate_existing=True, with_for_update=True)
    if not cfg or not cfg.tenant_id or cfg.tenant_id != tenant_id:
        raise ValueError("Legacy source tenant does not match verified configured tenant")


def _foreign_content(tenant_id: str):
    """Any stored content already owned by a different tenant."""
    return select(Message.conversation_id).where(
        Message.tenant_id.is_not(None), Message.tenant_id != "",
        Message.tenant_id != tenant_id).limit(1)


async def import_stored_sources(session_factory, *, tenant_id: str, single_tenant_attested: bool = False) -> dict[str, int]:
    """Explicit single-tenant legacy import; bounded keyset reads, no Graph calls.

    The operator supplies/attests the legacy tenant. Never infer audit type or
    workload missing from the stored envelope. Existing History raw bodies keep
    explicit interactionType; no derived kind is promoted to an original flag.

    Stored content older than tenant stamping carries no owner, and the complete
    identity join is never loosened to find it, so it cannot attach to a
    canonical prompt. The attestation this import already requires *is* the
    ownership evidence, so a missing stamp is filled here — with the same
    verified tenant, in the same bounded transaction as the envelopes it came
    from. An existing stamp is never overwritten and no other column is touched.
    Content already owned by a different tenant refuses the whole import before
    anything is written, so those rows are preserved as they are.
    """
    if not single_tenant_attested:
        raise ValueError("Legacy import requires a verified single-tenant attestation")
    totals = {"history": 0, "audit": 0, "content_tenant_stamped": 0}
    async with session_factory() as session:
        await _attested_tenant(session, tenant_id)
        if await session.scalar(_foreign_content(tenant_id)) is not None:
            raise ValueError(_FOREIGN_CONTENT)
    cursor = ("", "")
    while True:
        async with session_factory() as session:
            await _attested_tenant(session, tenant_id)
            q = select(Message).where((Message.conversation_id > cursor[0]) |
                ((Message.conversation_id == cursor[0]) & (Message.message_id > cursor[1])))
            messages = list((await session.scalars(q.order_by(Message.conversation_id, Message.message_id)
                .limit(CHUNK).with_for_update())).all())
            if not messages:
                break
            unstamped = []
            for message in messages:
                if message.tenant_id and message.tenant_id != tenant_id:
                    # Ownership appeared after the preflight read: this chunk is
                    # abandoned uncommitted rather than part-imported.
                    raise ValueError(_FOREIGN_CONTENT)
                if message.raw_json:
                    totals["history"] += await store_source_records(session, "history", [message.raw_json],
                        tenant_id=tenant_id, account_id=message.user_id, observed_at=message.ingested_at)
                if not message.tenant_id:
                    unstamped.append((message.conversation_id, message.message_id))
                    totals["content_tenant_stamped"] += 1
            if unstamped:
                # Ownership attestation is not new source content. Explicitly keep
                # the timestamp instead of invoking Message's content onupdate.
                await session.execute(update(Message).where(
                    tuple_(Message.conversation_id, Message.message_id).in_(unstamped)
                ).values(tenant_id=tenant_id, ingested_at=Message.ingested_at))
            cursor = (messages[-1].conversation_id, messages[-1].message_id)
            await session.commit()
    cursor_id = ""
    while True:
        async with session_factory() as session:
            await _attested_tenant(session, tenant_id)
            records = list((await session.scalars(select(AuditRecord).where(AuditRecord.record_id > cursor_id)
                .order_by(AuditRecord.record_id).limit(CHUNK))).all())
            if not records:
                break
            for record in records:
                raw = getattr(record, "raw_payload", None)
                if raw:
                    totals["audit"] += await store_source_records(session, "audit", [raw], tenant_id=tenant_id,
                                                                  observed_at=record.ingested_at)
                else:
                    # Retain the shape we actually have; missing original fields
                    # produce explainable diagnostic candidates, never counts.
                    raw = {"id": record.record_id, "userPrincipalName": record.user_principal_name,
                        "auditData": {"Id": record.record_id, "UserKey": record.user_id,
                            "CreationTime": record.created_at.isoformat() if record.created_at else None,
                            "AppIdentity": record.app_identity, "CopilotEventData": record.event or {}}}
                    totals["audit"] += await store_source_records(session, "audit", [raw], tenant_id=tenant_id,
                                                                  observed_at=record.ingested_at)
            cursor_id = records[-1].record_id
            await session.commit()
    return totals


async def _command(args) -> None:
    from shared.db import SessionLocal
    from shared.models import JobRun
    if args.import_stored:
        counts = await import_stored_sources(SessionLocal, tenant_id=args.tenant,
                                            single_tenant_attested=args.attest_single_tenant)
        print(_json({"imported": counts, "mode": "validation_only"}), flush=True)
    if args.rollback:
        async with SessionLocal() as session:
            await rollback(session)
            await session.commit()
        print(_json({"rollback": "completed", "sources_deleted": False}), flush=True)
    if args.rebuild:
        async with SessionLocal() as session:
            revision = await start_rebuild(session, revision=args.revision)
            job = JobRun(job_name="usage-reconcile", status="running", stats={"revision": revision})
            session.add(job)
            await session.commit()
            job_id = job.id
        try:
            while True:
                async with SessionLocal() as session:
                    progress = await rebuild_chunk(session, revision, chunk=args.chunk)
                    job = await session.get(JobRun, job_id)
                    job.stats = progress
                    if progress["status"] == "ready":
                        job.status = "success"
                        job.finished_at = datetime.now(timezone.utc)
                    await session.commit()
                print(_json(progress), flush=True)
                if progress["status"] == "ready":
                    break
        except Exception:
            async with SessionLocal() as session:
                job = await session.get(JobRun, job_id)
                job.status = "failed"
                job.finished_at = datetime.now(timezone.utc)
                await session.commit()
            raise


def main() -> None:
    import argparse
    import asyncio
    parser = argparse.ArgumentParser(description="Reconcile stored usage evidence locally; never query Graph or enable reporting.")
    parser.add_argument("--import-stored", action="store_true")
    parser.add_argument("--tenant")
    parser.add_argument("--attest-single-tenant", action="store_true")
    parser.add_argument("--rebuild", action="store_true")
    parser.add_argument("--revision", help="Resume a previously recorded rebuild revision")
    parser.add_argument("--chunk", type=int, default=CHUNK)
    parser.add_argument("--rollback", action="store_true")
    args = parser.parse_args()
    if not (args.import_stored or args.rebuild or args.rollback):
        parser.error("Select --import-stored, --rebuild or --rollback")
    if args.import_stored and (not args.tenant or not args.attest_single_tenant):
        parser.error("Legacy import needs --tenant and --attest-single-tenant after verifying ownership")
    if not 1 <= args.chunk <= 1000:
        parser.error("chunk must be between 1 and 1000")
    asyncio.run(_command(args))


if __name__ == "__main__":
    main()
