"""Researcher is one ordinary reporting app, never another copy of a prompt."""

from copy import deepcopy

import pytest
from sqlalchemy import delete, select

from api import locations, metrics, usage, usage_detail
from api.metrics import TaskFilter
from api.observed_usage import source_comparison
from api.usage import AppFilter
from shared.db import SessionLocal
from shared.models import (
    Message,
    UsageCandidate,
    UsageControl,
    UsagePrompt,
    UsageSourceRecord,
)
from shared.researcher import is_researcher_identity
from tests.test_dual_source_usage import NOW, audit, history, put, seed_account
from worker.ingest import store_messages
from worker.transforms import transform_message
from worker.usage_reconcile import rebuild

IDENTITY = "MicrosoftAgent.Researcher.P_fictional-researcher"


async def researcher_world(session, *, active=True, raw_audit=None, app="BizChat"):
    await seed_account(session)
    await seed_account(session, "u2")
    records = [history("research", app=app), history("ordinary")]
    await put(session, "history", records)
    await store_messages(session, [transform_message(r, "u1") for r in records])
    await session.commit()
    raw = raw_audit or audit("researcher", mid="research", host="Office", app=IDENTITY)
    await put(session, "audit", [raw, deepcopy(raw)])
    revision = await rebuild(SessionLocal)
    # Simulate already-published generic attribution; reads must not need a rebuild.
    for row in (await session.scalars(select(UsagePrompt))).all():
        row.app = "Copilot Chat"
        if row.message_id == "research":
            row.audit = False
    state = await session.get(UsageControl, 1, populate_existing=True)
    state.active_revision, state.reporting_enabled = (
        (revision, True) if active else (None, False)
    )
    await session.commit()
    return revision


def app_counts(report):
    return {r["app_name"]: (r["prompts"], r["conversations"]) for r in report["apps"]}


@pytest.mark.parametrize(
    "value,expected",
    [
        (IDENTITY, True),
        ("MicrosoftAgent.Researcher.", False),
        ("MicrosoftAgent.ResearcherClone.P_example", False),
        ("Researcher", False),
        ("Copilot.M365Copilot.Researcher", False),
        (None, False),
    ],
)
def test_only_explicit_researcher_namespace_is_recognised(value, expected):
    assert is_researcher_identity(value) is expected


@pytest.mark.parametrize("active", [True, False])
async def test_existing_prompt_labels_and_all_selector_sources_agree(session, active):
    await researcher_world(session, active=active)
    original_sources = list(
        (
            await session.execute(
                select(UsageSourceRecord.id, UsageSourceRecord.payload)
            )
        ).all()
    )
    original_facts = list(
        (
            await session.execute(
                select(UsagePrompt.identity, UsagePrompt.app, UsagePrompt.audit)
            )
        ).all()
    )
    report = await usage_detail.usage_detail(session, AppFilter(), today=NOW.date())
    assert app_counts(report) == {"Researcher": (1, 1), "Copilot Chat": (1, 1)}
    assert (await usage_detail.usage_options(session))["apps"] == [
        "Copilot Chat",
        "Researcher",
    ]
    assert set((await metrics.filter_options(session))["apps"]) == {
        "Researcher",
        "Copilot Chat",
    }
    assert set(await usage._app_names(session)) == {"Researcher", "Copilot Chat"}
    places = await locations.locations(
        session, f=AppFilter(), offices=[], chat_types=[]
    )
    assert places["app_options"] == ["Copilot Chat", "Researcher"]
    assert {r["name"]: r["prompts"] for r in places["app_totals"]} == {
        "Researcher": 1,
        "Copilot Chat": 1,
    }
    for app in ("Researcher", "Copilot Chat"):
        selected = await usage_detail.usage_detail(
            session, AppFilter(apps=[app]), today=NOW.date()
        )
        assert app_counts(selected) == {app: (1, 1)}
        assert (
            len(
                await metrics.tasks_table(
                    session, f=TaskFilter(cowork_only=False, apps=[app])
                )
            )
            == 1
        )
    assert (
        list(
            (
                await session.execute(
                    select(UsageSourceRecord.id, UsageSourceRecord.payload)
                )
            ).all()
        )
        == original_sources
    )
    assert (
        list(
            (
                await session.execute(
                    select(UsagePrompt.identity, UsagePrompt.app, UsagePrompt.audit)
                )
            ).all()
        )
        == original_facts
    )


