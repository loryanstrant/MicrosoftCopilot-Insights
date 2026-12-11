"""App aliases merge before counts; existing active facts are never rewritten."""
import pytest
from sqlalchemy import select, delete

from api import metrics, locations, usage, usage_detail
from api.metrics import TaskFilter
from api.observed_usage import source_comparison
from api.usage import AppFilter
from shared.copilot_apps import REPORT_APP_ALIASES, report_app_name, report_app_sql
from shared.models import UsageControl, UsagePrompt
from tests.test_observed_broad_reports import AT, fact, world

APP = "Microsoft 365 Copilot app"


@pytest.mark.parametrize("value,label", list(REPORT_APP_ALIASES.items()) + [("Unrecognised History app", "Unrecognised History app"), ("NewApp", "NewApp")])
async def test_python_and_sql_aliases_agree(session, value, label):
    from sqlalchemy import literal
    assert report_app_name(value) == label
    assert await session.scalar(select(report_app_sql(literal(value)))) == label
    if value in REPORT_APP_ALIASES:
        assert report_app_name("  " + value.upper() + "  ") == label


async def alias_world(session):
    await world(session)
    await session.execute(delete(UsagePrompt))
    # Two aliases in one conversation must count as ONE conversation, not two.
    rows = [fact("avery", "office", "1", "Office", history=True),
            fact("avery", "office", "2", "M365 Copilot App", history=True),
            fact("blake", "office2", "1", "M365App", history=True),
            fact("avery", "mail", "1", "Outlook", history=True),
            fact("avery", "mail", "2", "Outlook side pane", history=True),
            fact("avery", "edge", "1", "Edge", history=True),
            fact("dana", "excluded", "1", "Unrecognised History app", history=True, eligible=False)]
    session.add_all(rows)
    state = await session.get(UsageControl, 1)
    state.comparison_revision = "ready"
    await session.commit()
    return {row.identity: row.app for row in rows}


async def test_existing_active_apps_merge_before_distinct_counts_and_filters(session):
    original = await alias_world(session)
    report = await usage_detail.usage_detail(session, AppFilter(), today=AT.date())
    by_app = {row["app_name"]: row for row in report["apps"]}
    assert set(by_app) == {APP, "Outlook", "Edge"}
    assert (by_app[APP]["prompts"], by_app[APP]["conversations"], by_app[APP]["users"]) == (3, 2, 2)
    assert (by_app["Outlook"]["prompts"], by_app["Outlook"]["conversations"]) == (2, 1)
    for alias in ("Office", "M365App", "M365 Copilot App", APP):
        filtered = await usage_detail.usage_detail(session, AppFilter(apps=[alias]), today=AT.date())
        assert [(r["app_name"], r["prompts"], r["conversations"]) for r in filtered["apps"]] == [(APP, 3, 2)]
    for alias in ("Outlook", "Outlook side pane", "OutlookSidePane"):
        filtered = await usage_detail.usage_detail(session, AppFilter(apps=[alias]), today=AT.date())
        assert [(r["app_name"], r["prompts"], r["conversations"]) for r in filtered["apps"]] == [("Outlook", 2, 1)]
    options = await usage_detail.usage_options(session)
    assert options["apps"] == ["Edge", APP, "Outlook"]
    # Querying does not mutate the source facts or need a rebuild.
    assert dict((await session.execute(select(UsagePrompt.identity, UsagePrompt.app))).all()) == original


async def test_conversations_and_comparison_share_merged_labels(session):
    await alias_world(session)
    table = await metrics.tasks_table(session, f=TaskFilter(cowork_only=False))
    assert {r["conversation_id"]: r["app_name"] for r in table} == {
        "canonical:avery:office": APP, "canonical:blake:office2": APP,
        "canonical:avery:mail": "Outlook", "canonical:avery:edge": "Edge",
        "canonical:dana:excluded": "Unrecognised History app"}
    assert set((await metrics.filter_options(session))["apps"]) == {APP, "Outlook", "Edge", "Unrecognised History app"}
    broad = await usage.usage_report(session, f=AppFilter())
    assert broad["summary"]["prompts"] == 7  # Broader report still includes known excluded classes.
    places = await locations.locations(session, f=AppFilter(), offices=[], chat_types=[])
    assert {r["name"]: (r["prompts"], r["conversations"]) for r in places["app_totals"]} == {
        APP: (3, 2), "Outlook": (2, 1), "Edge": (1, 1)}
    assert places["teams_locations"] == []  # A known app never fabricates a context.
    report = await source_comparison(session, AppFilter())
    assert report["summary"]["combined"] == 7
    assert {r["app"]: r["combined"] for r in report["apps"]} == {
        APP: 3, "Outlook": 2, "Edge": 1, "Unrecognised History app": 1}
    filtered = await source_comparison(session, AppFilter(apps=["Office"]))
    assert filtered["summary"]["combined"] == 3


