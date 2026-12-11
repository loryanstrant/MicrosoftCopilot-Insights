"""Fictional structural regressions for the approved two-source contract."""
from copy import deepcopy
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import func, select

from api.observed_usage import prompt_population, source_comparison
from api.usage import AppFilter
from shared.db import SessionLocal
from shared.models import (
    AppConfig, EntraUser, Message, UsageAccountAlias, UsageAccountScope, UsageCandidate,
    UsageControl, UsageInvalidatedDay, UsageObservation, UsagePrompt, UsagePromptSource,
    UsageRevision, UsageSourceRecord,
)
from shared.usage_facts import extract, identity_key
from worker.usage_reconcile import rebuild, rebuild_chunk, record_read, rollback, start_rebuild, store_source_records, promote

NOW = datetime(2026, 11, 29, 12, tzinfo=timezone.utc)
TENANT = "fictional-tenant"


def history(mid="m1", thread="t1", stamp=NOW, *, kind="userPrompt", app="BizChat", text="A fictional brief"):
    return {"id": mid, "sessionId": thread, "interactionType": kind,
        "createdDateTime": stamp.isoformat(), "appClass": "IPM.SkypeTeams.Message.Copilot." + app,
        "conversationType": "bizchat", "body": {"contentType": "text", "content": text}}


def audit(rid="a1", mid="m1", thread="t1", stamp=NOW, *, uid="u1", flag=True, host="Outlook", app="Copilot.M365Copilot"):
    return {"id": rid, "userPrincipalName": "person@strantheavy.example", "auditData": {
        "Id": rid, "OrganizationId": TENANT, "UserKey": uid, "UserId": "person@strantheavy.example",
        "Operation": "CopilotInteraction", "Workload": "Copilot", "AppIdentity": app,
        "CreationTime": stamp.isoformat(), "CopilotEventData": {
            "ThreadId": thread, "AppHost": host, "Messages": [{"Id": mid, "isPrompt": flag}]}}}


async def seed_account(session, uid="u1", *, scope=True):
    if await session.get(AppConfig, 1) is None:
        session.add(AppConfig(id=1, tenant_id=TENANT))
    session.add(EntraUser(user_id=uid, upn="person@strantheavy.example", has_copilot_license=True))
    if scope:
        session.add(UsageAccountScope(tenant_id=TENANT, user_id=uid, valid_from=NOW - timedelta(days=30),
            valid_until=NOW + timedelta(days=1), evidence="Fictional verified entitlement interval"))
    await session.commit()


async def put(session, source, records, uid="u1"):
    await store_source_records(session, source, records, tenant_id=TENANT,
                               account_id=uid if source == "history" else None, observed_at=NOW)
    await session.commit()


async def facts(session, revision):
    return list((await session.scalars(select(UsagePrompt).where(UsagePrompt.revision == revision)
                                        .order_by(UsagePrompt.identity))).all())


@pytest.mark.parametrize("order", [("history", "audit"), ("audit", "history")])
async def test_same_identity_either_order_and_repeated_references(session, order):
    await seed_account(session)
    for source in order:
        record = history() if source == "history" else audit()
        if source == "audit":
            record["auditData"]["CopilotEventData"]["Messages"] *= 3
        await put(session, source, [record, deepcopy(record)])
    revision = await rebuild(SessionLocal, chunk=1)
    rows = await facts(session, revision)
    assert len(rows) == 1 and rows[0].valid
    assert rows[0].history and rows[0].audit and rows[0].content_available
    assert rows[0].app == "Outlook" and rows[0].app_status == "App confirmed"
    assert await session.scalar(select(func.count()).select_from(UsageSourceRecord)) == 2
    assert await session.scalar(select(func.count()).select_from(UsagePromptSource)) == 4
    assert await session.scalar(select(func.count()).select_from(Message)) == 0


