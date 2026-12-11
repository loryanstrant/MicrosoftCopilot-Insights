"""Legacy location charts, driven through the real interaction store."""
from datetime import date

import pytest
from httpx import ASGITransport, AsyncClient

from api.auth import require_org_view
from api.locations import locations
from api.main import app
from api.usage import AppFilter
from shared.copilot_apps import app_class
from shared.models import ConversationInsight, EntraUser
from worker.ingest import store_messages
from worker.transforms import transform_message

START = date(2026, 11, 10)


def message(session_id, message_id, user, app, kind, contexts=None, *, when=None):
    raw = {
        "id": message_id,
        "sessionId": session_id,
        "interactionType": "userPrompt",
        "createdDateTime": when or "2026-11-10T23:59:00Z",
        "appClass": app_class(app),
        "conversationType": kind,
        "body": {"content": "Private example text", "contentType": "text"},
    }
    if contexts is not None:
        raw["contexts"] = contexts
    return transform_message(raw, user)


def context(kind, url):
    return {"contextType": kind, "contextReference": url}


async def seed_locations(session):
    session.add_all([
        EntraUser(user_id="u1", display_name="Demo One", upn="first@strantheavy.example",
                  department="Design", office_location=" Sydney ", manager_id="m1"),
        EntraUser(user_id="u2", display_name="Demo Two", email="second@strantheavy.example",
                  department="Product", office_location="Perth", manager_id="m2"),
        EntraUser(user_id="u3", office_location=" "),
    ])
    sharepoint = context("TeamsChannel", "https://sample.sharepoint.com/sites/PrivateProject")
    onedrive = context("TeamsMeeting", "https://sample-my.sharepoint.com/personal/PrivatePerson")
    await session.flush()
    await store_messages(session, [
        message("work", "0", "u1", "BizChat", "bizchat", [onedrive], when="2026-11-09T23:59:59Z"),
        message("work", "1", "u1", "BizChat", "bizchat", [sharepoint, onedrive], when="2026-11-10T00:00:00Z"),
        message("work", "2", "u1", "BizChat", "bizchat", [sharepoint]),
        message("work", "3", "u1", "BizChat", "bizchat", [context("TeamsChat", None)]),
        message("work", "4", "u1", "BizChat", "bizchat", [onedrive], when="2026-11-11T00:00:00Z"),
        # There used to be a reply here, to show it added nothing to a bucket.
        # Replies are no longer stored at all, so the transformer discards one
        # before this point (proven in ``tests/test_transforms.py``) and these
        # counts are unchanged — they only ever counted prompts.
        message("web", "1", "u2", "WebChat", None, [onedrive]),
        message("temp", "1", "u1", "PrivateChat", None, [context("unknown", "https://example.invalid/sharepoint.com")]),
        message("word", "1", "u1", "Word", "appchat", [context("unknown", "https://sample.sharepoint.com.evil.invalid/")]),
        message("word", "2", "u1", "Word", "AppChat", []),
        message("unlisted", "1", "u4", "NewApp", "newchat"),
        message("test", "1", "u1", "BizChat", "bizchat", [onedrive]),
        message("test-only-app", "1", "u1", "Planner", "appchat"),
    ])
    session.add_all([
        ConversationInsight(conversation_id="test", excluded=True),
        ConversationInsight(conversation_id="test-only-app", excluded=True),
    ])
    await session.commit()


def counts(rows, dimension="name"):
    return {r[dimension]: (r["prompts"], r["conversations"]) for r in rows}


@pytest.mark.asyncio
async def test_location_buckets_read_first_prompt_context_only_and_count_documented_utc_days(session):
    await seed_locations(session)
    report = await locations(session, f=AppFilter(date_from=START, date_to=START), offices=[], chat_types=[])
    assert counts(report["conversation_locations"]) == {"Chat": (6, 4), "App": (2, 1)}
    assert counts(report["teams_locations"]) == {"Channel": (2, 1), "Chat": (1, 1), "Meeting": (1, 1)}
    assert counts(report["file_locations"]) == {"SharePoint": (2, 1), "OneDrive": (1, 1)}
    chat_rows = [row for row in report["apps"] if row["name"] == "Copilot Chat"]
    assert counts(chat_rows, "chat_type") == {"Work": (3, 1), "Web": (1, 1), "Temporary": (1, 1)}
    assert {row["name"] for row in report["apps"]} == {"Copilot Chat"}
    assert report["app_options"] == ["Copilot Chat", "NewApp", "Word"]
    assert counts(report["app_totals"]) == {"Copilot Chat": (5, 3), "Word": (2, 1), "NewApp": (1, 1)}
    assert report["offices"] == ["Perth", "Sydney"]
    assert "Private" not in str(report)


