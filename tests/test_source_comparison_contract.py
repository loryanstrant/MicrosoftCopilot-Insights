"""Fictional comparison API contract and eligibility-uncertainty regressions."""
from datetime import timedelta
from uuid import UUID

import httpx
import pytest
import pytest_asyncio
from sqlalchemy import delete, event

from api.observed_usage import source_comparison
from api.usage import AppFilter
from shared.models import UsageReportScope
from tests.test_dual_source_usage import NOW, TENANT, audit, history, put
from tests.test_observed_usage_reports import active_world


@pytest.mark.parametrize("raw,label", [
    ("Whiteboard", "Whiteboard"), ("Stream", "Stream"),
    ("OfficeCopilotNotebook", "Copilot Workspaces"), ("codechat", "Copilot Code"),
])
def test_known_app_aliases_share_history_and_exact_host_taxonomy(raw, label):
    from shared.copilot_apps import app_class
    from shared.usage_facts import history_app, host_app
    assert history_app(app_class(raw)) == label
    assert host_app(raw) == label
    assert history_app(app_class(raw.upper())) == label
    assert host_app(raw.upper()) == label


async def test_gap_counts_filtered_valid_identities_not_repeated_evidence(session):
    await active_world(session)
    await session.execute(delete(UsageReportScope))
    await session.commit()
    await put(session, "audit", [audit("repeated", mid="m3", thread="t2", uid="u2", host="Planner")])
    report = await source_comparison(session, AppFilter(apps=["Planner"], users=["u2"],
        date_from=NOW.date(), date_to=NOW.date()))
    assert report["report_eligibility_gap"] == 1
    assert report["summary"]["combined"] == 1
    assert report["unresolved"] == {"events": 0, "candidates": 0, "reasons": []}
    assert isinstance(report["revision"], str)
    assert str(UUID(report["revision"])) == report["revision"]
    assert report["app_options"] == ["Planner"]  # person/date filters are retained
    assert (await source_comparison(session, AppFilter(apps=["Word"])))["report_eligibility_gap"] == 0
    assert (await source_comparison(session, AppFilter(users=["u1"])))["report_eligibility_gap"] == 0
    assert (await source_comparison(session, AppFilter(date_from=(NOW + timedelta(days=1)).date())))["report_eligibility_gap"] == 0
    # The app picker is derived before the selected app filter, not from active reports.
    assert (await source_comparison(session, AppFilter(apps=["Word"])))["app_options"] == ["Outlook", "Planner", "Word"]


async def test_known_report_exclusions_are_not_identity_diagnostics_or_gaps(session):
    await active_world(session)
    proof = await session.get(UsageReportScope, (TENANT, "u2", "t2", "m3"))
    proof.eligible = False
    await session.commit()
    before = await source_comparison(session, AppFilter())
    for i, app in enumerate(("ProactiveChat", "PredictiveChat", "M365AdminCenter")):
        await put(session, "history", [history(mid=f"excluded-{i}", app=app)])
    report = await source_comparison(session, AppFilter())
    assert report["summary"]["combined"] == 6
    assert report["report_eligibility_gap"] == 0
    assert report["unresolved"] == before["unresolved"]
    from api import locations, usage_detail
    strict = await usage_detail.usage_detail(session, AppFilter(), today=NOW.date())
    places = await locations.locations(session, f=AppFilter(), offices=[], chat_types=[])
    assert sum(row["prompts"] for row in strict["apps"]) == 2
    assert sum(row["prompts"] for row in places["app_totals"]) == 2


async def test_stale_proof_is_a_scope_gap_without_invalidating_prompt_identity(session):
    await active_world(session)
    proof = await session.get(UsageReportScope, (TENANT, "u2", "t2", "m3"))
    proof.checked_at = NOW - timedelta(days=365)
    await session.commit()
    report = await source_comparison(session, AppFilter(apps=["Planner"]))
    assert report["summary"]["combined"] == 1
    assert report["report_eligibility_gap"] == 1
    assert report["unresolved"] == {"events": 0, "candidates": 0, "reasons": []}


