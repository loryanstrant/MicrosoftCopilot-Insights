"""Real role dependencies and privacy on the aggregate-only comparison."""
from datetime import datetime, timedelta, timezone
import csv
import io

import httpx
import pytest
import pytest_asyncio
from sqlalchemy import select

from api.auth import create_access_token
from shared.db import SessionLocal
from shared.models import AppConfig, AppUser, EntraUser, UsageAccountScope
from worker.usage_reconcile import rebuild, record_read, store_source_records

STAMP = datetime(2026, 11, 25, 9, tzinfo=timezone.utc)
TENANT = "fictional-tenant"
OWNER = "fictional-owner"
UPN = "owner@strantheavy.example"
WORDING = "Fictional restricted prompt wording"
FILE_URL = "https://strantheavy.example/restricted-file"
PATHS = ("/metrics/source-comparison", "/metrics/source-comparison.csv")


@pytest_asyncio.fixture
async def client(session):
    from api.main import app

    session.add(AppConfig(id=1, tenant_id=TENANT))
    session.add(EntraUser(user_id=OWNER, upn=UPN, display_name="Fictional owner"))
    session.add(UsageAccountScope(
        tenant_id=TENANT, user_id=OWNER, valid_from=STAMP - timedelta(days=1),
        valid_until=STAMP + timedelta(days=1), evidence="Fictional entitlement interval",
    ))
    for view in ("user", "exec", "org", "reader", "admin"):
        session.add(AppUser(
            username=f"comparison-{view}", password_hash="unused-in-token-tests",
            role="admin" if view == "admin" else "viewer",
            view_scope=None if view == "admin" else view,
            persona_user_id=None if view == "admin" else OWNER,
        ))
    await session.commit()
    raw_history = {
        "id": "raw-message-one", "sessionId": "raw-thread-one",
        "interactionType": "userPrompt", "createdDateTime": STAMP.isoformat(),
        "appClass": "IPM.SkypeTeams.Message.Copilot.BizChat",
        "conversationType": "bizchat",
        "body": {"contentType": "text", "content": WORDING},
    }
    raw_audit = {"id": "raw-audit-one", "auditData": {
        "Id": "raw-audit-one", "OrganizationId": TENANT, "UserKey": OWNER,
        "UserId": UPN, "Operation": "CopilotInteraction", "Workload": "Copilot",
        "AppIdentity": "Copilot.M365Copilot", "CreationTime": STAMP.isoformat(),
        "CopilotEventData": {
            "ThreadId": "raw-thread-one", "AppHost": "Outlook",
            "Messages": [{"Id": "raw-message-one", "isPrompt": True},
                         {"Id": "raw-message-two", "isPrompt": True}],
            "AccessedResources": [{"Id": FILE_URL}],
        },
    }}
    await store_source_records(session, "history", [raw_history], tenant_id=TENANT,
                               account_id=OWNER, observed_at=STAMP)
    await store_source_records(session, "audit", [raw_audit], tenant_id=TENANT,
                               observed_at=STAMP)
    for source in ("history", "audit"):
        await record_read(
            session, tenant_id=TENANT, source=source,
            account_id=OWNER if source == "history" else "",
            started_at=STAMP - timedelta(days=1), ended_at=STAMP + timedelta(days=1),
            fetched_at=STAMP,
        )
    await session.commit()
    await rebuild(SessionLocal)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as c:
        yield c


def test_safe_app_labels_preserve_previously_verified_copilot_apps():
    from shared.usage_facts import history_app, host_app

    for suffix, label in (("Whiteboard", "Whiteboard"), ("Stream", "Stream"),
                          ("OfficeCopilotNotebook", "Copilot Workspaces"),
                          ("codechat", "Copilot Code"), ("M365App", "M365 Copilot App")):
        assert history_app("IPM.SkypeTeams.Message.Copilot." + suffix) == label
    assert host_app("Whiteboard") == "Whiteboard"
    assert host_app("Stream") == "Stream"
    assert host_app(UPN) is None and host_app(FILE_URL) is None


def headers(view):
    return {"Authorization": "Bearer " + create_access_token(f"comparison-{view}", "viewer")}


@pytest.mark.parametrize("view,expected", [("user", 403), ("exec", 403),
                                         ("org", 200), ("reader", 200), ("admin", 403)])
