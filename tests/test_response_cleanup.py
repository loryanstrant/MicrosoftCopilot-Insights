"""Guarded response cleanup on fictional legacy rows, never a live database."""
from copy import deepcopy
from datetime import datetime, timezone
import hashlib
import json

import pytest
import sqlalchemy as sa

from scripts import cleanup_responses as cleanup
from shared.db import Base, SessionLocal
from shared import models as m
from shared.copilot_apps import COWORK_APP_CLASS
from shared.usage_facts import RULE_VERSION, extract, identity_key, reconcile

T = datetime(2026, 12, 1, 2, 0, tzinfo=timezone.utc)
PROMPT = "Prepare a maintenance brief with the dates."
CANARY = "FICTIONAL_REPLY_CANARY"


def raw(kind="userPrompt", mid="p1"):
    return {"id": mid, "sessionId": "fictional-thread", "interactionType": kind,
            "createdDateTime": T.isoformat(), "appClass": COWORK_APP_CLASS,
            "body": {"content": PROMPT if kind == "userPrompt" else CANARY}}


async def seed_legacy(session, *, allow_postgres_legacy=False):
    sqlite = session.get_bind().dialect.name == "sqlite"
    if not sqlite and not allow_postgres_legacy:
        raise AssertionError("PostgreSQL fixtures require an explicitly disposable database")
    # Fixture-only equivalent of a PostgreSQL NOT VALID check: put the legacy
    # rows in first, then enforce the constraint on every subsequent write.
    if sqlite:
        await session.execute(sa.text("PRAGMA ignore_check_constraints=ON"))
    try:
        prompt = raw()
        prompt["related"] = [raw("aiResponse", "r1")]
        session.add(m.AppConfig(id=1, tenant_id="fictional-tenant", time_zone="Australia/Sydney"))
        session.add(m.EntraUser(user_id="fictional-user", display_name="Demo operator"))
        session.add_all([
            m.Message(conversation_id="fictional-thread", message_id="p1", user_id="fictional-user",
                      tenant_id="fictional-tenant", kind="prompt", text=PROMPT, text_length=len(PROMPT),
                      word_count=len(PROMPT.split()), created_at=T, ingested_at=T,
                      app_class=COWORK_APP_CLASS, raw_json=prompt),
            m.Message(conversation_id="fictional-thread", message_id="r1", user_id="fictional-user",
                      tenant_id="fictional-tenant", kind="response", text=CANARY, text_length=len(CANARY),
                      word_count=1, created_at=T, ingested_at=T, raw_json=raw("aiResponse", "r1")),
            m.MessageAnalysis(conversation_id="fictional-thread", message_id="r1", prompt_index=0),
            m.Conversation(conversation_id="fictional-thread", user_id="fictional-user", is_cowork=True,
                           prompt_count=1, response_count=1, empty_response_count=0, elapsed_seconds=120),
            m.ConversationInsight(conversation_id="fictional-thread", kind="typed", empty_result=False,
                                  active_seconds=30, waiting_seconds=60, longest_wait_seconds=60,
                                  waited_for_approval=True),
            m.Schedule(schedule_id="fictional-schedule", user_id="fictional-user", kind="scheduled",
                       cadence="daily", cadence_label="Daily", runs=1, empty_runs=1, active_seconds=30),
            m.Finding(finding_id="fictional-empty", kind="empty_runs", severity="low", title="Old finding",
                      detail=CANARY, suggestion=CANARY, weight=1, evidence={"quote": CANARY}),
            m.ConversationAnalysis(conversation_id="fictional-thread", status="ok", model="fictional-model",
                                   input_hash="original-hash", framework_version=1, delegation_score=7,
                                   scored=True, goal=3, context=1, sources=2, expectation=2,
                                   legacy_basis="response_visible", analysed_at=T, error=CANARY,
                                   summary=CANARY, insight=CANARY, coaching_tip=CANARY, better_prompt=CANARY,
                                   outcome="completed", outcome_reason=CANARY,
                                   lever_detail={"goal": {"applies": True, "quote": "maintenance brief",
                                                          "reason": CANARY, "tip": CANARY,
                                                          "checks": {"present": True}},
                                                 "context": {"quote": CANARY}}),
            m.PromptFrustration(conversation_id="fictional-thread", message_id="p1", status="ok",
                                classifier_version="frustration-1", frustration="present", correction="present",
                                evidence={"correction": {"intervening_response": {"quote": CANARY}}}),
            m.IngestState(key="fictional", watermark=T, detail={"retry_since": T.isoformat(), "error": CANARY}),
            m.JobRun(job_name="fictional-job", status="failed", stats={"analysed": 1, "error": CANARY,
                                                                       "unknown": CANARY}),
            m.UsageReadStaging(read_id="fictional-read", ordinal=0, payload=raw("aiResponse", "r1")),
        ])
        await session.flush()
    finally:
        if sqlite:
            await session.execute(sa.text("PRAGMA ignore_check_constraints=OFF"))
    audit = {"id": "a1", "auditData": {"Id": "a1", "OrganizationId": "fictional-tenant",
             "UserKey": "fictional-user", "Workload": "Copilot", "Operation": "CopilotInteraction",
             "AppIdentity": "Copilot.M365Copilot.Cowork", "CreationTime": T.isoformat(),
             "UnknownPayload": CANARY, "CopilotEventData": {"ThreadId": "fictional-thread",
             "AppHost": "Cowork", "Messages": [{"Id": "p1", "isPrompt": True}],
             "AISystemPlugin": [{"Name": "Bash"}], "body": CANARY}}}
    envelope_prompt = m.UsageSourceRecord(fingerprint="fictional-prompt", tenant_id="fictional-tenant",
        source="history", source_id="p1", account_id="fictional-user", payload=deepcopy(prompt), observed_at=T)
    envelope_reply = m.UsageSourceRecord(fingerprint="fictional-response", tenant_id="fictional-tenant",
        source="history", source_id="p1", account_id="fictional-user", payload=raw("aiResponse"), observed_at=T)
    envelope_audit = m.UsageSourceRecord(fingerprint="fictional-audit", tenant_id="fictional-tenant",
        source="audit", source_id="a1", account_id="fictional-user", payload=audit, observed_at=T)
    session.add_all([envelope_prompt, envelope_reply, envelope_audit])
    session.add(m.AuditRecord(record_id="a1", raw_payload=audit, event=audit["auditData"]["CopilotEventData"]))
    session.add(m.UsageRevision(revision="fictional-current", rule_version=RULE_VERSION, status="ready"))
    session.add(m.UsageControl(id=1, reporting_enabled=False, comparison_revision="fictional-current"))
    await session.flush()
    candidate = extract("history", raw(), tenant_id="fictional-tenant", account_id="fictional-user")[0]
    candidate.update(revision="fictional-current", record_id=envelope_prompt.id)
    session.add(m.UsageCandidate(**candidate))
    bad = dict(candidate, record_id=envelope_reply.id, kind="response", content_available=False)
    session.add(m.UsageCandidate(**bad))
    fact = reconcile([candidate])
    fact.update(valid=False, reason="conflicting_types")
    session.add(m.UsagePrompt(revision="fictional-current", **fact))
    for envelope in (envelope_prompt, envelope_reply):
        session.add(m.UsageObservation(record_id=envelope.id, observed_at=T))
        session.add(m.UsagePromptSource(revision="fictional-current", identity=candidate["identity"],
                                       record_id=envelope.id, ordinal=0))
    await session.execute(sa.insert(Base.metadata.tables["conversation_credits"]).values(
        conversation_id="fictional-thread", user_id="fictional-user", usage_date=T.date(),
        credits=12.5, unit="Copilot Credits", basis="matched_by_time", session_id="fictional-session",
        sessions=1, fetched_at=T, partial=False, note=CANARY))
    await session.execute(sa.insert(Base.metadata.tables["conversation_costs"]).values(
        conversation_id="fictional-thread", user_id="fictional-user", credits=12.5,
        basis="matched_by_time", period_start=T.date(), period_end=T.date()))
    await session.commit()