@pytest.mark.parametrize("app", ["SharePoint", "Edge"])
async def test_known_history_and_exact_audit_apps_preserve_counts_and_source_labels(session, app):
    await seed_account(session)
    raw_history = history(app=app)
    raw_audit = audit(host=app)
    await put(session, "history", [raw_history])
    first = await rebuild(SessionLocal, chunk=1)
    row = (await facts(session, first))[0]
    assert row.valid and row.history and not row.audit
    assert row.app == app and row.app_status == "App not confirmed"
    await put(session, "audit", [raw_audit])
    session.expire_all()
    row = (await facts(session, first))[0]
    assert row.valid and row.history and row.audit
    assert row.app == app and row.app_status == "App confirmed"
    assert await session.scalar(select(func.count()).select_from(UsagePrompt)) == 1
    report = await source_comparison(session, AppFilter())
    assert [r["app"] for r in report["apps"]] == [app]
    assert report["summary"]["combined"] == 1
    stored = list((await session.scalars(select(UsageSourceRecord).order_by(UsageSourceRecord.id))).all())
    assert [r.payload for r in stored] == [raw_history, raw_audit]
    assert await session.scalar(select(func.count()).select_from(Message)) == 0


async def test_rebuild_refuses_resuming_an_older_attribution_rule(session):
    from shared.usage_facts import RULE_VERSION
    await seed_account(session)
    await put(session, "history", [history(app="SharePoint")])
    revision = await start_rebuild(session)
    row = await session.get(UsageRevision, revision)
    row.rule_version = RULE_VERSION - 1
    await session.commit()
    with pytest.raises(ValueError, match="unsupported rule version"):
        await rebuild_chunk(session, revision, chunk=1)
    await session.rollback()
    assert await facts(session, revision) == []


async def test_collection_freezes_older_revisions_but_retains_evidence_for_fresh_rebuild(session):
    from shared.usage_facts import RULE_VERSION
    await seed_account(session)
    await put(session, "history", [history(app="SharePoint")])
    older = await rebuild(SessionLocal)
    previous = await rebuild(SessionLocal)
    for revision in (older, previous):
        row = await session.get(UsageRevision, revision)
        row.rule_version = RULE_VERSION - 1
        (await facts(session, revision))[0].app = "Unrecognised History app"
    state = await session.get(UsageControl, 1, populate_existing=True)
    state.comparison_revision, state.active_revision, state.previous_revision = older, older, previous
    state.reporting_enabled = True  # Simulate an already published older installation.
    await session.commit()
    await put(session, "audit", [audit(host="SharePoint")])
    await put(session, "history", [history("new", app="Edge")])
    session.expire_all()
    for revision in (older, previous):
        rows = await facts(session, revision)
        assert len(rows) == 1 and not rows[0].audit
        assert rows[0].app == "Unrecognised History app"
    assert await session.scalar(select(func.count()).select_from(UsageSourceRecord)) == 3
    with pytest.raises(ValueError, match="unsupported rule version"):
        await promote(session, older)
    await session.rollback()
    with pytest.raises(ValueError, match="unsupported rule version"):
        await rollback(session)
    await session.rollback()
    fresh = await rebuild(SessionLocal)
    rows = await facts(session, fresh)
    assert len(rows) == 2 and {r.app for r in rows} == {"SharePoint", "Edge"}
    assert sum(r.audit for r in rows) == 1
    state = await session.get(UsageControl, 1, populate_existing=True)
    assert state.active_revision == older and state.previous_revision == previous


async def test_audit_only_then_history_updates_same_identity_and_invalidates_both_days(session):
    await seed_account(session)
    await put(session, "audit", [audit(stamp=NOW)])
    revision = await rebuild(SessionLocal)
    before = (await facts(session, revision))[0]
    assert before.audit and not before.history and not before.content_available
    assert before.time_basis == "Audit event time"
    previous = before.identity
    await put(session, "history", [history(stamp=NOW - timedelta(days=1))])
    session.expire_all()
    after = (await facts(session, revision))[0]
    assert after.identity == previous and after.history and after.content_available
    assert after.time_basis == "History send time" and after.report_at.date() == (NOW - timedelta(days=1)).date()
    days = set((await session.scalars(select(UsageInvalidatedDay.day).where(UsageInvalidatedDay.revision == revision))).all())
    assert days == {NOW.date().isoformat(), (NOW - timedelta(days=1)).date().isoformat()}
    assert await session.scalar(select(func.count()).select_from(Message)) == 0


