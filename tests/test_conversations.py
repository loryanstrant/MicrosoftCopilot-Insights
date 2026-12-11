"""Conversation rollups, the task metrics, and who may read which task.

The personal claims matter most: every ``/metrics/me/*`` route derives the
person from the token, and a task id that belongs to somebody else answers
exactly like one that does not exist.
"""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

import httpx
import pytest
import pytest_asyncio
from asgi_lifespan import LifespanManager

from api import metrics
from api.auth import create_access_token
from api.metrics import TaskFilter
from shared.db import SessionLocal
from shared.models import AppConfig, AppUser, EntraUser, LicensedUser, Message, Conversation
from shared.security import hash_password
from tests._payloads import COWORK, WORD
from worker.conversations import rebuild_conversations, summarise

T0 = datetime(2026, 10, 6, 22, 0, tzinfo=timezone.utc)


def _msg(task, mid, kind, at, text="x", user="alice", app=COWORK, conv="coworkchat"):
    """One collected message. Cowork unless the test says otherwise: these
    fixtures are about Cowork tasks, and a conversation's app is what decides
    whether the pages show it at all (``shared.models.COWORK_ONLY``)."""
    return {
        "conversation_id": task,
        "message_id": mid,
        "user_id": user,
        "kind": kind,
        "created_at": at,
        "text": text,
        "text_length": len(text or ""),
        "app_class": app,
        "conversation_type": conv,
    }


# --- summarise -------------------------------------------------------------
def test_summarise_counts_and_times_a_task():
    msgs = [
        _msg("t", "3", "prompt", T0 + timedelta(minutes=4), "Chase it up"),
        _msg("t", "1", "prompt", T0, "Brief"),
        _msg("t", "2", "prompt", T0 + timedelta(minutes=2), "Add last quarter's numbers"),
        _msg("t", "4", "prompt", T0 + timedelta(minutes=9), "Shorter"),
    ]
    row = summarise("t", msgs)
    assert row["started_at"] == T0
    assert row["last_activity_at"] == T0 + timedelta(minutes=9)
    assert row["conversation_date"] == date(2026, 10, 6)
    assert row["prompt_count"] == 4
    # No reply is stored, so these are unavailable rather than zero
    # (docs/specs/prompts-only-retention.md). This used to assert
    # response_count == 2 and empty_response_count == 1, off two replies
    # among the four messages above.
    assert row["response_count"] is None
    assert row["empty_response_count"] is None
    # The earliest prompt, not the first one in the list.
    assert row["first_prompt_id"] == "1"
    # Elapsed time was last reply minus first prompt; with no reply stored
    # there is nothing left to measure it against.
    assert row["elapsed_seconds"] is None


def test_summarise_treats_naive_timestamps_as_utc():
    naive = T0.replace(tzinfo=None)
    row = summarise("t", [_msg("t", "1", "prompt", naive)])
    assert row["started_at"].tzinfo is not None


def test_summarise_a_task_with_only_responses_has_no_first_prompt():
    """The prompt can fall outside a backfill window; the task still counts."""
    row = summarise("t", [_msg("t", "2", "response", T0, "Done")])
    assert row["first_prompt_id"] is None
    assert row["prompt_count"] == 0


def test_summarise_carries_the_app_onto_the_conversation():
    """Collection keeps every Copilot app, so the rollup has to say which one
    this conversation belongs to — and only a Cowork one is a Cowork task."""
    cowork = summarise("t", [_msg("t", "1", "prompt", T0)])
    assert cowork["app_class"] == COWORK
    assert cowork["app_name"] == "Cowork"
    assert cowork["conversation_type"] == "coworkchat"
    assert cowork["is_cowork"] is True

    word = summarise("t", [_msg("t", "1", "prompt", T0, app=WORD, conv="appchat")])
    assert word["app_name"] == "Word"
    assert word["is_cowork"] is False


async def test_rebuild_writes_the_app_onto_the_conversation_row(session):
    session.add_all(
        Message(**m)
        for m in [
            _msg("t", "1", "prompt", T0, "In Word", app=WORD, conv="appchat"),
            _msg("t", "2", "prompt", T0 + timedelta(minutes=1), "Wrap it up",
                 app=WORD, conv="appchat"),
        ]
    )
    await session.commit()
    await rebuild_conversations(session, ["t"])
    await session.commit()
    conversation = await session.get(Conversation, "t")
    assert conversation.app_name == "Word"
    assert conversation.is_cowork is False


