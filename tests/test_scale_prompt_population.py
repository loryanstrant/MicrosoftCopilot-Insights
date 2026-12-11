"""Scale truth counts user prompts and verifies complete identities, not totals alone."""
from datetime import datetime, timedelta, timezone

import pytest
import sqlalchemy as sa

from shared.db import SessionLocal
from shared.models import Message
from tests.scale.run import ScaleResult, expected_messages, verify_prompt_identities
from tests.scale.tenant import TENANT_ID, FakeTenant, TenantSpec

START = datetime(2026, 12, 1, tzinfo=timezone.utc)
END = START + timedelta(days=1)


class FixtureTenant:
    def __init__(self, records):
        self.records = records

    def interactions(self, user_id, since, until):
        assert (since, until) == (START, END)
        return self.records.get(user_id, [])


def record(mid, kind="userPrompt"):
    return {"id": mid, "sessionId": "fictional-conversation", "interactionType": kind}


async def put(session, mid="p1", *, user="u1", tenant=TENANT_ID, kind="prompt"):
    session.add(Message(conversation_id="fictional-conversation", message_id=mid,
                        user_id=user, tenant_id=tenant, kind=kind, created_at=START,
                        text="A fictional request.", text_length=20, word_count=3))
    await session.commit()


def test_expected_population_excludes_responses_and_deduplicates_prompt_identities():
    tenant = FixtureTenant({"u1": [record("p1"), record("r1", "aiResponse"), record("p1"), record("p2")]})
    assert expected_messages(tenant, ["u1"], START, END) == 2


def test_fixture_collection_population_excludes_declared_disabled_plans():
    tenant = FakeTenant(TenantSpec(users=40, licensed_share=0.75))
    assert len(tenant.collection_user_ids) == 29
    assert tenant.licensed_ids[19] not in tenant.collection_user_ids
    assert all(uid in tenant.licensed_ids for uid in tenant.collection_user_ids)


async def test_exact_prompt_identity_match(session):
    await put(session)
    tenant = FixtureTenant({"u1": [record("p1"), record("r1", "aiResponse")]})
    assert await verify_prompt_identities(SessionLocal, tenant, ["u1"], START, END) == (1, 0, 0, 0)


async def test_equal_counts_do_not_hide_an_unexpected_prompt_identity(session):
    await put(session, "not-the-expected-prompt")
    tenant = FixtureTenant({"u1": [record("p1")]})
    result = await verify_prompt_identities(SessionLocal, tenant, ["u1"], START, END)
    assert result == (1, 1, 1, 0)
    scale = ScaleResult(profile="fictional", users=1, messages=1, prompts=1, expected_messages=result[0],
                        retained_interaction_type="userPrompt",
                        prompt_identity_sets_verified=True, missing_prompt_identities=result[1],
                        unexpected_prompt_identities=result[2], non_prompt_messages=result[3])
    assert scale.collected_everything is False
    assert "1 missing" in scale.report() and "1 unexpected" in scale.report()


@pytest.mark.parametrize("user,tenant_id", [("different-account", TENANT_ID), ("u1", "different-tenant"), ("u1", None)])
async def test_complete_account_and_tenant_namespace_is_required(session, user, tenant_id):
    await put(session, user=user, tenant=tenant_id)
    tenant = FixtureTenant({"u1": [record("p1")]})
    assert await verify_prompt_identities(SessionLocal, tenant, ["u1"], START, END) == (1, 1, 1, 0)


async def test_an_entire_missing_account_is_counted(session):
    tenant = FixtureTenant({"u1": [record("p1"), record("p2")]})
    assert await verify_prompt_identities(SessionLocal, tenant, ["u1"], START, END) == (2, 2, 0, 0)


async def test_a_response_row_is_not_accepted_even_with_the_expected_identity(session):
    assert session.get_bind().dialect.name == "sqlite"
    await session.execute(sa.text("PRAGMA ignore_check_constraints=ON"))
    try:
        session.add(Message(conversation_id="fictional-conversation", message_id="p1", user_id="u1",
                            tenant_id=TENANT_ID, kind="response", text="Fictional response.",
                            text_length=20, word_count=2))
        await session.flush()
    finally:
        await session.execute(sa.text("PRAGMA ignore_check_constraints=OFF"))
    await session.commit()
    tenant = FixtureTenant({"u1": [record("p1")]})
    assert await verify_prompt_identities(SessionLocal, tenant, ["u1"], START, END) == (1, 0, 0, 1)


def test_a_count_match_without_identity_verification_is_not_a_pass():
    result = ScaleResult(profile="fictional", users=1, messages=1, prompts=1, expected_messages=1,
                         retained_interaction_type="userPrompt")
    assert result.collected_everything is False
    assert result.report().startswith("Prompt identity verification did not complete.")
    result.prompt_identity_sets_verified = True
    assert result.collected_everything is True
    assert "every expected user prompt" in result.report()


def test_old_results_without_a_retention_marker_are_not_reinterpreted():
    old = ScaleResult(profile="historical", users=1, messages=2, expected_messages=2, prompts=1)
    assert old.retained_interaction_type is None
    assert old.collected_everything is False
    assert "not reinterpreted" in old.report()
    assert "retained prompt rows" not in old.report()
