"""Concurrent Usage assembly must match its independent report readers."""
from __future__ import annotations

import pytest
from api import usage
from api.usage import AppFilter
from shared import db
from tests.test_two_stage_rollups import _seed
from shared.models import Message


async def original(s, f, anonymous=False):
    floor = await usage.min_group_size(s)
    summary = await usage._summary(s, f)
    apps = await usage._apps(s, f, summary["conversations"])
    return {"summary": summary, "apps": apps, "app_names": await usage._app_names(s),
            "monthly": await usage._monthly(s, f, [a["app_name"] for a in apps]),
            "engagement": await usage._engagement(s, f, licensed=summary["licensed_users"],
                                                  licensed_active=summary["licensed_active"]),
            "departments": await usage._departments(s, f, min_group=floor, anonymous=anonymous),
            "min_group": floor}


@pytest.mark.parametrize("anonymous", [False, True])
async def test_concurrent_assembly_matches_complete_independent_report(session, anonymous):
    await _seed(session)
    from datetime import date

    cuts = [AppFilter(), AppFilter(users=["alice"]), AppFilter(users=["nobody"]),
            AppFilter(departments=["Finance"]), AppFilter(apps=["Word"]),
            AppFilter(include_excluded=True), AppFilter(exclude_users=["alice"]),
            AppFilter(countries=["Australia"]), AppFilter(managers=["carol"]),
            AppFilter(date_from=date(2026, 10, 10), date_to=date(2026, 10, 20)),
            AppFilter(kinds=["typed"]), AppFilter(kinds=["scheduled"])]
    for f in cuts:
        before = await original(session, f, anonymous)
        after = await usage.usage_report(session, f=f, anonymous=anonymous)
        # #124 adds evidence only; every original activity field must remain
        # byte-for-byte identical. Coverage's fixture expectations are pinned
        # independently in test_monthly_coverage, not inferred from these totals.
        assert set(after) == set(before) | {"monthly_coverage"}
        assert {k: v for k, v in after.items() if k != "monthly_coverage"} == before
        assert all(r["state"] == "unverified" for r in after["monthly_coverage"])


async def test_concurrent_report_matches_serial(session, monkeypatch):
    await _seed(session)
    serial = await usage.usage_report(session, f=AppFilter())
    monkeypatch.setattr(db, "reads_run_concurrently", lambda: True)
    assert await usage.usage_report(session, f=AppFilter()) == serial
    assert serial["summary"]["conversations"] == 9


async def test_prompt_origins_include_empty_null_and_system_text(session):
    await _seed(session)
    for i, (origin, text) in enumerate([(None, None), ("system", ""), ("typed", "")]):
        session.add(Message(conversation_id="alice-word-1", message_id=f"extra-{i}",
                            user_id="alice", kind="prompt", prompt_origin=origin, text=text))
    await session.commit()
    report = await usage.usage_report(session, f=AppFilter())
    before = await original(session, AppFilter())
    assert set(report) == set(before) | {"monthly_coverage"}
    assert {k: v for k, v in report.items() if k != "monthly_coverage"} == before
    assert all(r["state"] == "unverified" for r in report["monthly_coverage"])
    assert report["summary"]["system_prompts"] == 1


async def test_people_offset_beyond_last_row_still_reports_population(session):
    await _seed(session)
    first = await usage.usage_people(session, f=AppFilter())
    beyond = await usage.usage_people(session, f=AppFilter(), offset=1000)
    assert beyond == {"total": first["total"], "rows": []}
    assert first["total"] == 6
