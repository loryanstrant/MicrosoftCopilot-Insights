"""Active revision aggregates; fictional fixtures never enable production."""
from datetime import timedelta, datetime, timezone

from sqlalchemy import func, select

from api import laggards, leaderboards, locations, surfaces, usage, usage_detail
from api.observed_usage import prompt_population, source_comparison
from api.usage import AppFilter
from shared.db import SessionLocal
from shared.models import AppConfig, LicensedUser, Message, UsageControl, UsageReportScope
from tests.test_dual_source_usage import NOW, TENANT, audit, history, put, seed_account
from worker.ingest import store_messages
from worker.transforms import transform_message
from worker.usage_reconcile import rebuild, rollback


async def active_world(session):
    for uid in ("u1", "u2", "u3", "u4"):
        await seed_account(session, uid)
        session.add(LicensedUser(user_id=uid))
    await session.commit()
    h = [history("m1"), history("m2")]
    for raw in h:
        raw["locale"] = "en-AU"
    await put(session, "history", h)
    await store_messages(session, [transform_message(raw, "u1") for raw in h])
    await session.commit()
    await put(session, "audit", [audit("a1", mid="m1", host="Outlook"), audit("a2", mid="m2", host="Word"),
        audit("a3", mid="m3", thread="t2", uid="u2", host="Planner"),
        audit("event", mid=None, thread="t3", uid="u3", flag=None)])
    session.add(UsageReportScope(tenant_id=TENANT, user_id="u2", thread_id="t2", message_id="m3", eligible=True,
        evidence="Fictional verified report eligibility including current exclusions", checked_at=datetime.now(timezone.utc) + timedelta(seconds=1)))
    await session.commit()
    revision = await rebuild(SessionLocal)
    # Direct fictional fixture pointer, not a production activation switch.
    state = await session.get(UsageControl, 1, populate_existing=True)
    state.active_revision, state.reporting_enabled = revision, True
    await session.commit()
    return revision


async def test_active_usage_location_export_populations_agree_and_apps_overlap(session):
    await active_world(session)
    f = AppFilter()
    broad = await usage.usage_report(session, f=f)
    detail = await usage_detail.usage_detail(session, f, today=NOW.date())
    places = await locations.locations(session, f=f, offices=[], chat_types=[])
    legacy_places = await surfaces.where_used(session, f=f)
    assert broad["summary"]["prompts"] == 3 and broad["summary"]["conversations"] == 2
    assert {r["app_name"]: r["prompts"] for r in broad["apps"]} == {"Outlook": 1, "Word": 1, "Planner": 1}
    assert sum(r["conversations"] for r in broad["apps"]) == 3  # multi-app overlap, not organisation total
    assert sum(r["prompts"] for r in detail["apps"]) == 3
    assert {r["name"]: r["prompts"] for r in places["app_totals"]} == {"Outlook": 1, "Word": 1, "Planner": 1}
    assert sum(r["prompts"] for r in places["conversation_locations"]) == 2  # no invented audit-only context
    assert legacy_places["summary"]["prompts"] == 3
    assert legacy_places["summary"]["prompts_with_language"] == 2
    assert len((await usage.usage_people(session, f=f))["rows"]) == 2
    boards = await leaderboards.leaderboards(session, f=f)
    assert sum(r["prompts"] for r in boards["departments"]) == 3
    assert await session.scalar(select(func.count()).select_from(Message)) == 2
    for app in ("Outlook", "Word", "Planner"):
        report = await usage_detail.usage_detail(session, AppFilter(apps=[app]), today=NOW.date())
        assert sum(r["prompts"] for r in report["apps"]) == 1


async def test_event_only_is_neither_unused_nor_an_inactive_coaching_target(session):
    await active_world(session)
    report = await laggards.laggards(session, f=AppFilter(), limit=None)
    assert [r["user_id"] for r in report["people"]] == ["u4"]
    assert report["summary"]["licensed"] == 4 and report["summary"]["unused"] == 1
    pairs = await laggards.coaching_pairs(session, f=AppFilter())
    assert all(pair["user_id"] != "u3" for group in pairs["groups"] for pair in group["pairs"])
    assert pairs["summary"]["licensed"] == 4
    assert pairs["summary"]["activity_recorded"] == 1
    bands = (await usage_detail.usage_detail(session, AppFilter(), today=NOW.date()))["engagement"]
    assert next(r["users"] for r in bands if r["category"] == "0") == 1


