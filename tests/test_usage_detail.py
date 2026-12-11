from datetime import date, datetime, timezone

from api.usage import AppFilter
from api.usage_detail import usage_detail, usage_options
from shared.copilot_apps import app_class
from shared.models import Conversation, ConversationInsight, EntraUser, LicensedUser, Message


async def test_usage_options_match_reportable_apps(session):
    for suffix, stamped_at in (
        ("Planner", datetime(2026, 3, 1, tzinfo=timezone.utc)),
        ("Excel", None),
        ("Word", datetime(2026, 3, 1, tzinfo=timezone.utc)),
    ):
        session.add(Conversation(conversation_id=suffix, user_id="demo", app_name=suffix))
        session.add(Message(conversation_id=suffix, message_id="prompt", user_id="demo",
                            kind="prompt", app_class=app_class(suffix), created_at=stamped_at))
    session.add(ConversationInsight(conversation_id="Word", excluded=True))
    await session.commit()

    assert (await usage_options(session))["apps"] == ["Planner"]
    assert (await usage_options(session, include_excluded=True))["apps"] == ["Planner", "Word"]


async def test_usage_detail_counts_recorded_prompt_app_and_date(session):
    session.add_all([
        EntraUser(user_id="a", display_name="Fictional test user", department="Research"),
        LicensedUser(user_id="a"), LicensedUser(user_id="b"),
        Conversation(conversation_id="c", user_id="a", app_name="Copilot Chat", conversation_date=date(2026, 2, 28)),
    ])
    # Copilot's reply is never stored (docs/specs/prompts-only-retention.md):
    # a ``kind='response'`` row here would now fail ``ck_messages_prompt_only``
    # outright, so every seeded row is a prompt and there is nothing left to
    # exclude from the tally below.
    for index, (kind, app, day) in enumerate([
        ("prompt", "BizChat", 1), ("prompt", "Planner", 3), ("prompt", "Planner", 4),
        ("prompt", "VivaEngage", 5), ("prompt", "ProactiveChat", 5),
    ]):
        session.add(Message(message_id=str(index), conversation_id="c", user_id="a",
                            kind=kind, app_class=app_class(app), created_at=datetime(2026, 3, day, tzinfo=timezone.utc)))
    await session.commit()

    filters = AppFilter(date_from=date(2026, 3, 1), date_to=date(2026, 3, 31), apps=["Planner"])
    result = await usage_detail(session, filters, today=date(2026, 3, 31))
    assert result["rows"] == [{"month": "2026-03", "app_name": "Planner", "prompts": 2, "conversations": 1}]
    assert result["apps"][0]["last_use"] == "2026-03-04"
    assert result["profile"] == [{"department": "Research", "app": "Planner", "prompts": 2, "conversations": 1}]
    assert result["users"][0]["days_since_last"] == 27
    assert result["engagement"][:2] == [{"category": "0", "users": 1}, {"category": "1-9", "users": 1}]
    complete = await usage_detail(session, AppFilter(), today=date(2026, 3, 31))
    assert {row["app_name"] for row in complete["apps"]} == {"Copilot Chat", "Planner", "Viva Engage"}
    assert (await usage_options(session))["apps"] == ["Copilot Chat", "Planner", "Viva Engage"]


async def test_usage_detail_exports_the_selected_rows_and_requires_org_access(session):
    from httpx import ASGITransport, AsyncClient

    from api.auth import require_org_view
    from api.main import app

    session.add_all([
        EntraUser(user_id="demo", display_name="Demo person", department="Research"),
        Conversation(conversation_id="export", user_id="demo", app_name="Copilot Chat"),
        Message(conversation_id="export", message_id="one", user_id="demo", kind="prompt",
                app_class=app_class("VivaEngage"), created_at=datetime(2026, 3, 5, tzinfo=timezone.utc)),
    ])
    await session.commit()
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver") as client:
        for route in ("", "/options", "/apps.csv", "/users.csv"):
            assert (await client.get(f"/metrics/usage/detail{route}")).status_code == 401
        app.dependency_overrides[require_org_view] = lambda: None
        try:
            for name, expected in (("apps", "Viva Engage,1,1,1.0,1,2026-03-05"), ("users", "Demo person,Research,1,1,1.0,")):
                response = await client.get(f"/metrics/usage/detail/{name}.csv", params={"app": "Viva Engage"})
                assert response.status_code == 200
                assert expected in response.text
        finally:
            app.dependency_overrides.pop(require_org_view)


def test_usage_table_columns_leave_room_for_dates_and_departments():
    from pathlib import Path

    source = (Path(__file__).parents[1] / "frontend/src/pages/UsagePage.tsx").read_text()
    apps = source.split("const APP_COLUMNS:", 1)[1].split("const USER_COLUMNS:", 1)[0]
    users = source.split("const USER_COLUMNS:", 1)[1].split("const CHAT_TYPES", 1)[0]
    # A full-width name column squeezes unrelated fields to their minimum width.
    for columns in (apps, users):
        assert "fill: true" not in columns
    for columns, key in ((apps, "last_use"), (users, "department")):
        column = next(line for line in columns.splitlines() if f'key: "{key}"' in line)
        assert 'className: "whitespace-nowrap"' in column
