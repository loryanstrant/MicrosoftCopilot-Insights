"""Fictional publication delays and durable daily/weekly source checkpoints."""
import asyncio
from datetime import timedelta

import pytest
from sqlalchemy import func, select

from shared.db import SessionLocal
from shared.models import AppConfig, Conversation, IngestState, LicensedUser, UsageSourceRecord
from tests.test_audit import FakePurview
from tests.test_dual_source_usage import NOW, TENANT, audit, facts, history, seed_account
from tests.test_usage_replay_collectors import PublishedHistory
from worker import audit as audit_worker
from worker.graph import GraphError
from worker.ingest import sync_interactions
from worker.replay import aware, load_plans, plan_read, state_key
from worker.usage_reconcile import rebuild


async def setup(session):
    await seed_account(session)
    session.add(LicensedUser(user_id="u1"))
    await session.commit()
    return await session.get(AppConfig, 1)


async def collect(session, source, clock, records=()):
    if source == "history":
        graph = PublishedHistory(list(records))
        await sync_interactions(session, graph, await session.get(AppConfig, 1), clock)
        return graph.calls[0][0]
    graph = FakePurview(list(records), statuses=("succeeded",))
    await audit_worker.run_audit(SessionLocal, graph=graph, now=clock)
    return graph.queries[0]["start"]


def test_planner_preserves_unread_start_and_does_not_repeat_daily_work_hourly():
    initial = plan_read("key", NOW - timedelta(days=1), NOW)
    assert initial.cadence == "weekly" and initial.since == NOW - timedelta(days=30, seconds=1)
    ordinary = plan_read("key", NOW - timedelta(hours=2), NOW + timedelta(hours=1), last_daily=NOW, last_weekly=NOW)
    assert ordinary.cadence is None and ordinary.since == NOW - timedelta(hours=2)
    daily = plan_read("key", NOW, NOW + timedelta(days=1), last_daily=NOW, last_weekly=NOW)
    assert daily.cadence == "daily" and daily.since == NOW - timedelta(days=6, seconds=1)
    weekly = plan_read("key", NOW, NOW + timedelta(days=7), last_daily=NOW + timedelta(days=6), last_weekly=NOW)
    assert weekly.cadence == "weekly" and weekly.since == NOW - timedelta(days=23, seconds=1)
    old = NOW - timedelta(days=90)
    assert plan_read("key", old, NOW).since == old
    assert state_key("history", "a:b", "c") != state_key("history", "a", "b:c")
    assert state_key("history", TENANT, "u1") != state_key("audit", TENANT, "u1")


@pytest.mark.parametrize("source", ["history", "audit"])
async def test_checkpoint_survives_new_sessions_and_respects_daily_weekly_cadence(session, source):
    await setup(session)
    assert await collect(session, source, NOW) == NOW - timedelta(days=30, seconds=1)
    assert await collect(session, source, NOW + timedelta(hours=1)) == NOW - timedelta(hours=2 if source == "history" else 24)
    daily_at = NOW + timedelta(days=1)
    assert await collect(session, source, daily_at) == daily_at - timedelta(days=7, seconds=1)
    weekly_at = NOW + timedelta(days=7)
    assert await collect(session, source, weekly_at) == weekly_at - timedelta(days=30, seconds=1)
    key = state_key(source, TENANT, "u1" if source == "history" else "")
    async with SessionLocal() as fresh:
        state = await fresh.get(IngestState, key)
        assert aware(state.watermark) == weekly_at
        assert state.detail["weekly_at"] == weekly_at.isoformat()
        other = await load_plans(fresh, source, "another-tenant", {"u1" if source == "history" else "": NOW}, weekly_at)
        assert next(iter(other.values())).cadence == "weekly"


@pytest.mark.parametrize("source", ["history", "audit"])
async def test_weekly_replay_recovers_fourteen_day_late_prompt_without_duplicates(session, source):
    await setup(session)
    for day in (0, 1, 7, 13):
        await collect(session, source, NOW + timedelta(days=day))
    stamp = NOW - timedelta(hours=1)
    raw = history(stamp=stamp) if source == "history" else audit(stamp=stamp)
    if source == "audit":
        raw["createdDateTime"] = stamp.isoformat()
    clock = NOW + timedelta(days=14)
    assert await collect(session, source, clock, [raw]) < stamp
    revision = await rebuild(SessionLocal)
    assert len(await facts(session, revision)) == 1
    await collect(session, source, clock + timedelta(hours=1), [raw])
    assert len(await facts(session, await rebuild(SessionLocal))) == 1