@pytest.mark.parametrize("different", ["tenant_id", "user_id", "thread_id", "message_id"])
async def test_scope_join_requires_complete_identity_and_preserves_prompt_totals(session, different):
    from datetime import datetime, timezone
    from shared.db import engine

    await active_world(session)
    await session.execute(delete(UsageReportScope))
    key = dict(tenant_id=TENANT, user_id="u2", thread_id="t2", message_id="m3")
    other = dict(key)
    other[different] = "other-fictional-identity"
    checked = datetime.now(timezone.utc) + timedelta(seconds=1)
    session.add(UsageReportScope(**other, eligible=True, evidence="Fictional unrelated proof", checked_at=checked))
    await session.commit()
    statements = []

    def capture(conn, cursor, statement, parameters, context, many):
        if "GROUP BY observed_prompts.app" in statement:
            statements.append(statement)

    event.listen(engine.sync_engine, "before_cursor_execute", capture)
    try:
        missing = await source_comparison(session, AppFilter())
    finally:
        event.remove(engine.sync_engine, "before_cursor_execute", capture)
    assert missing["report_eligibility_gap"] == 1
    assert missing["summary"]["combined"] == 3
    assert len(statements) == 1
    assert "EXISTS (SELECT 1 \nFROM usage_report_scope" not in statements[0]

    # A proven exclusion is known; only missing, blank or stale proof is a gap.
    proof = UsageReportScope(**key, eligible=False, evidence="Fictional known exclusion", checked_at=checked)
    session.add(proof)
    await session.commit()
    known = await source_comparison(session, AppFilter())
    assert known["report_eligibility_gap"] == 0
    assert known["summary"] == missing["summary"]
    proof.evidence = ""
    await session.commit()
    blank = await source_comparison(session, AppFilter())
    assert blank["report_eligibility_gap"] == 1
    assert blank["summary"] == missing["summary"]
    from shared.models import AppConfig
    config = await session.get(AppConfig, 1)
    proof.evidence, proof.checked_at = "Fictional boundary proof", config.updated_at
    await session.commit()
    boundary = await source_comparison(session, AppFilter())
    assert boundary["report_eligibility_gap"] == 0
    assert boundary["summary"] == missing["summary"]


@pytest_asyncio.fixture
async def comparison_client(monkeypatch):
    from api import observed_usage
    from api.auth import require_org_view
    from api.main import app
    from shared.copilot_apps import usage_app_label

    calls = []

    async def report(session, filters):
        calls.append(filters)
        counts = {"history": 4, "audit": 3, "both": 2, "combined": 5,
                  "history_only": 2, "audit_only": 1, "content_available": 4}
        rows = [{"app": value, "label": usage_app_label(value), **counts} for value in (
            "codechat", "officecopilotnotebook", "Microsoft 365 Copilot", "Word")]
        return {"summary": counts, "apps": rows, "mode": "validation_only", "revision": "opaque-revision"}

    monkeypatch.setattr(observed_usage, "source_comparison", report)
    previous = dict(app.dependency_overrides)
    app.dependency_overrides[require_org_view] = lambda: None
    try:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            yield client, calls
    finally:
        app.dependency_overrides.clear()
        app.dependency_overrides.update(previous)


async def test_csv_matches_display_alias_and_raw_name_without_repartitioning_counts(comparison_client):
    client, calls = comparison_client
    for search, expected in (("copilot code", "Copilot Code"), ("codechat", "Copilot Code"),
                             ("WORKSPACES", "Copilot Workspaces"), ("officecopilotnotebook", "Copilot Workspaces"),
                             ("microsoft 365 copilot app", "Microsoft 365 Copilot app")):
        response = await client.get("/metrics/source-comparison.csv", params={"search": search,
            "source_status": "audit_only", "department": "Fictional department", "app": "Word"})
        assert response.status_code == 200, response.text
        rows = response.text.strip().splitlines()
        assert len(rows) == 2 and rows[1].startswith(f"{expected},4,3,2,5,2,1,4,")
        assert calls[-1].apps == ["Word"] and calls[-1].departments == ["Fictional department"]


async def test_csv_rejects_unknown_status_and_unsupported_comparison_filters(comparison_client):
    client, calls = comparison_client
    for params in ({"source_status": "invalid"}, {"kind": "scheduled"}, {"chat_type": "Work"}, {"context": "App"}):
        response = await client.get("/metrics/source-comparison.csv", params=params)
        assert response.status_code == 422, response.text
    assert not calls
