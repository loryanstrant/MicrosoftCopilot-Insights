"""Migration 0029's covering index, driven against a real database.

0029 is one raw ``CREATE INDEX``, so the thing worth checking is not that the
statement parses — it is that the index the planner needs actually arrives, on
the columns and with the predicate the *Where it's used* language query was
measured against, and that it goes away again on a downgrade. A partial index
whose predicate drifted from the query's condition is not used by the planner
and does not fail either: the page quietly slows back down.

Its own engine rather than the suite's: conftest creates the schema from
``Base.metadata``, which does not carry migration-only indexes, and this needs
the migrations themselves to have run.
"""
from __future__ import annotations

import importlib.util
import inspect as _inspect
from pathlib import Path

import sqlalchemy as sa
from alembic import command
from alembic.config import Config

_ROOT = Path(__file__).resolve().parents[1]
INDEX = "ix_messages_locale_cover"


def _config(connection) -> Config:
    config = Config()
    config.set_main_option("script_location", str(_ROOT / "alembic"))
    config.attributes["connection"] = connection
    return config


def _message_indexes(connection) -> dict[str, dict]:
    return {row["name"]: row for row in sa.inspect(connection).get_indexes("messages")}


def test_the_index_arrives_on_upgrade_and_leaves_on_downgrade():
    engine = sa.create_engine("sqlite://")
    try:
        with engine.begin() as connection:
            command.upgrade(_config(connection), "0029")
            rows = _message_indexes(connection)
            assert INDEX in rows, f"0029 did not create {INDEX}"
            # The join key first, the grouped column beside it: this is what
            # makes the messages side of the language query index-only.
            assert rows[INDEX]["column_names"] == ["conversation_id", "locale"]

            # Partial, and on the condition the query actually applies. Matched
            # on the reflected predicate rather than on the migration's own
            # constant, so the assertion describes the database.
            predicate = str(
                rows[INDEX].get("dialect_options", {}).get("sqlite_where", "")
            )
            assert predicate, "reflection omitted the partial predicate"
            assert "kind" in predicate and "'prompt'" in predicate

            command.downgrade(_config(connection), "0028")
            assert INDEX not in _message_indexes(connection)
    finally:
        engine.dispose()


def test_the_predicate_matches_the_condition_the_language_query_applies():
    """The index is only reachable while the query still filters on this. The
    two are not shared constants, so nothing but this notices them diverging."""
    path = _ROOT / "alembic" / "versions" / "0029_prompt_locale_index.py"
    spec = importlib.util.spec_from_file_location("migration_0029", path)
    assert spec and spec.loader
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)

    from api import surfaces

    assert migration.PREDICATE == "kind = 'prompt'"
    source = _inspect.getsource(surfaces._languages)
    assert 'Message.kind == "prompt"' in source
    # And it is still ``locale`` that the rows are grouped by.
    assert "Message.locale" in _inspect.getsource(surfaces)