@pytest.mark.parametrize("source", ["history", "audit"])
async def test_policy_does_not_claim_to_recover_publication_older_than_thirty_days(session, source):
    await setup(session)
    for day in (0, 7, 14, 21, 28):
        await collect(session, source, NOW + timedelta(days=day))
    stamp = NOW - timedelta(hours=1)
    raw = history(stamp=stamp) if source == "history" else audit(stamp=stamp)
    if source == "audit": raw["createdDateTime"] = stamp.isoformat()
    assert await collect(session, source, NOW + timedelta(days=35), [raw]) > stamp
    assert await facts(session, await rebuild(SessionLocal)) == []


async def test_refused_history_keeps_its_replay_clock_and_original_retry_span(session):
    cfg = await setup(session)
    await seed_account(session, "u2")
    session.add(LicensedUser(user_id="u2"))
    await session.commit()
    await sync_interactions(session, PublishedHistory([]), cfg, NOW)
    class Refused(PublishedHistory):
        async def iter_enterprise_interactions(self, uid, since, until):
            if uid == "u1":
                yield history("incomplete", stamp=NOW)
                raise GraphError("Fictional licence refusal", status_code=403)
            if False: yield {}
    await sync_interactions(session, Refused([]), cfg, NOW + timedelta(days=1))
    async with SessionLocal() as fresh:
        one = await fresh.get(IngestState, state_key("history", TENANT, "u1"))
        two = await fresh.get(IngestState, state_key("history", TENANT, "u2"))
        assert aware(one.watermark) == NOW and aware(two.watermark) == NOW + timedelta(days=1)
        assert await fresh.scalar(select(func.count()).select_from(UsageSourceRecord)) == 0
    graph = PublishedHistory([])
    await sync_interactions(session, graph, cfg, NOW + timedelta(days=2))
    assert min(start for start, end in graph.calls) == NOW - timedelta(days=6, seconds=1)


@pytest.mark.parametrize("cancelled", [False, True])
async def test_failed_or_cancelled_audit_pages_do_not_publish_replay_success(session, cancelled):
    await setup(session)
    class Broken(FakePurview):
        async def iter_audit_records(self, query_id):
            yield audit(stamp=NOW - timedelta(hours=1))
            raise asyncio.CancelledError() if cancelled else RuntimeError("Fictional page failure")
    with pytest.raises(asyncio.CancelledError if cancelled else RuntimeError):
        await audit_worker.run_audit(SessionLocal, graph=Broken([], statuses=("succeeded",)), now=NOW)
    async with SessionLocal() as fresh:
        assert await fresh.get(IngestState, state_key("audit", TENANT)) is None
        assert await fresh.scalar(select(func.count()).select_from(UsageSourceRecord)) == 0
        state = await fresh.get(IngestState, audit_worker.WATERMARK_KEY)
        assert state is None or state.watermark is None


async def test_partial_audit_catchup_does_not_mark_the_whole_month_successful(session):
    await setup(session)
    session.add(Conversation(conversation_id="old-thread", user_id="u1", started_at=NOW - timedelta(days=50)))
    await session.commit()
    class SecondWindowFails(FakePurview):
        async def get_audit_query_status(self, query_id):
            return "failed" if len(self.queries) > 1 else "succeeded"
    graph = SecondWindowFails([])
    with pytest.raises(Exception, match="failed"):
        await audit_worker.run_audit(SessionLocal, graph=graph, now=NOW)
    async with SessionLocal() as fresh:
        assert await fresh.get(IngestState, state_key("audit", TENANT)) is None
        assert aware((await fresh.get(IngestState, audit_worker.WATERMARK_KEY)).watermark) == graph.queries[0]["end"]
    await collect(session, "audit", NOW + timedelta(days=1))
    async with SessionLocal() as fresh:
        assert aware((await fresh.get(IngestState, state_key("audit", TENANT))).watermark) == NOW + timedelta(days=1)


async def test_manual_audit_range_never_rewinds_primary_or_automatic_replay_clocks(session):
    await setup(session)
    await collect(session, "audit", NOW)
    await audit_worker.run_audit(SessionLocal, graph=FakePurview([], statuses=("succeeded",)),
        since=NOW - timedelta(days=10), until=NOW - timedelta(days=5), now=NOW + timedelta(hours=2))
    async with SessionLocal() as fresh:
        assert aware((await fresh.get(IngestState, audit_worker.WATERMARK_KEY)).watermark) == NOW
        assert aware((await fresh.get(IngestState, state_key("audit", TENANT))).watermark) == NOW
        assert await audit_worker.default_since(fresh, NOW + timedelta(hours=2), tenant_id=TENANT) == NOW - timedelta(days=1)


async def test_older_history_publication_does_not_regress_existing_checkpoints(session):
    await setup(session)
    await collect(session, "history", NOW)
    await collect(session, "history", NOW - timedelta(hours=1))
    async with SessionLocal() as fresh:
        assert aware((await fresh.get(IngestState, "copilot:u1")).watermark) == NOW
        assert aware((await fresh.get(IngestState, state_key("history", TENANT, "u1"))).watermark) == NOW