async def test_researcher_source_comparison_counts_the_same_prompt_once(session):
    await researcher_world(session)
    report = await source_comparison(session, AppFilter(apps=["Researcher"]))
    assert len(report["apps"]) == 1 and report["apps"][0]["app"] == "Researcher"
    assert report["summary"]["combined"] == 1
    # Successful-read coverage is absent here, so source counts stay unavailable.
    assert report["summary"]["content_available"] == 1
    all_apps = await source_comparison(session, AppFilter())
    assert all_apps["summary"]["combined"] == 2
    assert {r["app"] for r in all_apps["apps"]} == {"Researcher", "Copilot Chat"}


@pytest.mark.parametrize(
    "change",
    [
        "user",
        "thread",
        "message",
        "tenant",
        "workload",
        "operation",
        "name_only",
        "contradiction",
        "thread_conflict",
        "numeric_flag",
        "studio_agent",
    ],
)
async def test_wrong_or_malformed_evidence_never_relabels_history(session, change):
    raw = audit("researcher", mid="research", host="Office", app=IDENTITY)
    a = raw["auditData"]
    event = a["CopilotEventData"]
    if change == "user":
        a["UserKey"] = "u2"
    elif change == "thread":
        event["ThreadId"] = "different-thread"
    elif change == "message":
        event["Messages"][0]["Id"] = "different-message"
    elif change == "tenant":
        a["OrganizationId"] = "different-fictional-tenant"
    elif change == "workload":
        a["Workload"] = "Other"
    elif change == "operation":
        a["Operation"] = "Other"
    elif change == "name_only":
        a["AppIdentity"] = "Copilot.M365Copilot"
        a["AgentName"] = "Researcher"
    elif change == "contradiction":
        event["Messages"][0]["isResponse"] = True
    elif change == "thread_conflict":
        event["Messages"][0]["ThreadId"] = "different-thread"
    elif change == "numeric_flag":
        event["Messages"][0]["isPrompt"] = 1
    elif change == "studio_agent":
        a["AgentId"] = "CopilotStudio.Declarative.fictional"
    await researcher_world(session, raw_audit=raw)
    # Earlier extraction could mask bad flags/workload behind outside scope.
    for row in (
        await session.scalars(
            select(UsageCandidate).where(UsageCandidate.source == "audit")
        )
    ).all():
        row.reason, row.product_scope = "outside_product_scope", False
    for row in (await session.scalars(select(UsagePrompt))).all():
        row.valid, row.reason = True, None
    await session.commit()
    report = await usage_detail.usage_detail(session, AppFilter(), today=NOW.date())
    assert "Researcher" not in app_counts(report)


async def test_older_outside_scope_candidate_is_rechecked_without_mutating_it(session):
    await researcher_world(session)
    candidate = (
        await session.scalars(
            select(UsageCandidate).where(UsageCandidate.source == "audit")
        )
    ).one()
    candidate.reason, candidate.product_scope = "outside_product_scope", False
    await session.commit()
    assert app_counts(
        await usage_detail.usage_detail(session, AppFilter(), today=NOW.date())
    )["Researcher"] == (1, 1)
    await session.refresh(candidate)
    assert candidate.reason == "outside_product_scope" and not candidate.product_scope


async def test_inactive_revision_evidence_and_missing_content_do_not_cross_identity(
    session,
):
    await researcher_world(session)
    await session.execute(delete(Message))
    await session.commit()
    assert app_counts(
        await usage_detail.usage_detail(session, AppFilter(), today=NOW.date())
    )["Researcher"] == (1, 1)
    candidate = (
        await session.scalars(
            select(UsageCandidate).where(UsageCandidate.source == "audit")
        )
    ).one()
    candidate.revision = "unpublished-revision"
    await session.commit()
    assert "Researcher" not in app_counts(
        await usage_detail.usage_detail(session, AppFilter(), today=NOW.date())
    )


@pytest.mark.parametrize("app", ["ProactiveChat", "PredictiveChat", "M365AdminCenter"])
async def test_excluded_history_apps_are_not_reclassified_as_researcher(session, app):
    await researcher_world(session, app=app)
    report = await usage_detail.usage_detail(session, AppFilter(), today=NOW.date())
    assert "Researcher" not in app_counts(report)
    assert sum(r["prompts"] for r in report["apps"]) == 1


async def test_researcher_filter_intersects_dates_people_and_never_widens_cowork(
    session,
):
    await researcher_world(session)
    for f in (
        AppFilter(apps=["Researcher"], users=["u2"]),
        AppFilter(apps=["Researcher"], date_from=NOW.date().replace(day=30)),
    ):
        assert (
            app_counts(await usage_detail.usage_detail(session, f, today=NOW.date()))
            == {}
        )
    assert await metrics.tasks_table(session, f=TaskFilter(apps=["Researcher"])) == []


