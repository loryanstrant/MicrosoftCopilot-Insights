"""Drive publication/replay limits through real collectors, using fictional data."""
from copy import deepcopy
from datetime import timedelta, timezone

import pytest
from sqlalchemy import func, select

from shared.db import SessionLocal
from shared.models import AuditRecord, IngestState, LicensedUser, UsageControl, UsageObservation, UsageSourceRecord
from shared.usage_facts import utc_time
from tests.test_audit import FakePurview
from tests.test_dual_source_usage import NOW, TENANT, audit, facts, history, seed_account
from worker.audit import run_audit
from worker.ingest import fetch_messages, store_messages, sync_interactions
from worker.usage_reconcile import rebuild


class PublishedHistory:
    def __init__(self, rows):
        self.rows = rows
        self.calls = []

    async def iter_enterprise_interactions(self, user_id, since, until):
        self.calls.append((since, until))
        for raw in self.rows:
            if since < utc_time(raw["createdDateTime"]) < until:
                yield deepcopy(raw)


@pytest.mark.parametrize("source", ["history", "audit"])
async def test_scheduled_catchup_recovers_late_prompt_and_explicit_replay_is_idempotent(session, source):
    await seed_account(session)
    session.add(LicensedUser(user_id="u1"))
    await session.commit()
    from shared.models import AppConfig
    cfg = await session.get(AppConfig, 1)
    sent = NOW - timedelta(hours=3)
    empty_at = NOW + timedelta(days=3)
    later = NOW + timedelta(days=4)
    if source == "history":
        await sync_interactions(session, PublishedHistory([]), cfg, NOW)
        await sync_interactions(session, PublishedHistory([]), cfg, empty_at)
        graph = PublishedHistory([history(stamp=sent)])
        await sync_interactions(session, graph, cfg, later)
        assert graph.calls[0][0] < sent
        key = "copilot:u1"
    else:
        await run_audit(SessionLocal, graph=FakePurview([], statuses=("succeeded",)), now=NOW)
        await run_audit(SessionLocal, graph=FakePurview([], statuses=("succeeded",)), now=empty_at)
        raw = audit(stamp=sent)
        raw["createdDateTime"] = sent.isoformat()
        graph = FakePurview([raw], statuses=("succeeded",))
        await run_audit(SessionLocal, graph=graph, now=later)
        assert graph.queries[0]["start"] < sent
        key = "audit:tenant"
    scheduled = await rebuild(SessionLocal)
    scheduled_rows = await facts(session, scheduled)
    assert len(scheduled_rows) == 1 and scheduled_rows[0].valid
    session.expire_all()
    assert (await session.get(IngestState, key)).watermark.replace(tzinfo=timezone.utc) == later
    for _ in range(2):
        if source == "history":
            rows, _ = await fetch_messages(graph, "u1", NOW - timedelta(days=1), later)
            rows.tenant_id = TENANT
            await store_messages(session, rows)
            await session.commit()
        else:
            await run_audit(SessionLocal, graph=graph, since=NOW - timedelta(days=1), until=later, now=later)
    replayed = await rebuild(SessionLocal)
    rows = await facts(session, replayed)
    assert len(rows) == 1 and rows[0].valid
    assert rows[0].history == (source == "history")
    assert rows[0].audit == (source == "audit")
    assert await session.scalar(select(func.count()).select_from(UsageSourceRecord)) == 1
    session.expire_all()
    assert (await session.get(IngestState, key)).watermark.replace(tzinfo=timezone.utc) == later
    state = await session.get(UsageControl, 1)
    assert not state.reporting_enabled and state.active_revision is None


async def test_audit_replay_preserves_replaced_message_references(session):
    await seed_account(session)
    original = audit("same-event", mid="first", stamp=NOW - timedelta(hours=1))
    replacement = audit("same-event", mid="second", stamp=NOW - timedelta(hours=1))
    for raw in (original, replacement):
        raw["createdDateTime"] = raw["auditData"]["CreationTime"]
    for offset, raw in enumerate((original, replacement, replacement)):
        await run_audit(SessionLocal, graph=FakePurview([raw], statuses=("succeeded",)),
                        now=NOW + timedelta(hours=offset))
    revision = await rebuild(SessionLocal, chunk=1)
    rows = await facts(session, revision)
    assert {r.message_id for r in rows} == {"first", "second"}
    assert all(r.valid and r.audit and not r.history for r in rows)
    stored = list((await session.scalars(select(UsageSourceRecord).order_by(UsageSourceRecord.id))).all())
    assert [r.payload for r in stored] == [original, replacement]
    assert await session.scalar(select(func.count()).select_from(UsageObservation)) == 3
    legacy = await session.get(AuditRecord, "same-event")
    assert legacy.raw_payload == replacement
    repeated = await rebuild(SessionLocal, chunk=1)
    assert {r.identity for r in rows} == {r.identity for r in await facts(session, repeated)}
    state = await session.get(UsageControl, 1, populate_existing=True)
    assert not state.reporting_enabled and state.active_revision is None