def test_calendar_cadence_does_not_skip_due_to_small_scheduler_jitter():
    daily = plan_read("key", NOW, NOW + timedelta(days=1) - timedelta(seconds=1), last_daily=NOW, last_weekly=NOW)
    assert daily.cadence == "daily"
    weekly = plan_read("key", NOW, NOW + timedelta(days=7) - timedelta(seconds=1),
                       last_daily=NOW + timedelta(days=6), last_weekly=NOW)
    assert weekly.cadence == "weekly"


def test_wider_fetch_batches_preserve_every_account_and_bound_user_days():
    from worker.replay import ReplayPlan, fetch_batches
    plans = {str(i): ReplayPlan(str(i), NOW - timedelta(days=30, seconds=1), "weekly") for i in range(500)}
    batches = list(fetch_batches(plans, NOW, user_day_budget=500))
    assert [uid for batch in batches for uid in batch] == list(plans)
    assert max(map(len, batches)) == 16
    plans["old-retry"] = ReplayPlan("old-retry", NOW - timedelta(days=900), "weekly")
    batches = list(fetch_batches(plans, NOW, user_day_budget=500))
    assert batches[-1] == ["old-retry"]
    with pytest.raises(ValueError):
        list(fetch_batches(plans, NOW, user_day_budget=0))


@pytest.mark.parametrize("legacy", [False, True])
async def test_manual_audit_success_preserves_unrelated_outstanding_retry(session, legacy):
    await setup(session)
    await collect(session, "audit", NOW)
    pending = NOW - timedelta(days=60)
    if legacy:
        state = await session.get(IngestState, audit_worker.WATERMARK_KEY, populate_existing=True)
        state.detail, state.last_status = {"retry_since": pending.isoformat()}, "failed"
        await session.commit()
    else:
        with pytest.raises(Exception, match="failed"):
            await audit_worker.run_audit(SessionLocal, graph=FakePurview([], statuses=("failed",)),
                since=pending, until=NOW, now=NOW)
    await audit_worker.run_audit(SessionLocal, graph=FakePurview([], statuses=("succeeded",)),
        since=NOW - timedelta(days=90), until=NOW - timedelta(days=80), now=NOW + timedelta(hours=1))
    async with SessionLocal() as fresh:
        state = await fresh.get(IngestState, audit_worker.WATERMARK_KEY)
        assert state.detail and state.detail["retry_since"] == pending.isoformat()
        assert await audit_worker.default_since(fresh, NOW + timedelta(hours=2), tenant_id=TENANT) <= pending
    await audit_worker.run_audit(SessionLocal, graph=FakePurview([], statuses=("succeeded",)),
        since=pending, until=NOW + timedelta(hours=2), now=NOW + timedelta(hours=2))
    async with SessionLocal() as fresh:
        state = await fresh.get(IngestState, audit_worker.WATERMARK_KEY)
        assert state.detail is None
        assert aware(state.watermark) == NOW + timedelta(hours=2)
        assert aware((await fresh.get(IngestState, state_key("audit", TENANT))).watermark) == NOW


async def test_new_manual_failure_does_not_shorten_legacy_retry_end(session):
    await setup(session)
    await collect(session, "audit", NOW)
    state = await session.get(IngestState, audit_worker.WATERMARK_KEY, populate_existing=True)
    state.detail = {"retry_since": (NOW - timedelta(days=60)).isoformat()}
    await session.commit()
    with pytest.raises(Exception, match="failed"):
        await audit_worker.run_audit(SessionLocal, graph=FakePurview([], statuses=("failed",)),
            since=NOW - timedelta(days=90), until=NOW - timedelta(days=80), now=NOW + timedelta(hours=1))
    async with SessionLocal() as fresh:
        state = await fresh.get(IngestState, audit_worker.WATERMARK_KEY)
        assert state.detail["retry_since"] == (NOW - timedelta(days=90)).isoformat()
        from shared.usage_facts import utc_time
        assert utc_time(state.detail["retry_until"]) >= NOW


async def test_expired_audit_retry_is_not_an_endless_deep_scan(session):
    await setup(session)
    await collect(session, "audit", NOW)
    state = await session.get(IngestState, audit_worker.WATERMARK_KEY, populate_existing=True)
    state.detail = {"retry_since": (NOW - timedelta(days=300)).isoformat(),
                    "retry_until": (NOW - timedelta(days=250)).isoformat()}
    await session.commit()
    assert await audit_worker.default_since(session, NOW + timedelta(hours=1), tenant_id=TENANT) == NOW - timedelta(days=1)
    await collect(session, "audit", NOW + timedelta(hours=1))
    async with SessionLocal() as fresh:
        assert (await fresh.get(IngestState, audit_worker.WATERMARK_KEY)).detail is None
