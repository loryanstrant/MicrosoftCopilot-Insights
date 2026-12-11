"""Empty stored months must reach the coverage check, never vanish (#137)."""
from datetime import date, datetime, timezone

from api.usage import AppFilter, _month_keys, usage_report
from api.usage_detail import usage_detail
from shared.collection_coverage import record_spans
from shared.copilot_apps import app_class
from shared.models import Conversation, LicensedUser, Message


def at(value):
    return datetime.fromisoformat(value).replace(tzinfo=timezone.utc)


async def test_every_selected_month_includes_verified_zero_and_unknown(session):
    session.add_all([
        LicensedUser(user_id="user-01"),
        Conversation(conversation_id="demo-aug", user_id="user-01", app_name="Word",
                     conversation_date=date(2026, 8, 20)),
        Conversation(conversation_id="demo-dec", user_id="user-01", app_name="Word",
                     conversation_date=date(2026, 12, 20)),
    ])
    # August and quiet September were read fully. October was never read.
    # November has only a partial read and cannot be called verified zero.
    await record_spans(session, [
        ("user-01", at("2026-07-31"), at("2026-10-01")),
        ("user-01", at("2026-11-15"), at("2026-11-20")),
    ])
    await session.commit()
    report = await usage_report(session, f=AppFilter(date_from=date(2026, 7, 1),
                                                    date_to=date(2027, 1, 31)))
    assert [m["month"] for m in report["monthly"]] == [
        "2026-07", "2026-08", "2026-09", "2026-10", "2026-11", "2026-12", "2027-01",
    ]
    assert [m["conversations"] for m in report["monthly"]] == [0, 1, 0, 0, 0, 1, 0]
    assert [m["Word"] for m in report["monthly"]] == [0, 1, 0, 0, 0, 1, 0]
    assert [m["people"] for m in report["monthly"]] == [0, 1, 0, 0, 0, 1, 0]
    assert [m["state"] for m in report["monthly_coverage"]] == [
        "partial", "complete", "complete", "unverified", "partial", "unverified", "unverified",
    ]
    # Measured totals and the app table are untouched by calendar padding.
    assert report["summary"]["conversations"] == 2
    assert report["apps"][0]["conversations"] == 2


async def test_no_activity_still_checks_the_selected_calendar_and_population(session):
    session.add(LicensedUser(user_id="user-01"))
    await record_spans(session, [("user-01", at("2026-08-31"), at("2026-10-01"))])
    await session.commit()
    report = await usage_report(session, f=AppFilter(date_from=date(2026, 9, 1), date_to=date(2026, 10, 31)))
    assert report["monthly"] == [
        {"month": "2026-09", "conversations": 0, "people": 0},
        {"month": "2026-10", "conversations": 0, "people": 0},
    ]
    assert [r["state"] for r in report["monthly_coverage"]] == ["complete", "unverified"]
    assert report["apps"] == []
    empty = await usage_report(session, f=AppFilter(users=["nobody"], date_from=date(2026, 9, 1), date_to=date(2026, 9, 30)))
    assert empty["monthly_coverage"][0]["people"] == 0
    assert empty["monthly_coverage"][0]["state"] == "unverified"


async def test_selected_days_can_be_verified_zero_without_claiming_a_full_month(session):
    session.add(LicensedUser(user_id="user-01"))
    await record_spans(session, [("user-01", at("2026-09-14"), at("2026-09-21"))])
    await session.commit()
    report = await usage_report(session, f=AppFilter(date_from=date(2026, 9, 15), date_to=date(2026, 9, 20)))
    assert report["monthly"][0]["conversations"] == 0
    assert report["monthly_coverage"][0]["state"] == "complete"
    assert report["monthly_coverage"][0]["selection_partial"] is True


def test_open_bounds_reach_current_utc_month_and_cross_years_without_sql():
    today = date(2027, 2, 4)
    assert _month_keys(AppFilter(), ["2026-12", "2026-10"], today=today) == [
        "2026-10", "2026-11", "2026-12", "2027-01", "2027-02",
    ]
    assert _month_keys(AppFilter(), [], today=today) == ["2027-02"]
    assert _month_keys(AppFilter(date_from=date(2026, 12, 31)), [], today=today) == ["2026-12", "2027-01", "2027-02"]
    assert _month_keys(AppFilter(date_to=date(2026, 12, 31)), [], today=today) == ["2026-12"]
    assert _month_keys(AppFilter(date_from=date(2026, 9, 15), date_to=date(2026, 9, 14)), [], today=today) == []
    assert _month_keys(AppFilter(date_from=date(2028, 2, 29), date_to=date(2028, 3, 1)), [], today=today) == ["2028-02", "2028-03"]


async def test_default_report_reaches_current_month_even_without_history(session):
    from unittest.mock import patch

    class FixedClock(datetime):
        @classmethod
        def now(cls, tz=None):
            return datetime(2027, 2, 4, tzinfo=timezone.utc)

    # The report and assertion use one fixed UTC month, even at rollover.
    with patch("api.usage.datetime", FixedClock):
        report = await usage_report(session, f=AppFilter())
        assert [m["month"] for m in report["monthly"]] == ["2027-02"]
        assert report["monthly_coverage"][0]["state"] == "unverified"
        session.add(Conversation(conversation_id="demo-older", user_id="user-01", app_name="Word",
                                 conversation_date=date(2026, 12, 10)))
        await session.commit()
        report = await usage_report(session, f=AppFilter())
        assert [m["month"] for m in report["monthly"]] == ["2026-12", "2027-01", "2027-02"]
        assert [m["conversations"] for m in report["monthly"]] == [1, 0, 0]


async def test_prompt_usage_keeps_empty_month_coverage_without_inventing_rows(session):
    session.add_all([
        LicensedUser(user_id="user-01"),
        Conversation(conversation_id="demo-sep", user_id="user-01", app_name="Word"),
        Message(conversation_id="demo-sep", message_id="one", user_id="user-01",
                kind="prompt", app_class=app_class("Word"), created_at=at("2026-09-05")),
    ])
    await record_spans(session, [("user-01", at("2026-07-31"), at("2026-09-01"))])
    await session.commit()
    report = await usage_detail(session, AppFilter(date_from=date(2026, 8, 1), date_to=date(2026, 10, 31)))
    assert [(m["month"], m["state"]) for m in report["monthly_coverage"]] == [
        ("2026-08", "complete"), ("2026-09", "unverified"), ("2026-10", "unverified"),
    ]
    assert report["rows"] == [{"month": "2026-09", "app_name": "Word", "prompts": 1, "conversations": 1}]