async def database_digest(session):
    digest = hashlib.sha256()
    for name in cleanup.TABLES:
        table = Base.metadata.tables.get(name)
        if table is None:
            continue
        rows = (await session.execute(sa.select(table).order_by(*table.primary_key.columns))).mappings().all()
        digest.update(cleanup._json([name, [dict(row) for row in rows]]).encode())
    return digest.hexdigest()


async def apply_cleanup(**kwargs):
    return await cleanup.run_cleanup(SessionLocal, apply=True, confirmation=cleanup.CONFIRMATION,
                                     expected_prompts=1, maintenance_confirmed=True, **kwargs)


async def test_dry_run_writes_nothing_and_returns_counts_not_wording(session):
    await seed_legacy(session)
    before = await database_digest(session)
    result = await cleanup.run_cleanup(SessionLocal)
    assert result["mode"] == "dry_run"
    assert result["counts"]["response_rows"] == 1
    assert result["counts"]["response_envelopes"] == 1
    assert result["counts"]["preserved_prompts"] == 1
    assert CANARY not in json.dumps(result)
    assert await database_digest(session) == before


async def test_apply_removes_all_fixture_copies_and_preserves_prompts_scores_and_cache(session):
    await seed_legacy(session)
    before = await session.get(m.Message, ("fictional-thread", "p1"))
    protected = (before.text, before.created_at, before.ingested_at, before.user_id, before.tenant_id)
    result = await apply_cleanup()
    assert result["preservation_verified"] is True
    assert result["exports_and_backups_cleaned"] is False
    session.expire_all()
    assert await session.get(m.Message, ("fictional-thread", "r1")) is None
    assert await session.get(m.MessageAnalysis, ("fictional-thread", "r1")) is None
    prompt = await session.get(m.Message, ("fictional-thread", "p1"))
    assert (prompt.text, prompt.created_at, prompt.ingested_at, prompt.user_id, prompt.tenant_id) == protected
    analysis = await session.get(m.ConversationAnalysis, "fictional-thread")
    assert (analysis.delegation_score, analysis.framework_version, analysis.input_hash) == (7, 1, "original-hash")
    assert analysis.analysed_at == T.replace(tzinfo=None)
    assert analysis.legacy_basis == "response_visible"
    assert analysis.lever_detail["goal"]["quote"] == "maintenance brief"
    assert "quote" not in analysis.lever_detail["context"]
    assert all(getattr(analysis, key) is None for key in cleanup.LEGACY_TEXT)
    for name in cleanup.TABLES:
        table = Base.metadata.tables.get(name)
        if table is not None:
            rows = (await session.execute(sa.select(table))).mappings().all()
            assert CANARY not in cleanup._json([dict(row) for row in rows]), name
    fact = (await session.scalars(sa.select(m.UsagePrompt))).one()
    assert fact.valid is True and fact.reason is None
    assert await session.scalar(sa.select(sa.func.count()).select_from(m.UsagePromptSource)) == 1


