"""Fictional app evidence across the History reports and validation view."""
from datetime import timedelta

from api.locations import locations
from api.observed_usage import source_comparison
from api.usage import AppFilter
from api.usage_detail import usage_detail
from shared.db import SessionLocal
from tests.test_dual_source_usage import NOW, audit, history, put, seed_account
from worker.ingest import store_messages
from worker.transforms import transform_message
from worker.usage_reconcile import rebuild


def event(rid, host, **kwargs):
    raw = audit(rid, host=host, **kwargs)
    del raw["auditData"]["CopilotEventData"]["Messages"]
    return raw


async def test_host_filters_separate_events_from_prompts_and_preserve_history(session):
    await seed_account(session)
    prompts = [history(text=""), history(mid="m2", app="Teams", text="")]
    await store_messages(session, [transform_message(row, "u1") for row in prompts])
    await put(session, "history", prompts)
    await put(session, "audit", [
        audit("p1", host="Planner"), audit("p2", host="Planner"),
        audit("same", mid="m2", host="Teams"),
        audit("reply", mid="m3", flag=False, host="Word"),
        event("only", "VivaEngage"), event("only", "VivaEngage"),
        event("unknown", "private.invalid/Word"), event("other", "Excel", app="Other"),
    ])
    await rebuild(SessionLocal)
    f = AppFilter(date_from=NOW.date(), date_to=NOW.date())
    report = await source_comparison(session, f)
    assert report["mode"] == "validation_only"
    assert report["summary"]["combined"] == 2
    assert report["summary"]["audit"] is None  # no successful read bounds
    assert report["app_options"] == ["Planner", "Teams", "Viva Engage"]
    assert report["event_hosts"] == [{"app": "Viva Engage", "events": 1}]
    assert "private.invalid" not in str(report)
    assert report["unresolved"]["candidates"] == 0
    assert {r["app"]: r["combined"] for r in report["apps"]} == {"Planner": 1, "Teams": 1}
    selected = await source_comparison(session, AppFilter(apps=["Viva Engage"]))
    assert selected["unresolved"]["events"] == 1
    assert selected["event_hosts"] == report["event_hosts"]
    assert selected["apps"] == [] and selected["summary"]["combined"] == 0
    for cut in (AppFilter(users=["other"]), AppFilter(date_from=NOW.date() + timedelta(days=1)),
                AppFilter(apps=["Planner"])):
        assert not (await source_comparison(session, cut))["event_hosts"]
    usage = await usage_detail(session, f, today=NOW.date())
    places = await locations(session, f=f, offices=[], chat_types=[])
    assert {r["app_name"]: r["prompts"] for r in usage["apps"]} == {"Copilot Chat": 1, "Teams": 1}
    assert {r["name"]: r["prompts"] for r in places["app_totals"]} == {"Copilot Chat": 1, "Teams": 1}


async def test_app_totals_need_no_chat_type_or_inferred_teams_context(session):
    await seed_account(session)
    rows = [dict(history(mid=str(i), app=app, text=""), conversationType="appchat")
            for i, app in enumerate(("planner", "Planner", "Teams", "VivaEngage", "OneNote"))]
    await store_messages(session, [transform_message(row, "u1") for row in rows])
    await session.commit()
    places = await locations(session, f=AppFilter(), offices=[], chat_types=[])
    assert places["apps"] == places["teams_locations"] == []
    assert {r["name"]: (r["prompts"], r["conversations"]) for r in places["app_totals"]} == {
        "Planner": (2, 1), "Teams": (1, 1), "Viva Engage": (1, 1), "OneNote": (1, 1)}