@pytest.mark.asyncio
async def test_location_slicers_intersect_with_shared_filters_and_never_mislabel_unknown_context(session):
    await seed_locations(session)
    f = AppFilter(date_from=START, date_to=START, users=["u1"], departments=["Design"], managers=["m1"], apps=["Copilot Chat"])
    report = await locations(session, f=f, offices=["Sydney"], chat_types=["Work", "Web"])
    assert counts(report["apps"], "chat_type") == {"Work": (3, 1)}
    assert counts(report["conversation_locations"]) == {"Chat": (3, 1)}
    assert counts(report["teams_locations"]) == {"Channel": (2, 1), "Chat": (1, 1)}
    assert counts(report["file_locations"]) == {"SharePoint": (2, 1)}
    missing = await locations(session, f=AppFilter(), offices=["Sydney"], chat_types=["Temporary"])
    assert counts(missing["apps"], "chat_type") == {"Temporary": (1, 1)}
    assert missing["teams_locations"] == missing["file_locations"] == []
    empty = await locations(session, f=f, offices=["Perth"], chat_types=[])
    assert empty["apps"] == empty["conversation_locations"] == []
    assert empty["offices"] == ["Perth", "Sydney"]


@pytest.mark.asyncio
async def test_locations_route_requires_org_access_and_validates_chat_type(session):
    await seed_locations(session)
    path = "/metrics/where-used/locations"
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver") as client:
        assert (await client.get(path)).status_code == 401
        app.dependency_overrides[require_org_view] = lambda: None
        try:
            bad = await client.get(path, params={"chat_type": "not-a-chat-type"})
            assert bad.status_code == 422
            normal = await client.get(path)
            assert normal.status_code == 200, normal.text
            assert "Planner" not in normal.json()["app_options"]
            with_tests = await client.get(path, params={"include_excluded": "true", "app": "Planner"})
            assert with_tests.status_code == 200, with_tests.text
            assert "Planner" in with_tests.json()["app_options"]
            assert counts(with_tests.json()["app_totals"]) == {"Planner": (1, 1)}
            selected = await client.get(path, params=[("office", "Perth"), ("chat_type", "Web"), ("chat_type", "Work"), ("user_search", "SECOND@strantheavy")])
            assert selected.status_code == 200, selected.text
            assert counts(selected.json()["apps"], "chat_type") == {"Web": (1, 1)}
            old = await client.get("/metrics/where-used/offices.csv")
            assert old.status_code == 200
            assert old.text.startswith("\ufeffOffice,People who used Copilot,")
            assert ",Conversations,Conversations per person,Prompts," in old.text.splitlines()[0]
        finally:
            app.dependency_overrides.pop(require_org_view)


@pytest.mark.asyncio
async def test_fresh_demo_populates_both_location_charts(session):
    from scripts.seed_demo import seed

    await seed(reset=True)
    report = await locations(session, f=AppFilter(), offices=[], chat_types=[])
    assert set(counts(report["teams_locations"])) == {"Chat", "Channel", "Meeting"}
    assert set(counts(report["file_locations"])) == {"OneDrive", "SharePoint"}
    assert all(r["prompts"] > 0 for r in report["teams_locations"] + report["file_locations"])


@pytest.mark.asyncio
async def test_location_search_composes_with_office_and_prompt_app(session):
    await seed_locations(session)
    f = AppFilter(date_from=START, date_to=START, apps=["Word"])
    for text in ("DEMO ONE", "first@strantheavy"):
        report = await locations(session, f=f, offices=["Sydney"], chat_types=[], user_search=text)
        assert counts(report["conversation_locations"]) == {"App": (2, 1)}
        assert report["apps"] == []  # Word/AppChat has no Reporter chat type.
        assert report["app_options"] == ["Copilot Chat", "NewApp", "Word"]
    for text in ("second", "%", "missing user"):
        report = await locations(session, f=f, offices=["Sydney"], chat_types=[], user_search=text)
        assert report["conversation_locations"] == []


@pytest.mark.asyncio
async def test_reporter_ranks_location_and_sunburst_buckets_by_prompts(session):
    # The most common bucket has fewer conversations than the second one;
    # toggling the measure must not change the displayed order or top limits.
    rows = [message("busy", str(i), "u1", "BizChat", "bizchat", [context("TeamsThread", None)])
            for i in range(4)]
    rows += [message(f"other-{i}", "1", "u1", "WebChat", "webchat", [context("TeamsConversation", None)])
             for i in range(2)]
    rows += [message(f"extra-{i:02}", "1", "u1", f"App{i:02}", "bizchat", [context(f"TeamsType{i:02}", None)])
             for i in range(16)]
    rows += [message("system", "1", "u1", "PredictiveChat", "bizchat", [context("TeamsIgnored", None)])]
    await store_messages(session, rows)
    await session.commit()
    report = await locations(session, f=AppFilter(), offices=[], chat_types=[])
    assert [r["name"] for r in report["teams_locations"][:2]] == ["Thread", "Conversation"]
    assert counts(report["teams_locations"])["Thread"] == (4, 1)
    assert counts(report["teams_locations"])["Conversation"] == (2, 2)
    assert len(report["teams_locations"]) == 15
    assert len({r["name"] for r in report["apps"]}) == 8
    assert counts(report["apps"], "chat_type")["Web"] == (2, 2)
    assert "PredictiveChat" not in report["app_options"]