async def test_history_fallback_uses_same_aliases_without_changing_raw_classes(session):
    from tests.test_locations import message
    from worker.ingest import store_messages
    from shared.models import Message

    await store_messages(session, [message("office", "1", "u1", "Office", "appchat"),
        message("office2", "1", "u1", "M365App", "appchat"),
        message("mail", "1", "u1", "OutlookSidePane", "appchat")])
    await session.commit()
    detail = await usage_detail.usage_detail(session, AppFilter(), today=AT.date())
    assert {r["app_name"]: r["prompts"] for r in detail["apps"]} == {APP: 2, "Outlook": 1}
    places = await locations.locations(session, f=AppFilter(apps=[APP]), offices=[], chat_types=[])
    assert {r["name"]: r["prompts"] for r in places["app_totals"]} == {APP: 2}
    for alias in ("Office", APP):
        table = await metrics.tasks_table(session, f=TaskFilter(cowork_only=False, apps=[alias]))
        assert len(table) == 2 and {r["app_name"] for r in table} == {APP}
    assert {m.app_class for m in (await session.scalars(select(Message))).all()} == {
        "IPM.SkypeTeams.Message.Copilot.Office", "IPM.SkypeTeams.Message.Copilot.M365App",
        "IPM.SkypeTeams.Message.Copilot.OutlookSidePane"}


async def test_ingested_history_aliases_keep_groups_when_combined_reporting_activates(session):
    from api.observed_usage import prompt_population
    from shared.db import SessionLocal
    from shared.models import Message
    from tests.test_dual_source_usage import history, audit, put, seed_account, NOW
    from worker.ingest import store_messages
    from worker.transforms import transform_message
    from worker.usage_reconcile import rebuild

    await seed_account(session)
    raw = [history("1", thread="office", app="Office"),
           history("2", thread="office", app="M365App"),
           history("1", thread="mail", app="OutlookSidePane"),
           history("2", thread="mail", app="Outlook")]
    await put(session, "history", raw)
    await store_messages(session, [transform_message(r, "u1") for r in raw])
    await session.commit()
    before = await usage_detail.usage_detail(session, AppFilter(), today=NOW.date())
    expected = {APP: (2, 1), "Outlook": (2, 1)}
    shape = lambda report: {r["app_name"]: (r["prompts"], r["conversations"]) for r in report["apps"]}
    assert shape(before) == expected
    revision = await rebuild(SessionLocal)
    state = await session.get(UsageControl, 1, populate_existing=True)
    state.active_revision, state.reporting_enabled = revision, True
    await session.commit()
    assert shape(await usage_detail.usage_detail(session, AppFilter(), today=NOW.date())) == expected
    for label in (APP, "Outlook"):
        report = await source_comparison(session, AppFilter(apps=[label]))
        assert report["summary"]["combined"] == 2
        assert [r["app"] for r in report["apps"]] == [label]
    # The safe stored bucket survives; report reads did not rewrite attribution.
    assert (await session.scalar(select(UsagePrompt).where(UsagePrompt.revision == revision,
        UsagePrompt.thread_id == "office", UsagePrompt.message_id == "1"))).app == "Unrecognised History app"
    # Metadata-only attribution can still resolve the alias without prompt text.
    await session.execute(delete(Message))
    await session.commit()
    p = prompt_population(AppFilter())
    assert sorted((await session.scalars(select(p.c.app))).all()) == sorted([APP, APP, "Outlook", "Outlook"])
    # New audit evidence is stronger than a History alias, and must still win.
    await put(session, "audit", [audit("word-host", mid="1", thread="office", host="Word")])
    report = await source_comparison(session, AppFilter())
    assert {r["app"]: r["combined"] for r in report["apps"]} == {APP: 1, "Outlook": 2, "Word": 1}
    # Invalid identities stay diagnostics; their alias filter uses the same projection.
    invalid = history("no-time", thread="bad-office", app="Office")
    invalid["createdDateTime"] = None
    await put(session, "history", [invalid])
    report = await source_comparison(session, AppFilter(apps=[APP]))
    assert report["summary"]["combined"] == 1
    assert report["unresolved"]["candidates"] == 1
