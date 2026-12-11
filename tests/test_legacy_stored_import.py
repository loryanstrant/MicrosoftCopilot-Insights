"""Fictional legacy-import regressions: attested ownership restores content links.

Stored content older than tenant stamping carries no owner, so the complete
identity join cannot reach it and a canonical prompt loses its wording, its
task context and its exclusion. The attested import is the only path allowed to
supply that ownership, and only for content that has none.
"""
import pytest
from sqlalchemy import func, select, update

from api.observed_usage import prompt_population
from api.usage import AppFilter
from shared.db import SessionLocal
from shared.models import AppConfig, ConversationInsight, Message, UsageObservation, UsagePrompt, UsageSourceRecord
from tests.test_dual_source_usage import NOW, TENANT, history, seed_account
from worker.ingest import store_messages
from worker.transforms import transform_message
from worker.usage_reconcile import import_stored_sources, rebuild

OTHER = "other-fictional-tenant"


async def legacy_world(session, raws=None):
    """Content stored before tenant stamping: no owner and no source envelope."""
    raws = raws or [history(text="A fictional legacy brief")]
    for raw in raws:
        raw["locale"] = "en-AU"
    # Written while nothing was configured, which is how the stored rows of an
    # installation older than this evidence model were left without an owner.
    assert await session.get(AppConfig, 1) is None
    await store_messages(session, [transform_message(raw, "u1") for raw in raws])
    await session.commit()
    await seed_account(session)
    for raw in raws:
        session.add(ConversationInsight(conversation_id=raw["sessionId"], kind="scheduled"))
    await session.commit()
    assert set((await session.scalars(select(Message.tenant_id))).all()) == {None}
    assert await session.scalar(select(func.count()).select_from(UsageSourceRecord)) == 0
    return raws


async def canonical(session, f=None):
    p = prompt_population(f or AppFilter(), validation=True)
    return [dict(r) for r in (await session.execute(select(p))).mappings()]


async def test_attested_import_restores_wording_context_and_exclusion(session):
    raw = (await legacy_world(session))[0]
    counts = await import_stored_sources(SessionLocal, tenant_id=TENANT, single_tenant_attested=True)
    assert counts == {"history": 1, "audit": 0, "content_tenant_stamped": 1}
    await rebuild(SessionLocal)
    session.expire_all()
    rows = await canonical(session)
    assert len(rows) == 1
    row = rows[0]
    # The content join itself, not a loosened one: the canonical prompt reaches
    # its own stored History row and everything hanging off it.
    assert (row["history_conversation_id"], row["history_message_id"]) == ("t1", "m1")
    assert row["raw_json"] == raw and row["locale"] == "en-AU"
    assert row["conversation_type"] == "bizchat" and row["chat_type"] == "Work"
    assert row["kind"] == "scheduled" and not row["excluded"]
    assert row["history"] and not row["audit"] and row["content_available"]
    # Identity and count come from the canonical evidence, which is unchanged.
    assert row["message_id"] == "m1" and row["source_conversation_id"] == "t1"
    assert await session.scalar(select(func.count()).select_from(UsagePrompt)) == 1
    stored = (await session.scalars(select(Message))).one()
    assert stored.tenant_id == TENANT and stored.raw_json == raw
    assert stored.text == "A fictional legacy brief" and stored.created_at is not None
    insight = await session.get(ConversationInsight, "t1")
    insight.excluded = True
    await session.commit()
    assert await canonical(session) == []
    included = await canonical(session, AppFilter(include_excluded=True))
    assert len(included) == 1 and included[0]["excluded"]
    assert await session.scalar(select(func.count()).select_from(UsagePrompt)) == 1


async def test_repeating_the_import_adds_no_prompt_envelope_or_stamp(session):
    await legacy_world(session)
    await import_stored_sources(SessionLocal, tenant_id=TENANT, single_tenant_attested=True)
    first = await rebuild(SessionLocal)
    session.expire_all()
    before = await canonical(session)
    identities = set((await session.scalars(select(UsagePrompt.identity).where(
        UsagePrompt.revision == first))).all())
    again = await import_stored_sources(SessionLocal, tenant_id=TENANT, single_tenant_attested=True)
    assert again == {"history": 1, "audit": 0, "content_tenant_stamped": 0}
    second = await rebuild(SessionLocal)
    session.expire_all()
    assert set((await session.scalars(select(UsagePrompt.identity).where(
        UsagePrompt.revision == second))).all()) == identities
    assert await session.scalar(select(func.count()).select_from(UsageSourceRecord)) == 1
    assert await canonical(session) == before
    assert (await session.scalars(select(Message.tenant_id))).all() == [TENANT]


async def test_content_already_owned_by_the_attested_tenant_is_left_alone(session):
    await seed_account(session)
    raw = history(text="A fictional current brief")
    await store_messages(session, [transform_message(raw, "u1")])
    await session.commit()
    stored = (await session.scalars(select(Message))).one()
    text, stamped_at = stored.text, stored.ingested_at
    assert stored.tenant_id == TENANT
    counts = await import_stored_sources(SessionLocal, tenant_id=TENANT, single_tenant_attested=True)
    assert counts["content_tenant_stamped"] == 0
    session.expire_all()
    stored = (await session.scalars(select(Message))).one()
    assert stored.tenant_id == TENANT and stored.text == text and stored.raw_json == raw
    assert stored.ingested_at == stamped_at


