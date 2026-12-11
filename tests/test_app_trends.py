"""Both app trend series use the filtered conversation set."""
from datetime import date

from api.usage import AppFilter, app_trend_options, app_trends
from shared.models import Conversation, EntraUser


async def test_office_and_chat_filter_use_the_recorded_fields(session):
    session.add_all([
        EntraUser(user_id="person-a", office_location="Plant A"),
        EntraUser(user_id="person-b", office_location="Plant B"),
        Conversation(conversation_id="work", user_id="person-a", app_name="Copilot Chat",
                     conversation_type="bizchat", conversation_date=date(2026, 8, 5), prompt_count=2),
        Conversation(conversation_id="word", user_id="person-a", app_name="Word",
                     conversation_type="appchat", conversation_date=date(2026, 8, 6), prompt_count=3),
        Conversation(conversation_id="outlook", user_id="person-b", app_name="Outlook",
                     conversation_type="appchat", conversation_date=date(2026, 8, 7), prompt_count=9),
    ])
    await session.commit()
    options = await app_trend_options(session)
    assert options["offices"] == ["Plant A", "Plant B"]
    assert {option["value"] for option in options["chat_types"]} == {"appchat", "bizchat"}
    result = await app_trends(session, f=AppFilter(offices=["Plant A"], chat_types=["appchat"],
                                                   date_to=date(2026, 8, 31)))
    assert result["rows"] == [{"month": "2026-08", "app_name": "Word", "prompts": 3, "conversations": 1}]
    assert result["monthly_coverage"][0]["people"] == 1


async def test_monthly_counts_follow_dates_users_and_app(session):
    activity = [
        ("person-a", "Word", date(2026, 8, 5), 3),
        ("person-a", "Word", date(2026, 8, 6), 5),
        ("person-a", "Teams", date(2026, 8, 7), 2),
        ("person-b", "Word", date(2026, 8, 8), 7),
        ("person-a", "Word", date(2026, 10, 1), 10),
    ]
    for i, (user, app, day, prompts) in enumerate(activity):
        session.add(Conversation(conversation_id=f"app-trends-{i}", user_id=user,
                                 app_name=app, conversation_date=day, prompt_count=prompts))
    await session.commit()

    filters = AppFilter(users=["person-a"], date_from=date(2026, 8, 1), date_to=date(2026, 9, 30))
    out = await app_trends(session, f=filters)
    assert out["rows"] == [
        {"month": "2026-08", "app_name": "Teams", "prompts": 2, "conversations": 1},
        {"month": "2026-08", "app_name": "Word", "prompts": 8, "conversations": 2},
    ]
    assert [(p["month"], p["state"]) for p in out["monthly_coverage"]] == [
        ("2026-08", "unverified"), ("2026-09", "unverified"),
    ]
    filters.apps = ["Teams"]
    assert (await app_trends(session, f=filters))["rows"] == out["rows"][:1]