async def test_rebuild_is_idempotent(session):
    session.add_all(
        Message(**m)
        for m in [
            _msg("t", "1", "prompt", T0, "Brief"),
            _msg("t", "2", "prompt", T0 + timedelta(minutes=3), "Shorter"),
        ]
    )
    await session.commit()
    await rebuild_conversations(session, ["t"])
    await rebuild_conversations(session, ["t", "t"])
    await session.commit()
    task = await session.get(Conversation, "t")
    # Rebuilding twice, including once with a duplicate id in the list,
    # still lands on the same row: two prompts, not four.
    assert task.prompt_count == 2
    # No reply is stored, so these stay unavailable across rebuilds too.
    assert task.response_count is None
    assert task.elapsed_seconds is None


# --- metrics ---------------------------------------------------------------
async def _seed_two_people() -> None:
    async with SessionLocal() as s:
        s.add(EntraUser(user_id="alice", display_name="Alice", department="Finance"))
        s.add(EntraUser(user_id="bob", display_name="Bob", department="Legal"))
        s.add_all([LicensedUser(user_id="alice"), LicensedUser(user_id="bob"),
                   LicensedUser(user_id="carol")])
        rows = [
            _msg("a1", "1", "prompt", T0, "Draft the board pack", "alice"),
            # A second prompt, not a reply: the person came back to steer
            # this task, which is what makes a1 the one with a follow-up.
            _msg("a1", "2", "prompt", T0 + timedelta(minutes=10), "Trim it down", "alice"),
            _msg("a1", "3", "prompt", T0 + timedelta(minutes=12), "Shorter", "alice"),
            _msg("a2", "1", "prompt", T0 + timedelta(days=1), "Summarise my inbox", "alice"),
            _msg("b1", "1", "prompt", T0 + timedelta(days=2), "Find renewals", "bob"),
        ]
        s.add_all(Message(**m) for m in rows)
        await s.flush()
        await rebuild_conversations(s, ["a1", "a2", "b1"])
        await s.commit()


async def test_summary_headlines(session):
    await _seed_two_people()
    s = await metrics.summary(session, f=TaskFilter())
    assert s["tasks"] == 3
    assert s["prompts"] == 5
    assert s["people"] == 2
    assert s["licensed_users"] == 3
    assert s["adoption_pct"] == pytest.approx(66.7)
    assert s["follow_up_pct"] == pytest.approx(33.3)
    # No reply is stored, so there is nothing to measure a task's duration
    # against; this used to read 6.0 off the gap to a1's last reply.
    assert s["median_elapsed_minutes"] is None


async def test_adoption_ignores_people_who_no_longer_hold_a_licence(session):
    await _seed_two_people()
    async with SessionLocal() as s:
        await s.delete(await s.get(LicensedUser, "bob"))
        await s.commit()
    summary = await metrics.summary(session, f=TaskFilter())
    assert summary["people"] == 2  # bob's tasks still count as activity
    assert summary["adoption_pct"] == 50.0  # alice of alice + carol


async def test_filters_slice_by_department_and_date(session):
    await _seed_two_people()
    finance = await metrics.summary(session, f=TaskFilter(departments=["Finance"]))
    assert finance["tasks"] == 2 and finance["people"] == 1
    later = await metrics.summary(session, f=TaskFilter(date_from=date(2026, 10, 8)))
    assert later["tasks"] == 1


