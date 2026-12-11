"""The app slicer in the shared filter bar, over HTTP (phase 7b, issue #22).

The slicer used to live on the Usage page, where it could only ever apply to
the page it was drawn on. Phase 7b moved it into the bar that every page
shares, which creates one hazard worth a test of its own: the bar is now
sending ``app=`` to pages that cannot honour it. ``docs/parity.md`` row 33
forbids *"a filter that appears to be applied and is not"*, and there are two
honest answers to that — narrow, or say you are not narrowing. The pages that
widened narrow. The pages that are about Cowork say so on screen and are
checked here to come back unchanged rather than empty, because an empty
Schedules page reads as "nobody has a schedule" and that would be a lie.

Also here: that the choices in the slicer come from
``/metrics/filters`` rather than from any one page's payload, so the bar offers
the same list above every page.
"""
from __future__ import annotations

from datetime import datetime, timezone

import httpx
import pytest
import pytest_asyncio
from asgi_lifespan import LifespanManager

from api.auth import create_access_token
from shared.db import SessionLocal
from shared.models import (
    AppConfig,
    ConversationAnalysis,
    EntraUser,
    LicensedUser,
    Message,
    UseCase,
    UseCaseLabel,
)
from tests._payloads import BIZCHAT
from tests.test_derive import NOW, _seed
from worker.conversations import rebuild_conversations
from worker.derive import derive_all

CHAT_AT = datetime(2026, 10, 2, 9, 0, tzinfo=timezone.utc)
ORG = "org-group"