@pytest.mark.parametrize("flag", [None, "true", 1, {}, False])
async def test_only_boolean_true_admits_audit_prompt(session, flag):
    await seed_account(session)
    await put(session, "audit", [audit(flag=flag)])
    revision = await rebuild(SessionLocal)
    assert await facts(session, revision) == []
    candidates = list((await session.scalars(select(UsageCandidate))).all())
    assert len(candidates) == 1 and candidates[0].kind != "prompt"


async def test_product_scope_requires_application_workload_and_historical_population(session):
    await seed_account(session, scope=False)
    rows = [audit("no-scope"), audit("studio", mid="m2", app="Copilot.Studio.Agent"),
            audit("no-workload", mid="m3")]
    del rows[-1]["auditData"]["Workload"]
    await put(session, "audit", rows)
    revision = await rebuild(SessionLocal)
    assert not any(r.valid for r in await facts(session, revision))


async def test_identity_grain_keeps_people_threads_tenants_and_opaque_ids_separate(session):
    await seed_account(session)
    await seed_account(session, "u2")
    for uid in ("u1", "u2"):
        await put(session, "history", [history(mid="opaque:message", thread="opaque:one"),
                                      history(mid="opaque:message", thread="opaque:two")], uid=uid)
    await store_source_records(session, "history", [history(mid="opaque:message", thread="opaque:one")],
                               tenant_id="another-tenant", account_id="u1")
    await session.commit()
    revision = await rebuild(SessionLocal)
    rows = await facts(session, revision)
    assert len(rows) == 5 and len({r.identity for r in rows}) == 5
    assert identity_key("a:b", "c") != identity_key("a", "b:c")


async def test_upn_reassignment_requires_verified_historical_interval(session):
    await seed_account(session, "new-holder")
    record = audit(uid="person@strantheavy.example")
    await put(session, "audit", [record])
    revision = await rebuild(SessionLocal)
    assert await facts(session, revision) == []
    unresolved = (await session.scalars(select(UsageCandidate))).one()
    assert unresolved.user_id is None and unresolved.reason == "historical_account_unproven"
    session.add(UsageAccountAlias(tenant_id=TENANT, upn="person@strantheavy.example", user_id="old-holder",
        valid_from=NOW - timedelta(days=2), valid_until=NOW + timedelta(seconds=1), evidence="Verified historical mapping"))
    session.add(UsageAccountScope(tenant_id=TENANT, user_id="old-holder", valid_from=NOW - timedelta(days=2),
        valid_until=NOW + timedelta(days=1), evidence="Historic entitlement"))
    await session.commit()
    revision2 = await rebuild(SessionLocal)
    rows = await facts(session, revision2)
    assert len(rows) == 1 and rows[0].user_id == "old-holder" and rows[0].valid


async def test_conflicting_types_quarantine_but_host_conflicts_preserve_prompt(session):
    await seed_account(session)
    await put(session, "history", [history(), history(mid="m2")])
    await put(session, "audit", [audit("a1"), audit("a2", host="Word"), audit("a3", mid="m2", flag=False)])
    revision = await rebuild(SessionLocal)
    rows = {r.message_id: r for r in await facts(session, revision)}
    assert rows["m1"].valid and rows["m1"].app == "Copilot Chat" and rows["m1"].app_status == "App uncertain"
    assert not rows["m2"].valid and rows["m2"].reason == "conflicting_types"
    assert rows["m2"].app != "Outlook"


async def test_missing_thread_undated_unknown_history_and_office_are_not_guessed(session):
    await seed_account(session)
    missing_thread = audit("missing", thread=None)
    undated = audit("undated", mid="undated")
    undated["auditData"]["CreationTime"] = "not-a-date"
    await put(session, "audit", [missing_thread, undated, audit("office", mid="office", host="Office")])
    await put(session, "history", [history(mid="unknown", kind="futureType")])
    revision = await rebuild(SessionLocal)
    rows = {r.message_id: r for r in await facts(session, revision)}
    assert rows["office"].app == "Office"
    assert not rows["undated"].valid and rows["undated"].report_at is None
    assert "unknown" not in rows
    assert "thread_missing" in set((await session.scalars(select(UsageCandidate.reason))).all())


