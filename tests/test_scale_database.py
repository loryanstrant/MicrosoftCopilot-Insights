"""Scale CLI setup must include migration-only indexes, not just model tables."""
from __future__ import annotations

import argparse
import pytest
from sqlalchemy import inspect, text
from sqlalchemy.ext.asyncio import create_async_engine

# run imports its siblings through the same path used by the CLI.
from tests.scale import run

EXPECTED = {"ix_messages_typed_prompt", "ix_messages_prompt_origin_cover"}


async def indexes(engine):
    async with engine.connect() as conn:
        return await conn.run_sync(lambda c: {
            row["name"]: row for row in inspect(c).get_indexes("messages")
        })


async def assert_setup(engine):
    """Shared SQLite/PostgreSQL gate: names and columns from the real database."""
    await run.setup_database(engine, fresh=True)
    rows = await indexes(engine)
    assert EXPECTED <= rows.keys(), f"Scale setup omitted {EXPECTED - rows.keys()}"
    assert rows["ix_messages_typed_prompt"]["column_names"] == ["conversation_id"]
    assert rows["ix_messages_prompt_origin_cover"]["column_names"] == ["conversation_id", "prompt_origin"]
    predicates = {
        name: str(rows[name].get("dialect_options", {}).get(f"{engine.dialect.name}_where", ""))
        for name in EXPECTED
    }
    for name, predicate in predicates.items():
        assert predicate, f"{engine.dialect.name} reflection omitted the partial predicate for {name}"
    assert "kind" in predicates["ix_messages_prompt_origin_cover"] and "'prompt'" in predicates["ix_messages_prompt_origin_cover"]
    typed = predicates["ix_messages_typed_prompt"]
    assert all(part in typed.lower() for part in ("kind", "'prompt'", "text", "is not null", "''", "prompt_origin", "coalesce", "'typed'", "'system'"))
    async with engine.begin() as conn:
        await conn.execute(text("INSERT INTO ingest_state (key) VALUES ('demo-setup-marker')"))
        # Presence-only checks missed SQLite's historical now() defaults.
        await conn.execute(text("INSERT INTO app_users (username,password_hash,role) "
                                "VALUES ('demo-clock','unused-test-hash','viewer')"))
        assert await conn.scalar(text("SELECT created_at FROM app_users WHERE username='demo-clock'")) is not None
    # A versioned older scratch schema upgrades rather than being stamped.
    from alembic import command
    from alembic.config import Config
    from alembic.script import ScriptDirectory
    def downgrade(connection):
        config = Config()
        config.set_main_option("script_location", str(run._ROOT / "alembic"))
        config.attributes["connection"] = connection
        command.downgrade(config, "0025")
    async with engine.begin() as conn:
        await conn.run_sync(downgrade)
    assert not EXPECTED & (await indexes(engine)).keys()
    await run.setup_database(engine, fresh=False)
    assert EXPECTED <= (await indexes(engine)).keys()
    async with engine.connect() as conn:
        config = Config()
        config.set_main_option("script_location", str(run._ROOT / "alembic"))
        assert await conn.scalar(text("SELECT version_num FROM alembic_version")) == ScriptDirectory.from_config(config).get_current_head()
    async with engine.connect() as conn:
        assert await conn.scalar(text("SELECT count(*) FROM ingest_state WHERE key='demo-setup-marker'")) == 1
    await run.setup_database(engine, fresh=True)
    assert EXPECTED <= (await indexes(engine)).keys()
    async with engine.connect() as conn:
        assert await conn.scalar(text("SELECT count(*) FROM ingest_state")) == 0


async def test_scale_setup_creates_real_indexes_and_repeats_safely():
    engine = create_async_engine("sqlite+aiosqlite://")
    try:
        await assert_setup(engine)
    finally:
        await engine.dispose()


async def test_unversioned_harness_tables_are_refused_without_guessing():
    from shared.db import Base
    engine = create_async_engine("sqlite+aiosqlite://")
    try:
        async with engine.begin() as conn:
            await conn.run_sync(Base.metadata.create_all)
            await conn.execute(text("INSERT INTO ingest_state (key) VALUES ('demo-old-marker')"))
        with pytest.raises(RuntimeError) as refused:
            await run.setup_database(engine, fresh=False)
        message = str(refused.value)
        assert "made before the index checks existed" in message
        assert "DATABASE_URL" in message and "new empty scratch database" in message
        assert "--fresh" in message and "discard every table" in message
        async with engine.connect() as conn:
            assert await conn.scalar(text("SELECT count(*) FROM ingest_state")) == 1
            assert "alembic_version" not in await conn.run_sync(lambda c: inspect(c).get_table_names())
        await run.setup_database(engine, fresh=True)
        assert EXPECTED <= (await indexes(engine)).keys()
    finally:
        await engine.dispose()


async def test_stale_head_marker_cannot_hide_missing_indexes():
    engine = create_async_engine("sqlite+aiosqlite://")
    try:
        await run.setup_database(engine, fresh=True)
        async with engine.begin() as conn:
            await conn.execute(text("DROP INDEX ix_messages_prompt_origin_cover"))
        with pytest.raises(RuntimeError, match="indexes.*--fresh"):
            await run.setup_database(engine, fresh=False)
    finally:
        await engine.dispose()


async def test_cli_runs_setup_before_any_collection(monkeypatch):
    calls = []
    class StopAfterSetup(Exception):
        pass
    async def setup(engine, *, fresh=False):
        calls.append(fresh)
        raise StopAfterSetup
    monkeypatch.setattr(run, "setup_database", setup)
    with pytest.raises(StopAfterSetup):
        await run._main(argparse.Namespace(fresh=True))
    assert calls == [True]