@pytest_asyncio.fixture
async def client(monkeypatch):
    """Alice is in the organisation-view group."""
    import api.oidc as oidc
    from api.main import app

    async def _member(principal, group_id, session):
        return group_id == ORG and principal.object_id == "alice"

    monkeypatch.setattr(oidc, "is_group_member", _member)
    async with LifespanManager(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as c:
            yield c


def _as(oid: str) -> dict[str, str]:
    upn = f"{oid}@strantheavy.example"
    return {
        "Authorization": f"Bearer {create_access_token(upn, 'viewer', oid=oid, upn=upn)}"
    }


async def _cowork_world() -> None:
    """The derive world on its own: Cowork tasks and two schedules, no chat."""
    async with SessionLocal() as s:
        await _seed(s)
        cfg = await s.get(AppConfig, 1)
        cfg.org_view_group_id = ORG
        await s.commit()
        # Idempotent — it deletes every insight, schedule and finding and
        # rebuilds them — so running it again after the chat arrives is a clean
        # recompute rather than a second helping.
        await derive_all(s, now=NOW)
        await s.commit()


async def _chat_conversation(s, tid: str, user: str) -> None:
    """One Copilot Chat conversation, collected the long way round: the prompt
    message in, then the same rollup the worker runs, so the conversation row
    says what the real one would.

    No reply is collected: ``messages`` only ever holds a prompt now
    (``ck_messages_prompt_only``), so the long way round stops at the one
    message that is actually stored.
    """
    s.add(
        Message(
            conversation_id=tid,
            message_id=f"{tid}-prompt",
            user_id=user,
            kind="prompt",
            created_at=CHAT_AT,
            text="What is our leave policy?",
            text_length=25,
            word_count=5,
            app_class=BIZCHAT,
            conversation_type="bizchat",
            prompt_origin="typed",
        )
    )
    await s.flush()
    await rebuild_conversations(s, [tid])


async def _add_chat() -> None:
    """One Copilot Chat conversation of Alice's, on top of whatever is there."""
    async with SessionLocal() as s:
        await _chat_conversation(s, "chat-1", "alice")
        # The chat judge labels a use case the same way the Cowork judge does,
        # so a question people type into Copilot Chat is a use case too — and it
        # needs a catalogue entry to be grouped under, like any other label.
        s.add(
            ConversationAnalysis(
                conversation_id="chat-1",
                status="ok",
                use_case="Policy questions",
                scored=True,
                delegation_score=6,
            )
        )
        s.add(UseCase(use_case_id="policy-questions", name="Policy questions"))
        s.add(
            UseCaseLabel(
                label_key="policy questions",
                label="Policy questions",
                use_case_id="policy-questions",
            )
        )
        await s.commit()
        await derive_all(s, now=NOW)
        await s.commit()


async def _world() -> None:
    """Both kinds together, which is what every page is checked against: Cowork
    tasks and a question somebody typed into Copilot Chat."""
    await _cowork_world()
    await _add_chat()


@pytest.mark.asyncio
async def test_the_slicer_offers_every_app_that_has_been_collected(client):
    """The bar is drawn once, above every page, so its choices come from one
    route rather than from whichever page happens to be open."""
    await _world()

    r = await client.get("/metrics/filters", headers=_as("alice"))
    assert r.status_code == 200, r.text
    apps = r.json()["apps"]
    assert "Cowork" in apps and "Copilot Chat" in apps
    # Sorted, so the control's order does not depend on who used what first.
    assert apps == sorted(apps)


@pytest.mark.asyncio
async def test_conversations_narrows_to_the_chosen_app(client):
    await _world()

    everything = (await client.get("/metrics/tasks", headers=_as("alice"))).json()
    ids = {t["conversation_id"] for t in everything}
    assert {"chat-1", "typed"} <= ids, "Conversations lists every app since 7b"

    chat = (
        await client.get("/metrics/tasks?app=Copilot+Chat", headers=_as("alice"))
    ).json()
    assert {t["conversation_id"] for t in chat} == {"chat-1"}
    assert chat[0]["app_name"] == "Copilot Chat"
    assert chat[0]["is_cowork"] is False
    # The app and the surface are two different answers and the column shows
    # both: "Copilot Chat" is the app, and it happens at work and on the web.
    assert chat[0]["surface"] == "Copilot Chat at work"

    cowork = (await client.get("/metrics/tasks?app=Cowork", headers=_as("alice"))).json()
    assert "chat-1" not in {t["conversation_id"] for t in cowork}
    assert all(t["is_cowork"] for t in cowork)
    assert all(t["surface"] == "Cowork" for t in cowork)

    # Two apps chosen at once is a union, not an intersection of nothing.
    both = (
        await client.get(
            "/metrics/tasks?app=Cowork&app=Copilot+Chat", headers=_as("alice")
        )
    ).json()
    assert {t["conversation_id"] for t in both} == ids


@pytest.mark.asyncio
async def test_a_row_you_can_see_is_a_row_you_can_open(client):
    """The detail panel dropped its Cowork clause with the page, so a listed
    chat conversation opens — and the parts only a handed-over task can answer
    come back empty rather than invented."""
    await _world()

    r = await client.get("/metrics/tasks/chat-1", headers=_as("alice"))
    assert r.status_code == 200, r.text
    task = r.json()["task"]
    assert task["app_name"] == "Copilot Chat"
    assert task["surface"] == "Copilot Chat at work"
    assert task["is_cowork"] is False
    assert task["credits"] is None
    # Not a null outcome: there is no outcome key at all now. A reply count and
    # an outcome both described something read from Copilot's reply, and both
    # are gone from the payload rather than sent as null.
    assert "outcome" not in task
    assert task["schedule_label"] is None


@pytest.mark.asyncio
async def test_a_use_case_nobody_hands_over_is_still_a_use_case(client):
    """Use cases counts every app since 7b, so a question people only ever type
    into Copilot Chat is listed — with the app it happens in, and with nought
    Cowork tasks behind it, which is what stops a shared Cowork skill being
    recommended for work nobody delegates."""
    await _world()

    r = await client.get("/metrics/use-cases", headers=_as("alice"))
    assert r.status_code == 200, r.text
    rows = {u["use_case_id"]: u for u in r.json()["use_cases"]}
    chat_only = rows["policy-questions"]
    assert chat_only["apps"] == ["Copilot Chat"]
    assert chat_only["cowork_tasks"] == 0

    # And the slicer narrows this page too: choose Cowork and it is gone.
    cowork = await client.get("/metrics/use-cases?app=Cowork", headers=_as("alice"))
    assert "policy-questions" not in {
        u["use_case_id"] for u in cowork.json()["use_cases"]
    }


#: The pages that stay about work somebody handed over to Cowork. The spec
#: names three — Schedules, Wastage, Tools & models — and these are their
#: routes plus the two that answer the same way for the same reason: credits
#: are charged to a Cowork task, and a finding is about one.
COWORK_ONLY_PATHS = (
    "/metrics/schedules",
    "/metrics/findings",
    "/metrics/tools",
    "/metrics/costs",
)


@pytest.mark.asyncio
async def test_a_chat_conversation_moves_not_one_cowork_figure(client):
    """The Cowork-only pages are measured before and after a Copilot Chat
    conversation arrives, and nothing on them moves.

    This is the stronger half of the claim. Comparing ``?app=`` against no
    ``app=`` only shows the slicer is ignored; it would still pass if chat
    conversations had leaked into these figures all along. Taking the figures
    before the chat exists and again afterwards is what proves they count
    handed-over work alone (acceptance 7b.4)."""
    await _cowork_world()

    before = {}
    for path in COWORK_ONLY_PATHS:
        r = await client.get(path, headers=_as("alice"))
        assert r.status_code == 200, (path, r.text)
        before[path] = r.json()

    # These figures are really there, so "unchanged" below is not two empty
    # payloads agreeing with each other.
    assert len(before["/metrics/schedules"]) == 2
    assert before["/metrics/findings"], "the world has wastage findings to move"

    await _add_chat()

    for path in COWORK_ONLY_PATHS:
        r = await client.get(path, headers=_as("alice"))
        assert r.status_code == 200, (path, r.text)
        assert r.json() == before[path], f"{path} counted a chat conversation"


@pytest.mark.asyncio
async def test_a_cowork_page_ignores_the_slicer_rather_than_emptying(client):
    """Somebody arrives at Schedules from Usage with "Copilot Chat" still
    chosen. There is no such thing as a Copilot Chat schedule, so applying the
    choice would show an empty page that reads like nobody has a schedule.
    These pages ignore it, and the bar tells the reader so."""
    await _world()

    for path in COWORK_ONLY_PATHS:
        plain = await client.get(path, headers=_as("alice"))
        sliced = await client.get(f"{path}?app=Copilot+Chat", headers=_as("alice"))
        assert plain.status_code == 200, plain.text
        assert sliced.status_code == 200, sliced.text
        assert sliced.json() == plain.json(), path

    # The schedules the world has are really there, so "unchanged" above is not
    # two empty payloads agreeing with each other.
    assert len((await client.get("/metrics/schedules", headers=_as("alice"))).json()) == 2


@pytest.mark.asyncio
async def test_the_one_all_app_figure_on_wastage_drops_both_cowork_slicers(client):
    """Wastage gained one figure that counts every Copilot app in phase 7d —
    the licences nobody is using — and two of the slicers in the bar would
    narrow it back to Cowork without anything on screen saying so.

    *Copilot app* is the obvious one, and it is hidden on this page because the
    page cannot apply it. A choice carried in from Usage would be applied by
    exactly one card, silently turning "licences nobody is using" into "licence
    holders who used no Copilot Chat" — a different and much larger number.

    *Task type* is the dangerous one, because it is **not** hidden: it sits in
    the bar on every page. It reads Cowork's ``conversation_insights.kind``, and
    every other app's conversations have no insight row, so they arrive through
    ``coalesce(..., "typed")``. Choosing "Scheduled run" would therefore count
    Dana — who asks Copilot Chat things — as a licence nobody is using, making
    this card contradict the sentence printed on it. Nothing else on Wastage
    honours Task type either: ``/metrics/findings`` filters on the four person
    slicers alone.

    Both are the filter-that-looks-applied ``docs/parity.md`` row 33 forbids.

    Dana is what makes this a real check rather than two empty payloads
    agreeing: her only activity is a Copilot Chat conversation, so honouring
    either slicer would add her to the count and the figures would differ.
    """
    await _world()
    async with SessionLocal() as s:
        # Alice already has her Cowork tasks and her chat question; Dana has
        # chat alone; Erin has used nothing anywhere.
        for user_id in ("alice", "dana", "erin"):
            s.add(LicensedUser(user_id=user_id))
        for user_id, name in (("dana", "Dana"), ("erin", "Erin")):
            s.add(EntraUser(user_id=user_id, display_name=name, department="Archive"))
        await s.flush()
        await _chat_conversation(s, "chat-dana", "dana")
        await s.commit()

    path = "/metrics/findings/licences"
    plain = await client.get(path, headers=_as("alice"))
    assert plain.status_code == 200, plain.text
    # Erin's licence and nobody else's, out of the three that exist.
    assert [f["weight"] for f in plain.json()] == [1]
    assert plain.json()[0]["evidence"]["licensed"] == 3

    for query in (
        "app=Copilot+Chat",
        "app=Cowork",
        "app=Cowork&app=Copilot+Chat",
        # Task type, which is in the bar on this page and which nothing else on
        # it honours. "scheduled" is the one that would do the damage: no
        # Copilot Chat conversation has it, so honouring it would make every
        # chat-only licence holder look unused.
        "kind=scheduled",
        "kind=typed",
        "kind=scheduled&kind=likely_scheduled",
        # Both at once, which is what actually arrives from the Usage page.
        "app=Cowork&kind=scheduled",
    ):
        sliced = await client.get(f"{path}?{query}", headers=_as("alice"))
        assert sliced.status_code == 200, sliced.text
        assert sliced.json() == plain.json(), query

    # The person slicers are kept, which is the other half: narrowing the page
    # to a department has to narrow this card with it. Dana and Erin are both
    # in Archive, so the denominator drops from three licences to two.
    archive = await client.get(f"{path}?department=Archive", headers=_as("alice"))
    assert archive.status_code == 200, archive.text
    assert archive.json()[0]["evidence"]["licensed"] == 2
    assert archive.json()[0]["weight"] == 1


@pytest.mark.asyncio
async def test_the_widened_pages_take_the_slicer_and_the_narrow_ones_still_answer(client):
    """Every page the bar sits above answers with ``app=`` set, whether or not
    it honours it. A 422 here would mean the shared bar breaks a page the
    moment somebody carries a selection onto it."""
    await _world()

    for path in (
        "/metrics/tasks",
        "/metrics/use-cases",
        "/metrics/patterns",
        "/metrics/schedules",
        "/metrics/tools",
        "/metrics/findings/licences",
        "/metrics/summary",
        "/metrics/daily",
        "/metrics/analysis",
        "/metrics/exec/summary",
    ):
        r = await client.get(f"{path}?app=Cowork", headers=_as("alice"))
        assert r.status_code == 200, (path, r.text)