async def test_configured_tenant_switch_never_attaches_previous_tenant_content(session):
    await active_world(session)
    cfg = await session.get(AppConfig, 1)
    cfg.tenant_id = "second-fictional-tenant"
    await session.commit()
    await store_messages(session, [transform_message(history(text="Second tenant wording"), "u1")])
    await session.commit()
    await rebuild(SessionLocal)
    p = prompt_population(AppFilter(), validation=True)
    rows = (await session.execute(select(p.c.tenant_id, p.c.history_conversation_id))).all()
    assert all(tenant == cfg.tenant_id and content_id is None for tenant, content_id in rows)
    stored = (await session.scalars(select(Message).where(Message.message_id == "m1"))).one()
    assert stored.tenant_id == TENANT and "Second tenant" not in stored.text


async def test_no_config_canonical_read_fails_closed_and_raw_host_labels_stay_private(session):
    await seed_account(session)
    raw = audit(host="person@strantheavy.example")
    await put(session, "audit", [raw])
    await rebuild(SessionLocal)
    report = await source_comparison(session, AppFilter())
    assert "person@strantheavy.example" not in str(report)
    assert report["apps"][0]["app"] == "App not recorded"
    cfg = await session.get(AppConfig, 1)
    cfg.tenant_id = None
    await session.commit()
    report = await source_comparison(session, AppFilter())
    assert report["summary"]["combined"] == 0 and report["unresolved"]["candidates"] == 0


async def test_audit_only_report_scope_is_not_inferred_from_known_host(session):
    from sqlalchemy import delete
    await active_world(session)
    await session.execute(delete(UsageReportScope))
    await session.commit()
    comparison = await source_comparison(session, AppFilter())
    broad = await usage.usage_report(session, f=AppFilter())
    strict = await usage_detail.usage_detail(session, AppFilter(), today=NOW.date())
    places = await locations.locations(session, f=AppFilter(), offices=[], chat_types=[])
    assert comparison["summary"]["combined"] == 3 and broad["summary"]["prompts"] == 3
    assert sum(r["prompts"] for r in strict["apps"]) == 2
    assert sum(r["prompts"] for r in places["app_totals"]) == 2
    assert comparison["report_eligibility_gap"] == 1
    assert not any(r["reason"] == "report_eligibility_unproven" for r in comparison["unresolved"]["reasons"])


async def test_concurrent_revision_lookup_does_not_touch_callers_transaction(session, monkeypatch):
    from shared import db, request_cache
    from api.observed_usage import active
    await active_world(session)
    monkeypatch.setattr(db, "reads_run_concurrently", lambda: True)
    assert not session.in_transaction()
    with request_cache.scope():
        assert await active(session)
        assert await active(session)
    assert not session.in_transaction()


async def test_shared_thread_different_accounts_never_merges_legacy_content(session):
    from shared.models import Conversation, UsagePrompt
    await seed_account(session, "u1")
    await seed_account(session, "u2")
    for uid, mid, wording in (("u1", "m1", "First owner's fictional wording"),
                              ("u2", "m2", "Second owner's fictional wording")):
        raw = history(mid=mid, thread="shared-thread", text=wording)
        row = transform_message(raw, uid)
        await store_messages(session, [row])
        await session.commit()
    revision = await rebuild(SessionLocal)
    messages = list((await session.scalars(select(Message))).all())
    assert len(messages) == 1 and messages[0].user_id == "u1"
    assert (await session.get(Conversation, "shared-thread")).user_id == "u1"
    facts = list((await session.scalars(select(UsagePrompt).where(UsagePrompt.revision == revision))).all())
    assert len(facts) == 2 and {fact.user_id for fact in facts} == {"u1", "u2"}