async def test_repeat_apply_changes_nothing(session):
    await seed_legacy(session)
    await apply_cleanup()
    session.expire_all()
    before = await database_digest(session)
    again = await apply_cleanup()
    assert again["counts"] == {"empty_run_findings": 0, "preserved_prompts": 1, "staging_rows": 0}
    assert await database_digest(session) == before


async def test_cleanup_does_not_trigger_paid_rejudgement(session):
    from worker.analysis import run_analysis
    await seed_legacy(session)
    await apply_cleanup()

    class NoProviderCalls:
        def __init__(self):
            self.calls = []

        async def complete_json(self, **kwargs):
            self.calls.append(True)
            raise AssertionError("Cleanup must not cause a provider call")

    provider = NoProviderCalls()
    result = await run_analysis(SessionLocal, provider=provider, model="fictional-model")
    assert provider.calls == []
    assert result["analysed"] == 0
    session.expire_all()
    assert (await session.get(m.ConversationAnalysis, "fictional-thread")).delegation_score == 7


@pytest.mark.parametrize("arguments", [
    {}, {"confirmation": "wrong"}, {"confirmation": cleanup.CONFIRMATION, "expected_prompts": 1},
])
async def test_apply_requires_separate_explicit_guards(session, arguments):
    await seed_legacy(session)
    with pytest.raises(cleanup.CleanupError):
        await cleanup.run_cleanup(SessionLocal, apply=True, **arguments)
    assert await session.get(m.Message, ("fictional-thread", "r1")) is not None