async def test_legacy_combined_queries_accept_the_researcher_app_filter(session):
    from api import laggards

    await researcher_world(session, active=False)
    for label in ("Researcher", "No Such Copilot"):
        report = await laggards.laggards(session, f=AppFilter(apps=[label]))
        assert "summary" in report
        report = await laggards.coaching_pairs(session, f=AppFilter(apps=[label]))
        assert "summary" in report


async def test_invalid_published_identity_does_not_relabel_legacy_history(session):
    await researcher_world(session, active=False)
    row = (
        await session.scalars(
            select(UsagePrompt).where(UsagePrompt.message_id == "research")
        )
    ).one()
    row.valid, row.reason = False, "conflicting_types"
    await session.commit()
    report = await usage_detail.usage_detail(session, AppFilter(), today=NOW.date())
    assert "Researcher" not in app_counts(report)


async def test_empty_outer_agent_id_does_not_hide_nested_studio_identity(session):
    raw = audit("nested-studio", mid="research", host="Office", app=IDENTITY)
    raw["auditData"]["AgentId"] = ""
    raw["auditData"]["CopilotEventData"]["AgentId"] = (
        "CopilotStudio.Declarative.fictional"
    )
    await researcher_world(session, raw_audit=raw)
    assert "Researcher" not in app_counts(
        await usage_detail.usage_detail(session, AppFilter(), today=NOW.date())
    )


async def test_empty_outer_identity_uses_the_same_nested_fallback_as_extraction(
    session,
):
    raw = audit("nested-researcher", mid="research", host="Office", app="")
    raw["auditData"]["CopilotEventData"]["AppIdentity"] = IDENTITY
    await researcher_world(session, raw_audit=raw)
    assert app_counts(
        await usage_detail.usage_detail(session, AppFilter(), today=NOW.date())
    )["Researcher"] == (1, 1)


@pytest.mark.parametrize("conflict", ["non_prompt", "contradiction", "thread_conflict"])
async def test_old_scope_rejection_cannot_mask_conflicting_sibling_evidence(
    session, conflict
):
    from worker.usage_reconcile import record_read
    from datetime import datetime, timedelta, timezone

    await researcher_world(session)
    raw = audit("sibling", mid="research", host="Office", app=IDENTITY)
    item = raw["auditData"]["CopilotEventData"]["Messages"][0]
    if conflict == "non_prompt":
        item["isPrompt"] = False
    elif conflict == "contradiction":
        item["isResponse"] = True
    else:
        item["ThreadId"] = "different-thread"
    await put(session, "audit", [raw])
    for row in (
        await session.scalars(
            select(UsageCandidate).where(UsageCandidate.source == "audit")
        )
    ).all():
        row.reason, row.product_scope = "outside_product_scope", False
    stored = (
        await session.scalars(
            select(UsagePrompt).where(UsagePrompt.message_id == "research")
        )
    ).one()
    stored.valid, stored.reason, stored.audit, stored.app = (
        True,
        None,
        False,
        "Copilot Chat",
    )
    for source in ("history", "audit"):
        await record_read(
            session,
            tenant_id="fictional-tenant",
            source=source,
            account_id="u1" if source == "history" else "",
            started_at=NOW - timedelta(days=1),
            ended_at=NOW + timedelta(days=1),
            fetched_at=datetime.now(timezone.utc),
        )
    await session.commit()
    report = await usage_detail.usage_detail(session, AppFilter(), today=NOW.date())
    assert "Researcher" not in app_counts(report)
    comparison = await source_comparison(session, AppFilter())
    assert comparison["summary"]["combined"] == 2
    assert comparison["summary"]["audit"] == comparison["summary"]["both"] == 0
    fresh = await rebuild(SessionLocal)
    row = (
        await session.scalars(
            select(UsagePrompt).where(
                UsagePrompt.revision == fresh, UsagePrompt.message_id == "research"
            )
        )
    ).one()
    assert not row.valid and row.reason == "conflicting_types"


async def test_researcher_numeric_source_counts_with_successful_read_coverage(session):
    from worker.usage_reconcile import record_read
    from datetime import datetime, timedelta, timezone

    await researcher_world(session)
    for source in ("history", "audit"):
        await record_read(
            session,
            tenant_id="fictional-tenant",
            source=source,
            account_id="u1" if source == "history" else "",
            started_at=NOW - timedelta(days=1),
            ended_at=NOW + timedelta(days=1),
            fetched_at=datetime.now(timezone.utc),
        )
    await session.commit()
    report = await source_comparison(session, AppFilter(apps=["Researcher"]))
    assert {
        k: report["summary"][k] for k in ("history", "audit", "both", "combined")
    } == {"history": 1, "audit": 1, "both": 1, "combined": 1}