async def test_rebuild_restart_catches_new_writes_publishes_only_complete_and_repeat_is_identical(session):
    await seed_account(session)
    await put(session, "history", [history("m1"), history("m2")])
    first = await rebuild(SessionLocal)
    second = await start_rebuild(session)
    await session.commit()
    progress = await rebuild_chunk(session, second, chunk=1)
    await session.commit()
    assert progress["status"] == "building"
    assert (await session.get(UsageControl, 1, populate_existing=True)).comparison_revision == first
    await put(session, "audit", [audit("new", mid="m3")])
    await rebuild(SessionLocal, revision=second, chunk=1)
    session.expire_all()
    assert len(await facts(session, second)) == 3
    def shape(rows):
        return sorted((r.identity, r.history, r.audit, r.app, r.valid) for r in rows)
    assert shape(await facts(session, first)) == shape(await facts(session, second))
    with pytest.raises(ValueError, match="validation-only"):
        await promote(session, second)
    await session.rollback()
    assert not (await session.get(UsageControl, 1)).reporting_enabled


async def test_same_population_union_time_filters_and_nullable_unread_sources(session):
    await seed_account(session)
    await put(session, "history", [history("m1"), history("m2")])
    await put(session, "audit", [audit("a1", stamp=NOW + timedelta(hours=14)), audit("a3", mid="m3")])
    revision = await rebuild(SessionLocal)
    for source in ("history", "audit"):
        await record_read(session, tenant_id=TENANT, source=source, account_id="u1" if source == "history" else "",
            started_at=NOW - timedelta(days=1), ended_at=NOW + timedelta(days=1), fetched_at=NOW)
    await session.commit()
    report = await source_comparison(session, AppFilter(date_from=NOW.date(), date_to=NOW.date()))
    summary = report["summary"]
    assert summary == {"history": 2, "audit": 2, "both": 1, "combined": 3,
                       "history_only": 1, "audit_only": 1, "content_available": 2}
    assert report["revision"] == revision and report["mode"] == "validation_only"
    assert summary["combined"] == summary["history"] + summary["audit"] - summary["both"]
    # Validation-only does not replace legacy figures or fabricate Messages.
    p = prompt_population(AppFilter())
    assert await session.scalar(select(func.count()).select_from(p)) == 0


async def test_no_source_coverage_is_unavailable_not_zero(session):
    await seed_account(session)
    await put(session, "history", [history()])
    await rebuild(SessionLocal)
    report = await source_comparison(session, AppFilter())
    assert report["summary"]["combined"] == 1
    assert report["summary"]["audit"] is None and report["summary"]["history"] is None
    assert report["status"] == "unavailable"


@pytest.mark.parametrize("order", [("history", "audit"), ("audit", "history")])
async def test_three_history_two_audit_one_shared_counts_four_prompts(session, order):
    await seed_account(session)
    records = {
        "history": [history("shared"), history("history-one"), history("history-two"),
                    history("response", kind="aiResponse")],
        "audit": [audit("shared-event", mid="shared"), audit("audit-only-event", mid="audit-only"),
                  audit("response-event", mid="response", flag=False)],
    }
    for source in order:
        await put(session, source, records[source] + deepcopy(records[source]))
    revision = await rebuild(SessionLocal, chunk=1)
    for source in order:
        await record_read(session, tenant_id=TENANT, source=source,
            account_id="u1" if source == "history" else "", started_at=NOW - timedelta(days=1),
            ended_at=NOW + timedelta(days=1), fetched_at=NOW)
    await session.commit()
    report = await source_comparison(session, AppFilter(date_from=NOW.date(), date_to=NOW.date()))
    assert report["summary"] == {
        "history": 3, "audit": 2, "both": 1, "combined": 4,
        "history_only": 2, "audit_only": 1, "content_available": 3,
    }
    rows = {row.message_id: row for row in await facts(session, revision)}
    assert set(rows) == {"shared", "history-one", "history-two", "audit-only"}
    assert all(row.valid for row in rows.values())
    assert rows["shared"].app == "Outlook"  # Match before grouping by source app labels.
    assert not rows["audit-only"].content_available
    assert sum(row["combined"] for row in report["apps"]) == 4
    state = await session.get(UsageControl, 1, populate_existing=True)
    assert not state.reporting_enabled and state.active_revision is None

    # Later History supplies wording for the same audit-only prompt, not a fifth prompt.
    await put(session, "history", [history("audit-only")])
    report = await source_comparison(session, AppFilter(date_from=NOW.date(), date_to=NOW.date()))
    assert report["summary"] == {
        "history": 4, "audit": 2, "both": 2, "combined": 4,
        "history_only": 2, "audit_only": 0, "content_available": 4,
    }
    assert await session.scalar(select(func.count()).select_from(Message)) == 0