async def test_prompt_count_drift_refuses_before_deletion(session):
    await seed_legacy(session)
    with pytest.raises(cleanup.CleanupError, match="count changed"):
        await cleanup.run_cleanup(SessionLocal, apply=True, confirmation=cleanup.CONFIRMATION,
                                   expected_prompts=2, maintenance_confirmed=True)
    assert await session.get(m.Message, ("fictional-thread", "r1")) is not None


async def test_preservation_failure_rolls_back_every_change(session, monkeypatch):
    await seed_legacy(session)
    before = await database_digest(session)
    calls = []

    async def different_digest(*args):
        calls.append(None)
        return str(len(calls))

    monkeypatch.setattr(cleanup, "_fingerprint", different_digest)
    with pytest.raises(cleanup.CleanupError, match="rolled back"):
        await apply_cleanup()
    assert await database_digest(session) == before


async def test_active_reporting_refuses_cleanup(session):
    await seed_legacy(session)
    await session.execute(sa.update(m.UsageControl).values(reporting_enabled=True))
    await session.commit()
    with pytest.raises(cleanup.CleanupError, match="already be disabled"):
        await apply_cleanup()
    assert await session.get(m.Message, ("fictional-thread", "r1")) is not None


def test_diagnostic_projection_drops_short_text_and_unknown_keys():
    value = {"analysed": 4, "error": CANARY, CANARY: 1, "analysis": {"failed": 1, "first_error": CANARY}}
    assert cleanup.safe_diagnostic(value) == {"analysed": 4, "error": None, "analysis": {"failed": 1, "first_error": None}}


async def test_every_response_envelope_version_is_removed(session):
    await seed_legacy(session)
    session.add(m.UsageSourceRecord(fingerprint="fictional-response-version-two", tenant_id="fictional-tenant",
        source="history", source_id="p1", account_id="fictional-user", observed_at=T,
        payload=raw("aiResponse")))
    await session.commit()
    result = await apply_cleanup()
    assert result["counts"]["response_envelopes"] == 2
    payloads = list((await session.scalars(sa.select(m.UsageSourceRecord.payload))).all())
    assert all(p.get("interactionType") != "aiResponse" for p in payloads)


async def test_unknown_history_envelope_refuses_and_rolls_back(session):
    await seed_legacy(session)
    session.add(m.UsageSourceRecord(fingerprint="fictional-unknown", tenant_id="fictional-tenant",
        source="history", source_id="unknown", account_id="fictional-user", observed_at=T,
        payload={"value": [raw(), raw("aiResponse")]}))
    await session.commit()
    before = await database_digest(session)
    with pytest.raises(cleanup.CleanupError, match="Unknown History"):
        await apply_cleanup()
    assert await database_digest(session) == before


async def test_response_with_nested_prompt_refuses_instead_of_deleting_user_words(session):
    await seed_legacy(session)
    reply = (await session.scalars(sa.select(m.UsageSourceRecord).where(
        m.UsageSourceRecord.fingerprint == "fictional-response"))).one()
    payload = dict(reply.payload)
    payload["nested_prompt"] = raw("userPrompt", "p-nested")
    reply.payload = payload
    await session.commit()
    before = await database_digest(session)
    with pytest.raises(cleanup.CleanupError, match="contains prompt records"):
        await apply_cleanup()
    assert await database_digest(session) == before


