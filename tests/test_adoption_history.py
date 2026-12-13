from datetime import timedelta
from runpy import run_path

import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import create_engine, inspect, select

from api.adoption import cohorts
from api.metrics import TaskFilter
from shared.db import SessionLocal
from shared.models import (
    CollectionCoverage, Conversation, LicenseAssignment, LicenseSnapshot, LicensedUser,
)
from tests.test_ingest import NOW, _config, _fake_graph
from worker.ingest import _publish_roster, sync_users


def test_migration():
    migration = run_path("alembic/versions/0034_adoption_history.py")
    assert (migration["revision"], migration["down_revision"]) == ("0034_adoption_history", "0033")
    with create_engine("sqlite://").begin() as conn:
        with Operations.context(MigrationContext.configure(conn)):
            migration["upgrade"]()
            migration["downgrade"]()
            assert not inspect(conn).get_table_names()
            migration["upgrade"]()
            assert len(inspect(conn).get_table_names()) == 2


@pytest.mark.asyncio
async def test_complete_only_and_empty_replacement():
    graph = _fake_graph()
    graph._directory[0]["department"] = "Planning"
    async def refresh(days):
        await sync_users(SessionLocal, graph=graph, config=_config(), now=NOW + timedelta(days=days))

    await refresh(0)
    graph._licensed.clear()
    original = graph.iter_directory_users

    async def broken():
        yield graph._directory[0]
        raise RuntimeError("interrupted")

    graph.iter_directory_users = broken
    with pytest.raises(RuntimeError):
        await refresh(0)
    async with SessionLocal() as s:
        rows = (await s.scalars(select(LicenseAssignment))).all()
        assert {r.department for r in rows} == {"Planning", None}
    graph.iter_directory_users = original
    await refresh(0)
    async with SessionLocal() as s:
        assert await s.get(LicenseSnapshot, (NOW.date(), "tenant"))
        assert not await s.scalar(select(LicenseAssignment))
    await refresh(90)
    async with SessionLocal() as s:
        assert not await s.get(LicenseSnapshot, (NOW.date(), "tenant"))


@pytest.mark.asyncio
async def test_dated_assignments_and_comparable_windows(session):
    cfg = _config()
    session.add(cfg)
    roster = {f"holder-{i}": "Planning" for i in range(6)}
    session.add(LicensedUser(user_id="unrelated"))
    await _publish_roster(session, cfg, NOW, roster)
    await _publish_roster(session, cfg, NOW + timedelta(days=1), {"other": "Changed"})
    for i, offsets in enumerate(([0], [0, 60], [42, 35, 28, 7], [28, 35, 42, 0, 7, 14], [], [0])):
        for offset in offsets:
            session.add(Conversation(user_id=f"holder-{i}", conversation_id=f"{i}-{offset}",
                                     conversation_date=NOW.date() - timedelta(days=offset), is_cowork=i != 0))
    await session.commit()

    async def report(scope="all", days=0):
        return await cohorts(session, f=TaskFilter(date_to=NOW.date() - timedelta(days=days)), scope=scope)

    assert (await report(days=1))["reason"] == "missing_history"
    assert (await report())["transition_reason"] == "no_previous_snapshot"
    await _publish_roster(session, cfg, NOW - timedelta(days=28), dict.fromkeys(list(roster)[:5], "Old"))
    assert (await report())["transition_reason"] == "insufficient_coverage"
    for uid in roster:
        session.add(CollectionCoverage(user_id=uid, started_at=NOW - timedelta(days=57),
                                       ended_at=NOW + timedelta(days=1)))
    await session.commit()
    result = await report()
    assert result["total"] == {"assigned": 6, "active": 5, "regular": 1}
    assert result["departments"][0]["department"] == "Planning"
    assert "holder-" not in str(result)
    assert result["transitions"] == dict(comparable=5, newly_activated=1, lapsing=1,
        date_from=NOW.date() - timedelta(days=55), date_to=NOW.date() - timedelta(days=28))
    assert (await report("cowork"))["transitions"]["newly_activated"] == 0
    cfg.demo_persona_user_id = "user-00"
    await session.commit()
    assert (await report())["total"] is None
