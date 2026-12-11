""""Was this tip useful?" — storing an answer, changing it, and whose it is.

The control is on the personal coaching pages, so the two routes derive the
person from their token and take no user parameter. What is checked here is
that one person gets one answer per task rather than a growing pile of them,
that neither route can be pointed at somebody else's task, and that an answer
is tied to the wording it was given about — ``tip_hash`` moves when the judge
rewrites the tip, and the list route withholds a row whose hash no longer
matches, so an old thumbs-down is not read as a verdict on words that are no
longer there.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import httpx
import pytest_asyncio
from asgi_lifespan import LifespanManager
from sqlalchemy import func, select

from api.auth import create_access_token
from shared.db import SessionLocal
from shared.models import CoachingFeedback, Conversation, ConversationAnalysis

NOW = datetime(2026, 11, 18, 9, 30, tzinfo=timezone.utc)

TIP = "Say which mailbox folder to read and what a finished answer looks like."


@pytest_asyncio.fixture
async def client():
    from api.main import app

    async with LifespanManager(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
            yield c


def _as(oid: str, role: str = "viewer") -> dict[str, str]:
    return {"Authorization": f"Bearer {create_access_token(oid, role, oid=oid)}"}


async def _task(
    conversation_id: str, user_id: str, *, tip: str | None = TIP, days: int = 1
) -> None:
    """One Cowork task belonging to someone, judged or not.

    ``tip=None`` is a task the judge analysed and had nothing to coach about,
    which is the case the PUT route must refuse rather than store.
    """
    async with SessionLocal() as s:
        s.add(
            Conversation(
                conversation_id=conversation_id,
                user_id=user_id,
                app_name="Cowork",
                is_cowork=True,
                started_at=NOW - timedelta(days=days),
                prompt_count=1,
            )
        )
        s.add(
            ConversationAnalysis(
                conversation_id=conversation_id,
                status="ok",
                scored=True,
                delegation_score=5,
                coaching_tip=tip,
            )
        )
        await s.commit()


async def _rows(user_id: str | None = None) -> list[CoachingFeedback]:
    async with SessionLocal() as s:
        q = select(CoachingFeedback).order_by(CoachingFeedback.conversation_id)
        if user_id is not None:
            q = q.where(CoachingFeedback.user_id == user_id)
        return list((await s.execute(q)).scalars())


async def test_answering_again_changes_the_answer_rather_than_adding_one(client):
    await _task("alice-inbox", "alice")

    up = await client.put(
        "/metrics/me/tasks/alice-inbox/coaching-feedback",
        json={"useful": True},
        headers=_as("alice"),
    )
    assert up.status_code == 200
    body = up.json()
    assert body["conversation_id"] == "alice-inbox" and body["useful"] is True
    # Serialised the way every other timestamp in the API is.
    assert datetime.fromisoformat(body["answered_at"])

    stored = await _rows()
    assert len(stored) == 1
    assert (stored[0].user_id, stored[0].useful) == ("alice", True)
    first_hash = stored[0].tip_hash
    assert first_hash and len(first_hash) == 16

    down = await client.put(
        "/metrics/me/tasks/alice-inbox/coaching-feedback",
        json={"useful": False},
        headers=_as("alice"),
    )
    assert down.status_code == 200 and down.json()["useful"] is False
    async with SessionLocal() as s:
        assert await s.scalar(select(func.count()).select_from(CoachingFeedback)) == 1
    stored = await _rows()
    assert stored[0].useful is False and stored[0].tip_hash == first_hash


async def test_the_hash_moves_when_the_judge_rewrites_the_tip(client):
    await _task("alice-inbox", "alice")
    await client.put(
        "/metrics/me/tasks/alice-inbox/coaching-feedback",
        json={"useful": True},
        headers=_as("alice"),
    )
    before = (await _rows())[0].tip_hash

    async with SessionLocal() as s:
        row = await s.get(ConversationAnalysis, "alice-inbox")
        row.coaching_tip = "Name the folder, the deadline and what done looks like."
        await s.commit()

    await client.put(
        "/metrics/me/tasks/alice-inbox/coaching-feedback",
        json={"useful": True},
        headers=_as("alice"),
    )
    after = (await _rows())[0].tip_hash
    assert after != before, "an answer about new wording looks like an answer about the old"


async def test_an_answer_to_re_worded_wording_reads_as_unanswered(client):
    """The point of storing the hash: a stale verdict is not shown again.

    The judge re-runs on every model or prompt change, so the tip under a task
    can come back saying something different. The row stays — it is a true
    record of what somebody thought of the tip they were given — but the page
    must offer the new wording as unanswered rather than carrying the old Yes
    forward onto words nobody has read.
    """
    await _task("alice-inbox", "alice")
    await _task("alice-board", "alice", days=2)
    for conversation_id in ("alice-inbox", "alice-board"):
        assert (
            await client.put(
                f"/metrics/me/tasks/{conversation_id}/coaching-feedback",
                json={"useful": True},
                headers=_as("alice"),
            )
        ).status_code == 200

    async with SessionLocal() as s:
        row = await s.get(ConversationAnalysis, "alice-inbox")
        row.coaching_tip = "Name the folder, the deadline and what done looks like."
        await s.commit()

    mine = await client.get("/metrics/me/coaching-feedback", headers=_as("alice"))
    assert mine.json() == {
        "feedback": [{"conversation_id": "alice-board", "useful": True}]
    }, "a re-worded tip still carries the answer to the tip it replaced"

    # Nothing was deleted; the answer is withheld, not destroyed.
    assert len(await _rows("alice")) == 2

    # Answering the new wording puts it back, now meaning the new tip.
    assert (
        await client.put(
            "/metrics/me/tasks/alice-inbox/coaching-feedback",
            json={"useful": False},
            headers=_as("alice"),
        )
    ).status_code == 200
    again = await client.get("/metrics/me/coaching-feedback", headers=_as("alice"))
    assert again.json() == {
        "feedback": [
            {"conversation_id": "alice-board", "useful": True},
            {"conversation_id": "alice-inbox", "useful": False},
        ]
    }


async def test_the_hash_decides_on_its_own_without_an_analysis_row(client):
    """Only the hash comparison decides what the list route gives back.

    The join to the analysis is an outer one on purpose. An answer whose
    analysis row has gone has no tip on screen to be about, so it is withheld
    for the same reason a re-worded one is — but an answer with no hash at all
    is still handed back, rather than being swallowed by the shape of a join.
    Nothing writes a hashless row today; one is written here by hand because
    an answer somebody gave should not vanish if anything ever does.
    """
    await _task("alice-inbox", "alice")
    await client.put(
        "/metrics/me/tasks/alice-inbox/coaching-feedback",
        json={"useful": False},
        headers=_as("alice"),
    )
    async with SessionLocal() as s:
        await s.delete(await s.get(ConversationAnalysis, "alice-inbox"))
        s.add(
            CoachingFeedback(
                conversation_id="alice-orphan", user_id="alice", useful=True
            )
        )
        await s.commit()

    mine = await client.get("/metrics/me/coaching-feedback", headers=_as("alice"))
    assert mine.status_code == 200
    assert mine.json() == {
        "feedback": [{"conversation_id": "alice-orphan", "useful": True}]
    }


async def test_somebody_elses_task_and_an_uncoached_task_both_answer_404(client):
    await _task("bob-files", "bob")
    await _task("alice-blank", "alice", tip=None)
    await _task("alice-empty", "alice", tip="   ")

    # Bob's task exists, which is exactly why it must answer like one that does not.
    for conversation_id in ("bob-files", "alice-blank", "alice-empty", "no-such-task"):
        r = await client.put(
            f"/metrics/me/tasks/{conversation_id}/coaching-feedback",
            json={"useful": True},
            headers=_as("alice"),
        )
        assert r.status_code == 404, conversation_id
    assert await _rows() == []


async def test_the_list_holds_only_your_own_answers(client):
    await _task("alice-inbox", "alice")
    await _task("alice-board", "alice", days=2)
    await _task("bob-files", "bob")

    for conversation_id, useful in (("alice-inbox", True), ("alice-board", False)):
        assert (
            await client.put(
                f"/metrics/me/tasks/{conversation_id}/coaching-feedback",
                json={"useful": useful},
                headers=_as("alice"),
            )
        ).status_code == 200
    assert (
        await client.put(
            "/metrics/me/tasks/bob-files/coaching-feedback",
            json={"useful": True},
            headers=_as("bob"),
        )
    ).status_code == 200

    mine = await client.get("/metrics/me/coaching-feedback", headers=_as("alice"))
    assert mine.status_code == 200
    assert mine.json() == {
        "feedback": [
            {"conversation_id": "alice-board", "useful": False},
            {"conversation_id": "alice-inbox", "useful": True},
        ]
    }

    his = await client.get("/metrics/me/coaching-feedback", headers=_as("bob"))
    assert his.json() == {"feedback": [{"conversation_id": "bob-files", "useful": True}]}
    assert len(await _rows()) == 3

    # No "which user?" parameter exists, and inventing one changes nothing.
    sneaky = await client.get(
        "/metrics/me/coaching-feedback?user=bob", headers=_as("alice")
    )
    assert sneaky.json() == mine.json()


async def test_an_unanswered_person_gets_an_empty_list(client):
    await _task("alice-inbox", "alice")
    r = await client.get("/metrics/me/coaching-feedback", headers=_as("alice"))
    assert r.status_code == 200 and r.json() == {"feedback": []}