async def test_credit_amounts_basis_and_original_timestamp_are_preserved(session):
    await seed_legacy(session)
    table = Base.metadata.tables["conversation_credits"]
    before = dict((await session.execute(sa.select(table))).mappings().one())
    await apply_cleanup()
    after = dict((await session.execute(sa.select(table))).mappings().one())
    assert before.pop("note") == CANARY
    assert after.pop("note") is None
    assert before == after


async def test_running_job_refuses_cleanup(session):
    await seed_legacy(session)
    session.add(m.JobRun(job_name="fictional-active", status="running"))
    await session.commit()
    before = await database_digest(session)
    with pytest.raises(cleanup.CleanupError, match="Active jobs"):
        await apply_cleanup()
    assert await database_digest(session) == before


async def test_sqlite_bootstrap_is_explicitly_incomplete(session):
    await seed_legacy(session)
    result = await apply_cleanup(bootstrap_sqlite=True)
    assert result["complete"] is False
    assert result["migration_then_full_cleanup_required"] is True
    session.expire_all()
    assert await session.get(m.Message, ("fictional-thread", "r1")) is None
    assert await session.scalar(sa.select(sa.func.count()).select_from(m.UsageSourceRecord)) == 3
    await apply_cleanup()
    assert (await cleanup.run_cleanup(SessionLocal))["counts"]["preserved_prompts"] == 1


def test_diagnostic_strings_are_allowed_only_in_their_declared_slots():
    assert cleanup.safe_diagnostic({"error": T.isoformat(), "from": "failed", "status": "RuntimeError"}) == {
        "error": None, "from": None, "status": None}
    assert cleanup.safe_diagnostic({"error": "RuntimeError", "from": T.isoformat(), "status": "failed"}) == {
        "error": "RuntimeError", "from": T.isoformat(), "status": "failed"}


async def test_retained_quote_must_belong_to_the_owner_and_tenant(session):
    await seed_legacy(session)
    other_words = "Fictional separate account request."
    session.add(m.Message(conversation_id="fictional-thread", message_id="p-other", user_id="other-account",
                          tenant_id="other-tenant", kind="prompt", text=other_words,
                          text_length=len(other_words), word_count=4, created_at=T, ingested_at=T))
    analysis = await session.get(m.ConversationAnalysis, "fictional-thread")
    analysis.lever_detail = {"goal": {"quote": "maintenance brief"}, "context": {"quote": other_words}}
    await session.commit()
    await cleanup.run_cleanup(SessionLocal, apply=True, confirmation=cleanup.CONFIRMATION,
                              expected_prompts=2, maintenance_confirmed=True)
    session.expire_all()
    after = await session.get(m.ConversationAnalysis, "fictional-thread")
    assert after.lever_detail["goal"]["quote"] == "maintenance brief"
    assert "quote" not in after.lever_detail["context"]
    assert (await session.get(m.Message, ("fictional-thread", "p-other"))).text == other_words


@pytest.mark.parametrize("basis", ["unknown", "", "Response_Visible"])
async def test_unknown_analysis_provenance_refuses_and_rolls_back(session, basis):
    await seed_legacy(session)
    await session.execute(sa.update(m.ConversationAnalysis).values(legacy_basis=basis))
    await session.commit()
    before = await database_digest(session)
    plan = await cleanup.run_cleanup(SessionLocal)
    assert plan["counts"]["unknown_analysis_provenance"] == 1
    with pytest.raises(cleanup.CleanupError, match="Unknown analysis provenance"):
        await apply_cleanup()
    assert await database_digest(session) == before