def test_extraction_never_uses_message_id_as_time_or_resource_identity():
    raw = audit(mid="1795999999999")
    raw["auditData"]["CreationTime"] = ""
    row = extract("audit", raw, tenant_id=TENANT, account_id="u1")[0]
    assert row["report_at"] is None
    del raw["auditData"]["CopilotEventData"]["Messages"]
    raw["auditData"]["CopilotEventData"]["AccessedResources"] = [{"Id": "m1"}]
    row = extract("audit", raw, tenant_id=TENANT, account_id="u1")[0]
    assert row["kind"] == "event" and row["identity"] is None


async def test_contradictory_boolean_flags_quarantine_matching_history(session):
    await seed_account(session)
    raw = audit()
    raw["auditData"]["CopilotEventData"]["Messages"][0]["isResponse"] = True
    await put(session, "history", [history()])
    await put(session, "audit", [raw])
    revision = await rebuild(SessionLocal)
    row = (await facts(session, revision))[0]
    assert not row.valid and row.reason == "conflicting_types"


async def test_later_history_rechecks_unresolved_stable_audit_account_without_manual_rebuild(session):
    await put(session, "audit", [audit()])
    revision = await rebuild(SessionLocal)
    assert await facts(session, revision) == []
    await put(session, "history", [history()])
    session.expire_all()
    row = (await facts(session, revision))[0]
    assert row.valid and row.history and row.audit and row.app == "Outlook"


async def test_coverage_disjoint_reads_are_partial_and_retry_retires_failure(session):
    from api.observed_usage import source_coverage
    await seed_account(session)
    await put(session, "history", [history()])
    await rebuild(SessionLocal)
    start, end = NOW.replace(hour=0) - timedelta(days=2), NOW.replace(hour=0) + timedelta(days=1)
    for lo, hi in ((start, NOW - timedelta(days=1)), (NOW, end)):
        await record_read(session, tenant_id=TENANT, source="history", account_id="u1",
                          started_at=lo, ended_at=hi, fetched_at=NOW)
    await record_read(session, tenant_id=TENANT, source="history", account_id="u1",
        started_at=start, ended_at=end, fetched_at=NOW, status="refused")
    await session.commit()
    f = AppFilter(date_from=start.date(), date_to=NOW.date())
    coverage = (await source_coverage(session, f, now=NOW))["history"]
    assert coverage["status"] == "partial" and coverage["successful_accounts"] == 0 and coverage["refused_accounts"] == 1
    await record_read(session, tenant_id=TENANT, source="history", account_id="u1",
        started_at=start - timedelta(seconds=1), ended_at=end, fetched_at=NOW)
    await session.commit()
    coverage = (await source_coverage(session, f, now=NOW))["history"]
    assert coverage["status"] == "complete" and coverage["successful_accounts"] == 1 and coverage["refused_accounts"] == 0


async def test_an_event_without_messages_is_not_an_invented_prompt_candidate(session):
    await seed_account(session)
    raw = audit()
    del raw["auditData"]["CopilotEventData"]["Messages"]
    await put(session, "audit", [raw])
    await rebuild(SessionLocal)
    report = await source_comparison(session, AppFilter())
    assert report["unresolved"]["events"] == 1
    assert report["unresolved"]["candidates"] == 0
    assert report["summary"]["combined"] == 0