async def test_comparison_and_export_use_organisation_access(client, view, expected):
    for path in PATHS:
        response = await client.get(path, headers=headers(view))
        assert response.status_code == expected, (view, path, response.text)


async def test_comparison_and_export_require_authentication(client):
    for path in PATHS:
        assert (await client.get(path)).status_code == 401


@pytest.mark.parametrize("view", ["org", "reader"])
async def test_no_role_receives_raw_evidence_through_aggregate_endpoints(client, view):
    response = await client.get(PATHS[0], headers=headers(view))
    assert response.status_code == 200
    report = response.json()
    assert report["mode"] == "validation_only"
    assert report["summary"]["combined"] == 2
    assert report["summary"]["content_available"] == 1
    assert [row["app"] for row in report["apps"]] == ["Outlook"]
    for path in PATHS:
        text = (await client.get(path, headers=headers(view))).text
        for restricted in (WORDING, FILE_URL, UPN, OWNER, "raw-message-one", "raw-thread-one", "raw-audit-one"):
            assert restricted not in text, (path, restricted)


@pytest.mark.parametrize("parameter,value", [("kind", "typed"), ("chat_type", "Work"), ("context", "App")])
async def test_unsupported_carried_filters_are_rejected_for_report_and_export(client, parameter, value):
    for path in PATHS:
        response = await client.get(path, headers=headers("org"), params={parameter: value})
        assert response.status_code == 422, (path, parameter, response.text)


async def test_foreign_tenant_history_does_not_enter_configured_comparison(client, session):
    await store_source_records(session, "history", [{
        "id": "foreign-message", "sessionId": "foreign-thread",
        "interactionType": "userPrompt", "createdDateTime": STAMP.isoformat(),
        "appClass": "IPM.SkypeTeams.Message.Copilot.Word",
        "body": {"content": WORDING},
    }], tenant_id="another-fictional-tenant", account_id=OWNER, observed_at=STAMP)
    await session.commit()
    response = await client.get(PATHS[0], headers=headers("org"))
    assert response.status_code == 200
    assert response.json()["summary"]["combined"] == 2
    assert [row["app"] for row in response.json()["apps"]] == ["Outlook"]


@pytest.mark.parametrize("host", [UPN, FILE_URL])
async def test_unknown_raw_hosts_cannot_leak_through_app_labels(client, session, host):
    await store_source_records(session, "audit", [{"id": "unrecognised-host-event", "auditData": {
        "Id": "unrecognised-host-event", "OrganizationId": TENANT, "UserKey": OWNER,
        "Operation": "CopilotInteraction", "Workload": "Copilot",
        "AppIdentity": "Copilot.M365Copilot", "CreationTime": STAMP.isoformat(),
        "CopilotEventData": {"ThreadId": "unrecognised-host-thread", "AppHost": host,
                             "Messages": [{"Id": "unrecognised-host-message", "isPrompt": True}]},
    }}], tenant_id=TENANT, observed_at=STAMP)
    await session.commit()
    for path in PATHS:
        response = await client.get(path, headers=headers("org"))
        assert response.status_code == 200
        assert host not in response.text


@pytest.mark.parametrize("params", [{"search": "no-such-app"}, {"source_status": "history_only"}])
async def test_csv_uses_the_same_app_search_and_source_selection_as_the_table(client, params):
    response = await client.get(PATHS[1], headers=headers("org"), params=params)
    assert response.status_code == 200
    rows = list(csv.reader(io.StringIO(response.content.decode("utf-8-sig"))))
    assert len(rows) == 1, rows
    assert rows[0][0] == "App"


@pytest.mark.parametrize("params", [{"search": "x" * 257}, {"source_status": "not-a-source"}])
async def test_csv_rejects_invalid_local_table_filters(client, params):
    response = await client.get(PATHS[1], headers=headers("org"), params=params)
    assert response.status_code == 422


async def test_removing_reporting_access_revokes_export_immediately(client, session):
    token = headers("org")
    assert (await client.get(PATHS[1], headers=token)).status_code == 200
    account = await session.scalar(select(AppUser).where(AppUser.username == "comparison-org"))
    account.view_scope = None
    await session.commit()
    for path in PATHS:
        assert (await client.get(path, headers=token)).status_code == 403