async def test_explicit_null_is_the_new_prompt_only_provenance_contract(session):
    await seed_legacy(session)
    row = await session.get(m.ConversationAnalysis, "fictional-thread")
    row.legacy_basis = None
    row.summary = "A fictional prompt-only summary."
    row.insight = row.coaching_tip = row.better_prompt = None
    row.outcome = row.outcome_reason = None
    row.lever_detail = {"goal": {"quote": "maintenance brief", "reason": "The prompt names a deliverable."}}
    await session.commit()
    await apply_cleanup()
    session.expire_all()
    row = await session.get(m.ConversationAnalysis, "fictional-thread")
    assert row.summary == "A fictional prompt-only summary."
    assert row.lever_detail["goal"]["reason"] == "The prompt names a deliverable."


@pytest.mark.parametrize("side", [{"response_text": CANARY}, {"reply": CANARY},
                                  {"related": {"reply_text": CANARY}}, {"replyBody": CANARY},
                                  {"related": {"role": "assistant", "content": CANARY}},
                                  {"related": {"kind": "response", "text": CANARY}}])
@pytest.mark.parametrize("location", ["message", "source"])
async def test_unmarked_response_copy_refuses_without_erasing_prompt(session, side, location):
    await seed_legacy(session)
    if location == "message":
        row = await session.get(m.Message, ("fictional-thread", "p1"))
        row.raw_json = {**raw(), **deepcopy(side)}
    else:
        row = (await session.scalars(sa.select(m.UsageSourceRecord).where(
            m.UsageSourceRecord.fingerprint == "fictional-prompt"))).one()
        row.payload = {**raw(), **deepcopy(side)}
    await session.commit()
    before = await database_digest(session)
    with pytest.raises(cleanup.CleanupError, match="Ambiguous response-like"):
        await apply_cleanup()
    assert await database_digest(session) == before


async def test_sqlite_bootstrap_then_migration_then_full_cleanup(tmp_path):
    from alembic import command
    from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
    from tests.test_migration_0033 import _config, _message

    path = tmp_path / "fictional-legacy.db"
    sync_engine = sa.create_engine(f"sqlite:///{path}")
    async_engine = create_async_engine(f"sqlite+aiosqlite:///{path}")
    factory = async_sessionmaker(async_engine, expire_on_commit=False)
    try:
        with sync_engine.begin() as connection:
            command.upgrade(_config(connection), "0032")
            connection.execute(_message("fictional-thread", "p1", "prompt", PROMPT))
            connection.execute(_message("fictional-thread", "r1", "response", CANARY))
        plan = await cleanup.run_cleanup(factory)
        assert plan["migration_required"] is True
        with pytest.raises(cleanup.CleanupError, match="Migration 0033"):
            await cleanup.run_cleanup(factory, apply=True, confirmation=cleanup.CONFIRMATION,
                                      expected_prompts=1, maintenance_confirmed=True)
        boot = await cleanup.run_cleanup(factory, apply=True, confirmation=cleanup.CONFIRMATION,
                                         expected_prompts=1, maintenance_confirmed=True, bootstrap_sqlite=True)
        assert boot["complete"] is False and boot["counts"]["response_rows"] == 1
        with sync_engine.begin() as connection:
            command.upgrade(_config(connection), "0033")
        result = await cleanup.run_cleanup(factory, apply=True, confirmation=cleanup.CONFIRMATION,
                                           expected_prompts=1, maintenance_confirmed=True)
        assert result["complete"] is True
        async with factory() as session:
            row = (await session.execute(sa.text("SELECT kind,text FROM messages"))).one()
            assert tuple(row) == ("prompt", PROMPT)
    finally:
        await async_engine.dispose()
        sync_engine.dispose()


def test_cli_refuses_bad_database_settings_without_echoing_them():
    import os
    from pathlib import Path
    import subprocess
    import sys

    env = dict(os.environ, DATABASE_URL=CANARY)
    result = subprocess.run([sys.executable, "-m", "scripts.cleanup_responses"],
                            cwd=Path(__file__).resolve().parents[1], env=env,
                            capture_output=True, text=True, timeout=15)
    assert result.returncode == 1
    assert CANARY not in result.stdout + result.stderr
    payload = json.loads(result.stdout)
    assert payload["status"] == "refused" and payload["error_code"] == "runtime_failure"