async def test_narrowing_to_a_department_narrows_the_licence_count_too(session):
    """Adoption's two halves have to describe the same population.

    The pair reads "x% of N licensed people". Narrowed to Finance it used to
    count Finance's active people over *every* licence in the tenant, so a
    department page reported a fraction of the truth and nothing on screen said
    the halves disagreed (issue #51).
    """
    await _seed_two_people()
    finance = await metrics.summary(session, f=TaskFilter(departments=["Finance"]))
    assert finance["licensed_users"] == 1  # alice
    assert finance["adoption_pct"] == 100.0
    legal = await metrics.summary(session, f=TaskFilter(departments=["Legal"]))
    assert legal["licensed_users"] == 1 and legal["adoption_pct"] == 100.0

    # A date narrows activity, never the tenant's licences: November cannot
    # change how many licences were bought.
    later = await metrics.summary(session, f=TaskFilter(date_from=date(2026, 10, 8)))
    assert later["licensed_users"] == 3
    assert later["adoption_pct"] == pytest.approx(33.3)  # bob alone, of three

    # carol holds a licence and has no directory entry at all, so this is the
    # case that proves the directory join stays LEFT until a directory slicer
    # is applied.
    carol = await metrics.summary(session, f=TaskFilter(users=["carol"]))
    assert carol["licensed_users"] == 1 and carol["adoption_pct"] == 0.0


async def test_tasks_are_titled_by_their_first_prompt_and_searchable(session):
    await _seed_two_people()
    rows = await metrics.tasks_table(session, f=TaskFilter())
    assert [r["conversation_id"] for r in rows] == ["b1", "a2", "a1"]  # newest first
    assert next(r for r in rows if r["conversation_id"] == "a1")["title"] == "Draft the board pack"
    found = await metrics.tasks_table(session, f=TaskFilter(), search="renewal")
    assert [r["conversation_id"] for r in found] == ["b1"]


async def test_task_detail_orders_the_timeline(session):
    await _seed_two_people()
    detail = await metrics.task_detail(session, "a1")
    assert [m["message_id"] for m in detail["messages"]] == ["1", "2", "3"]
    assert detail["task"]["user_name"] == "Alice"
    assert await metrics.task_detail(session, "missing") is None


async def test_daily_groups_tasks_by_day(session):
    await _seed_two_people()
    days = await metrics.daily(session, f=TaskFilter())
    assert [d["tasks"] for d in days] == [1, 1, 1]
    assert days[0]["prompts"] == 3  # a1's three prompts, all on day one


# --- who may read which task ----------------------------------------------
@pytest_asyncio.fixture
async def client():
    from api.main import app

    async with LifespanManager(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
            yield c


def _as(oid: str) -> dict[str, str]:
    token = create_access_token(oid, "viewer", oid=oid, upn=f"{oid}@strantheavy.example")
    return {"Authorization": f"Bearer {token}"}


async def test_my_tasks_are_mine_whatever_the_query_string_says(client):
    await _seed_two_people()
    r = await client.get("/metrics/me/tasks?user=bob", headers=_as("alice"))
    assert r.status_code == 200
    assert {t["user_id"] for t in r.json()} == {"alice"}


async def test_someone_elses_task_reads_as_not_found(client):
    await _seed_two_people()
    mine = await client.get("/metrics/me/tasks/a1", headers=_as("alice"))
    assert mine.status_code == 200
    theirs = await client.get("/metrics/me/tasks/b1", headers=_as("alice"))
    missing = await client.get("/metrics/me/tasks/nope", headers=_as("alice"))
    assert theirs.status_code == missing.status_code == 404
    assert theirs.json() == missing.json()


async def test_org_task_detail_needs_the_org_view(client):
    await _seed_two_people()
    async with SessionLocal() as s:
        s.add(AppConfig(id=1, org_view_group_id="some-group"))
        await s.commit()
    r = await client.get("/metrics/tasks/b1", headers=_as("alice"))
    assert r.status_code == 403


async def test_the_admin_sees_no_organisation_data(client):
    """Administering grants no reporting data: running the app and reading
    people's Cowork tasks are separate permissions."""
    await _seed_two_people()
    async with SessionLocal() as s:
        s.add(AppUser(username="admin", password_hash=hash_password("pw"), role="admin"))
        await s.commit()
    token = (
        await client.post("/auth/login", json={"username": "admin", "password": "pw"})
    ).json()["access_token"]
    headers = {"Authorization": f"Bearer {token}"}
    for path in ("/metrics/tasks", "/metrics/tasks/b1", "/metrics/summary", "/metrics/filters"):
        assert (await client.get(path, headers=headers)).status_code == 403, path
    assert (await client.get("/admin/overview", headers=headers)).status_code == 200