@pytest.mark.parametrize("prior_owner", [None, ""])
async def test_ownership_only_import_preserves_every_other_message_field(session, prior_owner):
    await legacy_world(session)
    await session.execute(update(Message).values(tenant_id=prior_owner, ingested_at=NOW))
    await session.commit()
    before = dict((await session.execute(select(Message.__table__))).mappings().one())

    counts = await import_stored_sources(SessionLocal, tenant_id=TENANT, single_tenant_attested=True)
    assert counts["content_tenant_stamped"] == 1
    session.expire_all()
    after = dict((await session.execute(select(Message.__table__))).mappings().one())
    assert after["tenant_id"] == TENANT
    assert {**after, "tenant_id": prior_owner} == before

    # A changed timestamp would create a false reread observation next time.
    await import_stored_sources(SessionLocal, tenant_id=TENANT, single_tenant_attested=True)
    assert await session.scalar(select(func.count()).select_from(UsageObservation)) == 1


async def test_content_owned_by_another_tenant_refuses_the_whole_import(session, monkeypatch):
    from worker import usage_reconcile
    await legacy_world(session)
    foreign = history(mid="m2", thread="t2", text="Another tenant's fictional brief")
    session.add(Message(conversation_id="t2", message_id="m2", user_id="u1", tenant_id=OTHER,
        kind="prompt", created_at=NOW, text=foreign["body"]["content"], raw_json=foreign))
    await session.commit()
    # One row per chunk, so the refusal has to come before the first chunk is
    # written rather than when the other tenant's row is reached.
    monkeypatch.setattr(usage_reconcile, "CHUNK", 1)
    with pytest.raises(ValueError, match="other than the verified attestation"):
        await import_stored_sources(SessionLocal, tenant_id=TENANT, single_tenant_attested=True)
    session.expire_all()
    # Refused before anything was written: no envelope, no stamp, and the other
    # tenant's row exactly as it was.
    assert await session.scalar(select(func.count()).select_from(UsageSourceRecord)) == 0
    assert {m.message_id: m.tenant_id for m in (await session.scalars(select(Message))).all()} == {
        "m1": None, "m2": OTHER}


async def test_no_attestation_or_a_different_configured_tenant_writes_nothing(session):
    await legacy_world(session)
    with pytest.raises(ValueError, match="attestation"):
        await import_stored_sources(SessionLocal, tenant_id=TENANT)
    with pytest.raises(ValueError, match="configured tenant"):
        await import_stored_sources(SessionLocal, tenant_id=OTHER, single_tenant_attested=True)
    session.expire_all()
    assert await session.scalar(select(func.count()).select_from(UsageSourceRecord)) == 0
    assert (await session.scalars(select(Message.tenant_id))).all() == [None]


async def test_a_tenant_changed_midway_binds_nothing_further(session, monkeypatch):
    from worker import usage_reconcile
    await legacy_world(session, [history(text="A fictional legacy brief"),
                                 history(mid="m2", thread="t2", text="A later fictional legacy brief")])
    original = usage_reconcile.store_source_records

    async def reconfigure_after_the_first_chunk(chunk_session, *args, **kwargs):
        result = await original(chunk_session, *args, **kwargs)
        cfg = await chunk_session.get(AppConfig, 1)
        if cfg.tenant_id == TENANT:
            cfg.tenant_id = OTHER
        return result

    monkeypatch.setattr(usage_reconcile, "CHUNK", 1)
    monkeypatch.setattr(usage_reconcile, "store_source_records", reconfigure_after_the_first_chunk)
    with pytest.raises(ValueError, match="configured tenant"):
        await import_stored_sources(SessionLocal, tenant_id=TENANT, single_tenant_attested=True)
    session.expire_all()
    assert {m.message_id: m.tenant_id for m in (await session.scalars(select(Message))).all()} == {
        "m1": TENANT, "m2": None}


async def test_foreign_ownership_appearing_mid_import_preserves_committed_chunks(session, monkeypatch):
    from worker import usage_reconcile
    await legacy_world(session, [history(), history(mid="m2", thread="t2")])
    original = usage_reconcile.store_source_records

    async def add_foreign_ownership(chunk_session, *args, **kwargs):
        result = await original(chunk_session, *args, **kwargs)
        await chunk_session.execute(update(Message).where(Message.message_id == "m2").values(tenant_id=OTHER))
        return result

    monkeypatch.setattr(usage_reconcile, "CHUNK", 1)
    monkeypatch.setattr(usage_reconcile, "store_source_records", add_foreign_ownership)
    with pytest.raises(ValueError, match="import stopped"):
        await import_stored_sources(SessionLocal, tenant_id=TENANT, single_tenant_attested=True)
    session.expire_all()
    assert await session.scalar(select(func.count()).select_from(UsageSourceRecord)) == 1
    assert {m.message_id: m.tenant_id for m in (await session.scalars(select(Message))).all()} == {
        "m1": TENANT, "m2": OTHER}
