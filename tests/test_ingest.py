"""Collection engine tests using an in-memory fake Graph client.

Verifies that every Copilot app's interactions are stored and labelled with the
app they came from, that no app filter is asked of Graph, that upserts are
idempotent, that conversations are rebuilt from their messages, that watermarks
advance (and are re-read with an overlap), and that a ``job_runs`` record is
written.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import func, select

from shared.db import SessionLocal
from shared.models import (
    AppConfig,
    EntraUser,
    IngestState,
    JobRun,
    LicenseCount,
    LicensedUser,
    Message,
    Conversation,
)
from tests._payloads import BIZCHAT, COWORK, prompt, response
from worker.ingest import OVERLAP, run_ingest

NOW = datetime(2026, 10, 13, 2, 0, 0, tzinfo=timezone.utc)
SKU = "639dec6b-bb19-468b-871c-c5c441c4b0cb"
COPILOT_PLAN = "3f30311c-6b1e-48a4-ab79-725b469da960"


class FakeGraph:
    """Implements the subset of GraphClient the engine calls."""

    def __init__(self, *, licensed, skus, directory, interactions):
        self._licensed = licensed
        self._skus = skus
        self._directory = directory
        self._interactions = interactions
        self.calls: list[dict] = []
        self.closed = False

    async def iter_licensed_users(self, sku_ids):
        for u in self._licensed:
            yield u

    async def get_subscribed_skus(self):
        return self._skus

    async def iter_directory_users(self):
        for u in self._directory:
            yield u

    async def iter_enterprise_interactions(
        self, user_id, since, until, *, page_size=100
    ):
        self.calls.append({"user": user_id, "since": since, "until": until})
        for raw in self._interactions.get(user_id, []):
            yield raw

    async def aclose(self):
        self.closed = True


def _config() -> AppConfig:
    return AppConfig(
        id=1,
        tenant_id="tenant",
        client_id="client",
        client_secret_encrypted="x",
        copilot_sku_ids=[SKU],
        backfill_days=30,
    )


def _fake_graph(interactions=None) -> FakeGraph:
    licensed = [
        {"id": "user-1", "assignedLicenses": [{"skuId": SKU, "disabledPlans": []}]},
        {"id": "user-2", "assignedLicenses": [{"skuId": SKU, "disabledPlans": []}]},
    ]
    skus = [
        {
            "skuId": SKU,
            "capabilityStatus": "Enabled",
            "servicePlans": [{"servicePlanId": COPILOT_PLAN}],
            "consumedUnits": 2,
            "prepaidUnits": {"enabled": 5, "suspended": 0, "warning": 0, "lockedOut": 0},
        },
        {"skuId": "other-sku", "consumedUnits": 100, "prepaidUnits": {"enabled": 200}},
    ]
    directory = [
        {
            "id": "user-1",
            "userPrincipalName": "alice@strantheavy.example",
            "mail": "alice@strantheavy.example",
            "userType": "Member",
            "accountEnabled": True,
            "displayName": "Alice",
            "assignedLicenses": [{"skuId": SKU, "disabledPlans": []}],
            "manager": {"id": "mgr-1"},
        },
        {  # excluded: onmicrosoft.com service account
            "id": "svc",
            "userPrincipalName": "svc@strantheavy.onmicrosoft.com",
            "mail": "svc@strantheavy.onmicrosoft.com",
            "userType": "Member",
            "accountEnabled": True,
        },
    ]
    if interactions is None:
        interactions = {
            "user-1": [
                prompt("1001", "2026-10-12T22:00:00Z", "Draft the board pack.", session="19:a"),
                response("1002", "2026-10-12T22:02:00Z", None, session="19:a"),
                response("1003", "2026-10-12T22:04:00Z", "Done.", session="19:a"),
                # A Copilot Chat conversation, which collection now keeps.
                prompt("1004", "2026-10-12T23:00:00Z", "Hello", session="19:b",
                       app_class=BIZCHAT),
            ],
            "user-2": [
                prompt("2001", "2026-10-12T23:30:00Z", "Summarise my inbox.", session="19:c",
                       user_id="user-2"),
                response("2002", "2026-10-12T23:31:00Z", "You have 4 unread.", session="19:c"),
            ],
        }
    return FakeGraph(
        licensed=licensed, skus=skus, directory=directory, interactions=interactions
    )


@pytest.mark.asyncio
async def test_run_ingest_populates_tables():
    graph = _fake_graph()
    stats = await run_ingest(SessionLocal, graph=graph, config=_config(), now=NOW)

    assert stats["licensed_users"] == 2
    assert stats["license_counts"] == 1  # only the Copilot SKU
    # Six interactions were offered and three prompts stored: ``transform_message``
    # drops everything that is not a ``userPrompt`` (worker/transforms.py), so the
    # two figures are now the same number on every run.
    assert stats["copilot"]["messages"] == 3  # every app is kept, Cowork or not
    assert stats["copilot"]["prompts"] == 3
    assert stats["entra_users"] == 1  # svc account excluded

    async with SessionLocal() as s:
        msgs = (await s.execute(select(Message))).scalars().all()
        # The prompt out of each of the three conversations, Cowork and Copilot
        # Chat alike. The three replies beside them are never stored.
        assert {m.message_id for m in msgs} == {"1001", "1004", "2001"}
        tasks = {t.conversation_id: t for t in (await s.execute(select(Conversation))).scalars().all()}
        assert set(tasks) == {"19:a", "19:b", "19:c"}
        a = tasks["19:a"]
        assert a.user_id == "user-1"
        # The one prompt in the conversation, and nothing at all about the two
        # replies beside it: the reply columns are written as NULL on every
        # rebuild. A fabricated zero is the exact claim this change exists to
        # stop making — "Copilot replied nothing" and "replies were never kept"
        # are different statements, and only the second is true.
        assert a.prompt_count == 1
        assert a.response_count is None
        assert a.empty_response_count is None
        assert a.first_prompt_id == "1001"
        # Elapsed time was the span from the first prompt to the last reply, so
        # it is unavailable too rather than quietly becoming something else.
        assert a.elapsed_seconds is None
        # Each conversation records which Copilot app it belongs to, and only
        # the Cowork one is a Cowork task.
        assert a.app_class == COWORK and a.app_name == "Cowork"
        assert a.is_cowork is True
        b = tasks["19:b"]
        assert b.app_class == BIZCHAT and b.app_name == "Copilot Chat"
        assert b.conversation_type == "bizchat"
        assert b.is_cowork is False

        assert (await s.execute(select(func.count()).select_from(LicensedUser))).scalar_one() == 2
        assert (await s.execute(select(func.count()).select_from(LicenseCount))).scalar_one() == 1
        entra = (await s.execute(select(EntraUser))).scalars().all()
        assert len(entra) == 1
        assert entra[0].manager_id == "mgr-1"
        assert entra[0].has_copilot_license is True

        job = (await s.execute(select(JobRun))).scalars().one()
        assert job.status == "success"


@pytest.mark.asyncio
async def test_run_ingest_is_idempotent():
    await run_ingest(SessionLocal, graph=_fake_graph(), config=_config(), now=NOW)
    await run_ingest(SessionLocal, graph=_fake_graph(), config=_config(), now=NOW)

    async with SessionLocal() as s:
        # The same three prompts the first run stored, not six rows: re-reading
        # the same window upserts rather than duplicates.
        assert (await s.execute(select(func.count()).select_from(Message))).scalar_one() == 3
        assert (await s.execute(select(func.count()).select_from(Conversation))).scalar_one() == 3


@pytest.mark.asyncio
async def test_a_later_run_extends_a_task_it_already_holds():
    """Cowork keeps posting after a run has read a task; the next run adds to it.

    The later run used to carry nothing but the task's two replies, which are no
    longer stored at all — so as written it had become a test that a second run
    changes nothing. What still extends a task is the person asking it something
    else, so that is what the second run brings, with a reply alongside it to
    show that the reply is the part which does *not* move the task on.
    """
    first = {"user-1": [prompt("1001", "2026-10-12T22:00:00Z", session="19:a")]}
    await run_ingest(SessionLocal, graph=_fake_graph(first), config=_config(), now=NOW)

    later = {
        "user-1": [
            prompt("1002", "2026-10-13T01:58:00Z", "Any news on the board pack?",
                   session="19:a"),
            response("1003", "2026-10-13T02:30:00Z", "Done", session="19:a"),
        ]
    }
    await run_ingest(
        SessionLocal, graph=_fake_graph(later), config=_config(),
        now=NOW + timedelta(hours=1),
    )
    async with SessionLocal() as s:
        task = await s.get(Conversation, "19:a")
        # Both runs' prompts, because the rollup is rebuilt from everything
        # stored against the task rather than incremented by the run that is
        # writing — one prompt from the first run and one from the second.
        assert task.prompt_count == 2
        # Never 0: a fabricated zero is the exact claim this change exists to
        # stop making, so "unavailable" is stored as NULL.
        assert task.response_count is None
        assert task.first_prompt_id == "1001"
        # The second prompt is what moved the task on. The reply half an hour
        # after it did not, because it was never written down.
        assert task.last_activity_at.replace(tzinfo=timezone.utc) == datetime(
            2026, 10, 13, 1, 58, tzinfo=timezone.utc
        )
        # Elapsed time ran to the last reply, so it is unavailable rather than
        # quietly re-measured between the prompts.
        assert task.elapsed_seconds is None


@pytest.mark.asyncio
async def test_watermark_advances_and_is_reread_with_an_overlap():
    await run_ingest(SessionLocal, graph=_fake_graph(), config=_config(), now=NOW)
    async with SessionLocal() as s:
        states = (await s.execute(select(IngestState))).scalars().all()
        keys = {st.key for st in states}
        assert {"copilot:user-1", "copilot:user-2"} <= keys
        for st in states:
            assert st.watermark is not None
            assert st.last_status == "ok"

    graph = _fake_graph({})
    later = NOW + timedelta(hours=6)
    await run_ingest(SessionLocal, graph=graph, config=_config(), now=later)
    for call in graph.calls:
        assert call["since"] == NOW - OVERLAP
        assert call["until"] == later


@pytest.mark.asyncio
async def test_a_tenant_with_no_copilot_subscription_asks_graph_for_nothing(session):
    """An empty granting set must not become an empty Graph $filter.

    Built from no SKUs, the filter clause is blank, and Graph either rejects it
    or honours it as "no filter" and answers with the whole directory — on every
    ingest. So the snapshot is cleared and the call is never made.
    """
    from worker.ingest import sync_licensed_users

    session.add(LicensedUser(user_id="stale-user"))
    await session.commit()

    class Tripwire:
        asked = False

        async def iter_licensed_users(self, sku_ids):
            Tripwire.asked = True
            if False:  # pragma: no cover - never reached
                yield {}

        async def get_subscribed_skus(self):
            return []

    count = await sync_licensed_users(session, Tripwire(), _config(), set())
    await session.commit()

    assert count == 0
    assert Tripwire.asked is False
    remaining = await session.scalar(select(func.count()).select_from(LicensedUser))
    assert remaining == 0


class _StubAuth:
    """Stands in for ``GraphAuth`` so a real client can be built without Entra.

    The client is built properly rather than through ``__new__``, because where
    it sends its requests now comes from settings read in ``__init__``
    (`shared/config.py`, the scale test) — a client with no constructor run has
    no addresses at all.
    """

    is_static = True

    async def token(self, scopes: list[str] | None = None, *, force: bool = False) -> str:
        return "stub-token"


@pytest.mark.asyncio
async def test_the_graph_client_yields_nothing_for_an_empty_sku_list():
    """The guard is in the client too, so any other caller is covered."""
    from worker.graph import GraphClient

    client = GraphClient(_StubAuth())  # type: ignore[arg-type]
    try:
        assert [u async for u in client.iter_licensed_users([])] == []
    finally:
        await client.aclose()


@pytest.mark.asyncio
async def test_the_graph_client_sends_both_date_bounds_and_no_app_filter():
    """Both bounds, because the endpoint rejects a one-sided date filter — and
    no ``appClass`` clause, because phase 3 collects every Copilot app."""
    from worker.graph import GraphClient

    seen: dict = {}

    async def fake_paged(url, *, params=None, require_complete=False):
        assert require_complete
        seen.update(params or {})
        if False:  # pragma: no cover
            yield {}

    client = GraphClient(_StubAuth())  # type: ignore[arg-type]
    client._paged = fake_paged  # type: ignore[method-assign]
    since = datetime(2026, 7, 1, tzinfo=timezone.utc)
    try:
        async for _ in client.iter_enterprise_interactions("u", since, NOW):
            pass
    finally:
        await client.aclose()
    assert seen["$filter"] == (
        "createdDateTime gt 2026-07-01T00:00:00Z "
        "and createdDateTime lt 2026-10-13T02:00:00Z"
    )
    assert "appClass" not in seen["$filter"]
