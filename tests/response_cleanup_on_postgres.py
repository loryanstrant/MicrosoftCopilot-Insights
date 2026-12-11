"""Destructive fictional cleanup gate: disposable PostgreSQL databases only."""
from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path
import sys

import sqlalchemy as sa
from sqlalchemy.exc import DBAPIError, IntegrityError

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


def require_scratch_database():
    url = os.environ.get("DATABASE_URL", "")
    if os.environ.get("COPILOT_CLEANUP_TEST_DATABASE") != "yes":
        raise SystemExit("An explicitly disposable cleanup test database is required")
    try:
        parsed = sa.make_url(url)
    except Exception:
        raise SystemExit("A valid test database URL is required") from None
    if parsed.get_backend_name() != "postgresql" or parsed.database not in {"ci", "prompts_only_scratch"}:
        raise SystemExit("Refusing a database outside the disposable test-name allowlist")


async def run():
    require_scratch_database()
    from scripts import cleanup_responses as cleanup_module
    from scripts.cleanup_responses import CONFIRMATION, CleanupError, run_cleanup
    from shared.db import Base, SessionLocal, engine
    from shared import models as m
    from tests.test_response_cleanup import CANARY, database_digest, seed_legacy

    checks = {}
    try:
        async with engine.begin() as c:
            await c.run_sync(Base.metadata.drop_all)
            await c.run_sync(Base.metadata.create_all)
            await c.execute(sa.text("DROP TABLE IF EXISTS alembic_version"))
            await c.execute(sa.text("CREATE TABLE alembic_version (version_num varchar(32) PRIMARY KEY)"))
            await c.execute(sa.text("INSERT INTO alembic_version VALUES ('0033')"))
            # Seed the state before migration 0033's NOT VALID constraint.
            await c.execute(sa.text("ALTER TABLE messages DROP CONSTRAINT ck_messages_prompt_only"))
        async with SessionLocal() as s:
            await seed_legacy(s, allow_postgres_legacy=True)
        async with engine.begin() as c:
            await c.execute(sa.text("ALTER TABLE messages ADD CONSTRAINT ck_messages_prompt_only CHECK (kind='prompt') NOT VALID"))
        async with SessionLocal() as s:
            before = await database_digest(s)
        plan = await run_cleanup(SessionLocal)
        async with SessionLocal() as s:
            assert await database_digest(s) == before
        assert plan["mode"] == "dry_run" and plan["counts"]["response_rows"] == 1
        checks["dry_run_writes_nothing"] = True

        try:
            await run_cleanup(SessionLocal, apply=True, confirmation=CONFIRMATION,
                              expected_prompts=2, maintenance_confirmed=True)
        except CleanupError:
            pass
        else:
            raise AssertionError("Prompt-count drift was not refused")
        async with SessionLocal() as s:
            assert await database_digest(s) == before
        checks["refused_apply_preserves_database"] = True

        from worker.usage_reconcile import lock_usage
        async with SessionLocal() as blocker:
            await lock_usage(blocker)
            try:
                await run_cleanup(SessionLocal, apply=True, confirmation=CONFIRMATION,
                                  expected_prompts=1, maintenance_confirmed=True, lock_timeout_ms=100)
            except DBAPIError as exc:
                assert getattr(exc.orig, "sqlstate", None) == "55P03"
            else:
                raise AssertionError("Publication lock contention did not time out")
            await blocker.rollback()
        async with SessionLocal() as s:
            assert await database_digest(s) == before
        checks["publication_lock_contention_is_bounded_and_unchanged"] = True

        async with SessionLocal() as s:
            s.add(m.JobRun(job_name="fictional-active-job", status="running"))
            await s.commit()
        try:
            await run_cleanup(SessionLocal, apply=True, confirmation=CONFIRMATION,
                              expected_prompts=1, maintenance_confirmed=True)
        except CleanupError:
            pass
        else:
            raise AssertionError("An active job did not refuse cleanup")
        async with SessionLocal() as s:
            await s.execute(sa.delete(m.JobRun).where(m.JobRun.job_name == "fictional-active-job"))
            await s.commit()
            assert await database_digest(s) == before
        checks["running_job_refuses_cleanup"] = True

        original_digest = cleanup_module._fingerprint
        digest_calls = []

        async def force_preservation_failure(session, tables):
            digest_calls.append(True)
            if len(digest_calls) == 2:
                remaining = await session.scalar(sa.select(sa.func.count()).select_from(m.Message).where(m.Message.kind == "response"))
                assert remaining == 0, "Failure injection must happen after real deletion"
                return "deliberately-different-fingerprint"
            return await original_digest(session, tables)

        cleanup_module._fingerprint = force_preservation_failure
        try:
            try:
                await run_cleanup(SessionLocal, apply=True, confirmation=CONFIRMATION,
                                  expected_prompts=1, maintenance_confirmed=True)
            except CleanupError:
                pass
            else:
                raise AssertionError("A preservation failure was accepted")
        finally:
            cleanup_module._fingerprint = original_digest
        async with SessionLocal() as s:
            assert await database_digest(s) == before
        checks["postgresql_mid_cleanup_mutations_roll_back"] = True

        locked = asyncio.Event()
        release = asyncio.Event()
        paused_once = []

        async def pause_after_locks(session, tables):
            if not paused_once:
                paused_once.append(True)
                locked.set()
                await release.wait()
            return await original_digest(session, tables)

        async def expect_writer_blocked(row):
            try:
                async with SessionLocal() as writer:
                    async with writer.begin():
                        await writer.execute(sa.text("SET LOCAL lock_timeout = '100ms'"))
                        writer.add(row)
                        await writer.flush()
            except DBAPIError as exc:
                assert getattr(exc.orig, "sqlstate", None) == "55P03"
                return
            raise AssertionError("A concurrent writer was not blocked")

        cleanup_module._fingerprint = pause_after_locks
        task = asyncio.create_task(run_cleanup(SessionLocal, apply=True, confirmation=CONFIRMATION,
                                               expected_prompts=1, maintenance_confirmed=True))
        try:
            await asyncio.wait_for(locked.wait(), timeout=10)
            await asyncio.gather(
                expect_writer_blocked(m.Message(conversation_id="blocked", message_id="p-new", user_id="fictional-user",
                                                kind="prompt", text="A fictional new request.", text_length=24, word_count=4)),
                expect_writer_blocked(m.UsageReadStaging(read_id="blocked", ordinal=0, payload={"interactionType": "userPrompt"})),
                expect_writer_blocked(m.JobRun(job_name="blocked-job", status="running")),
            )
            checks["concurrent_message_staging_and_job_writers_are_blocked"] = True
        finally:
            release.set()
            try:
                result = await asyncio.wait_for(task, timeout=30)
            finally:
                cleanup_module._fingerprint = original_digest
        assert result["preservation_verified"] and result["constraint_validated"]
        checks["prompt_score_credit_and_config_preservation"] = True
        async with SessionLocal() as s:
            for name in ("messages", "conversation_analysis", "prompt_frustration", "audit_records",
                         "usage_source_records", "usage_read_staging", "job_runs", "ingest_state", "conversation_credits"):
                table = Base.metadata.tables[name]
                rows = (await s.execute(sa.select(table))).mappings().all()
                assert CANARY not in json.dumps([dict(r) for r in rows], default=str), name
            assert await s.get(m.Message, ("fictional-thread", "r1")) is None
            assert await s.scalar(sa.select(sa.func.count()).select_from(m.Message)) == 1
            validated = await s.scalar(sa.text("SELECT convalidated FROM pg_constraint WHERE conname='ck_messages_prompt_only'"))
            assert validated is True
            final = await database_digest(s)
        checks["response_copies_removed_and_constraint_validated"] = True
        await run_cleanup(SessionLocal, apply=True, confirmation=CONFIRMATION,
                          expected_prompts=1, maintenance_confirmed=True)
        async with SessionLocal() as s:
            assert await database_digest(s) == final
        checks["second_apply_is_idempotent"] = True
        try:
            async with SessionLocal() as s:
                s.add(m.Message(conversation_id="fictional-thread", message_id="r-new", user_id="fictional-user",
                                kind="response", text=CANARY, text_length=len(CANARY), word_count=1))
                await s.commit()
        except IntegrityError:
            pass
        else:
            raise AssertionError("New response insertion was accepted")
        checks["new_response_writes_refused"] = True
        async with engine.begin() as c:
            await c.execute(sa.text("UPDATE alembic_version SET version_num='9999'"))
        try:
            await run_cleanup(SessionLocal, apply=True, confirmation=CONFIRMATION,
                              expected_prompts=1, maintenance_confirmed=True)
        except CleanupError:
            pass
        else:
            raise AssertionError("An unsupported schema was accepted")
        async with SessionLocal() as s:
            assert await database_digest(s) == final
            assert await s.scalar(sa.text("SELECT version_num FROM alembic_version")) == "9999"
        async with engine.begin() as c:
            await c.execute(sa.text("UPDATE alembic_version SET version_num='0033'"))
        checks["unsupported_schema_refuses_without_data_changes"] = True
        print(json.dumps({"all_checks_passed": all(checks.values()), "checks": checks}, sort_keys=True))
    finally:
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(run())
