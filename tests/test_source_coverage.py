"""Coverage query sharing must preserve successful-read interval semantics."""
from datetime import datetime, time, timedelta, timezone

import pytest
from sqlalchemy import event

from api.observed_usage import source_coverage
from api.usage import AppFilter
from shared.db import engine
from shared.models import LicensedUser
from tests.test_dual_source_usage import NOW, TENANT, history, put, seed_account
from worker.usage_reconcile import rebuild, record_read
from shared.db import SessionLocal

START = datetime.combine(NOW.date(), time.min, timezone.utc)
END = START + timedelta(days=1)


async def read(session, source, lo, hi, status="complete", owner="u1"):
    await record_read(session, tenant_id=TENANT, source=source,
        account_id=owner if source == "history" else "", started_at=lo,
        ended_at=hi, fetched_at=NOW, status=status)
    await session.commit()


@pytest.mark.parametrize("source", ["history", "audit"])
@pytest.mark.parametrize("overlap", [False, True])
async def test_adjacent_history_reads_leave_gap_but_audit_can_abut(session, source, overlap):
    await seed_account(session)
    session.add(LicensedUser(user_id="u1"))
    await session.commit()
    midpoint = START + timedelta(hours=12)
    await read(session, source, START - timedelta(seconds=1), midpoint)
    await read(session, source, midpoint - timedelta(seconds=int(overlap)), END)
    result = (await source_coverage(session, AppFilter(date_from=START.date(), date_to=START.date()), now=NOW))[source]
    complete = source == "audit" or overlap
    assert result["status"] == ("complete" if complete else "partial")
    assert result["successful_accounts"] == int(complete)
    assert result["unread_accounts"] == int(not complete)


@pytest.mark.parametrize("source", ["history", "audit"])
async def test_covered_retry_retires_failure_without_bounding_across_gaps(session, source):
    await seed_account(session)
    session.add(LicensedUser(user_id="u1"))
    await session.commit()
    await read(session, source, START - timedelta(seconds=1), START + timedelta(hours=1))
    await read(session, source, END - timedelta(hours=1), END)
    await read(session, source, START, END, "refused")
    filters = AppFilter(date_from=START.date(), date_to=START.date())
    before = (await source_coverage(session, filters, now=NOW))[source]
    assert before["status"] == "partial" and before["successful_accounts"] == 0
    assert before["refused_accounts"] == 1
    await read(session, source, START - timedelta(seconds=1), END)
    after = (await source_coverage(session, filters, now=NOW))[source]
    assert after["status"] == "complete" and after["successful_accounts"] == 1
    assert after["refused_accounts"] == 0


async def test_open_bounds_and_stale_reads_keep_observed_owners_and_unknown_sources(session):
    await seed_account(session)
    await seed_account(session, "u2")
    session.add(LicensedUser(user_id="u1"))
    await session.commit()
    await put(session, "history", [history()], uid="u2")
    await rebuild(SessionLocal)
    for uid in ("u1", "u2"):
        await read(session, "history", START, END, owner=uid)
    result = await source_coverage(session, AppFilter(), now=NOW + timedelta(days=3))
    assert result["history"]["selected_accounts"] == 2
    assert result["history"]["successful_accounts"] == 2
    assert result["history"]["status"] == "stale"
    assert result["audit"]["status"] == "unavailable"
    assert result["audit"]["unread_accounts"] == 2
    narrowed = await source_coverage(session, AppFilter(users=["u2"]), now=NOW)
    assert narrowed["history"]["selected_accounts"] == 1
    assert narrowed["history"]["successful_accounts"] == 1


async def test_both_sources_share_one_coverage_statement(session):
    await seed_account(session)
    session.add(LicensedUser(user_id="u1"))
    await session.commit()
    statements = []
    def capture(conn, cursor, statement, parameters, context, many):
        if "usage_source_reads" in statement:
            statements.append(statement)
    event.listen(engine.sync_engine, "before_cursor_execute", capture)
    try:
        result = await source_coverage(session, AppFilter(), now=NOW)
    finally:
        event.remove(engine.sync_engine, "before_cursor_execute", capture)
    assert len(statements) == 1
    assert set(result) == {"history", "audit"}
    assert all(row["status"] == "unavailable" for row in result.values())


async def test_comparison_counts_prompts_only_and_preserves_all_source_partitions(session):
    from api.observed_usage import source_comparison
    from tests.test_observed_usage_reports import active_world
    await active_world(session)
    report = await source_comparison(session, AppFilter())
    assert report["summary"]["combined"] == 3
    assert all("conversations" not in row for row in report["apps"])
    assert sum(row["combined"] for row in report["apps"]) == 3
    assert sum(row["content_available"] for row in report["apps"]) == 2


async def test_coverage_preserves_person_slicers_for_licensed_and_historical_owners(session):
    from shared.models import EntraUser
    for uid in ("u1", "u2", "u3"):
        await seed_account(session, uid)
        person = await session.get(EntraUser, uid)
        person.department = "Operations" if uid == "u1" else "Research"
        person.manager_id = "manager-a" if uid == "u1" else "manager-b"
        person.country = "AU" if uid == "u1" else "NZ"
        person.office_location = "Sydney" if uid == "u1" else "Wellington"
    session.add_all([LicensedUser(user_id="u1"), LicensedUser(user_id="u3")])
    await session.commit()
    await put(session, "history", [history(app="Word")], uid="u2")
    await rebuild(SessionLocal)
    await read(session, "history", START, END, owner="u2")
    for filters in (AppFilter(departments=["Research"]), AppFilter(managers=["manager-b"]),
                    AppFilter(countries=["NZ"]), AppFilter(offices=["Wellington"])):
        row = (await source_coverage(session, filters, now=NOW))["history"]
        assert row["selected_accounts"] == 2 and row["successful_accounts"] == 1
        assert row["unread_accounts"] == 1 and row["status"] == "partial"
    row = (await source_coverage(session, AppFilter(users=["u2"]), now=NOW))["history"]
    assert row["selected_accounts"] == row["successful_accounts"] == 1
    row = (await source_coverage(session, AppFilter(users=["u2"], apps=["Excel"]), now=NOW))["history"]
    assert row["selected_accounts"] == row["successful_accounts"] == 0
