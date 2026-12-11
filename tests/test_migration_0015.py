"""Migration 0015's rename lists, checked against the models.

0015 is pure DDL, so the CI round-trip job proves it runs and PostgreSQL proves
each statement is legal. Neither can say the names it renames things TO are the
names the application now uses — a typo in a new name gives a database that runs
fine and quietly disagrees with the models, which is exactly what this migration
exists to prevent. The migration's own guard only catches the other half: an old
name that was not found.

So the three lists are compared with ``Base.metadata`` here. No database: the
question is whether two pieces of this repository agree with each other.

The old names are not checked here, because they cannot be — they describe a
schema this repository no longer declares anywhere. The migration checks those
against the live catalogue when it runs.
"""
from __future__ import annotations

import importlib.util
from pathlib import Path

from shared.models import Base

_PATH = (
    Path(__file__).resolve().parents[1]
    / "alembic" / "versions" / "0015_task_is_a_conversation.py"
)
_spec = importlib.util.spec_from_file_location("migration_0015", _PATH)
assert _spec and _spec.loader
m = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(m)

# The word stays in these, and each has its reason recorded in the migration and
# in DECISIONS.md: a kind of work, and Microsoft's own export column names.
#: Indexes created on one of these tables AFTER 0015 ran. They were never
#: called anything else, so 0015 has nothing to rename and must not list them.
#: Anything added here needs a migration of its own that creates it — which is
#: the point of keeping the list explicit rather than widening the assertion.
_ADDED_AFTER_0015 = {
    'ix_conversation_analysis_sentiment',  # 0018
    'ix_conversation_analysis_language',  # 0021
    'ix_conversation_analysis_legacy_basis',  # 0033
}

_KEEPS_THE_WORD = {
    ("conversation_analysis", "task_type"),
    ("use_cases", "task_type"),
    ("cowork_usage_reports", "total_tasks"),
    ("cowork_usage_reports", "scheduled_tasks"),
    ("cowork_usage_reports", "user_initiated_tasks"),
}


def test_every_renamed_table_is_a_table_the_models_declare():
    for _, new in m._TABLES:
        assert new in Base.metadata.tables, new


def test_no_table_is_still_named_after_a_task():
    """If one were, the rename list is short and the database keeps a name the
    models no longer use."""
    assert [t for t in Base.metadata.tables if t.startswith("task")] == []


def test_every_renamed_column_is_a_column_the_models_declare():
    for table, _, new in m._COLUMNS:
        assert table in Base.metadata.tables, table
        assert new in Base.metadata.tables[table].columns, f"{table}.{new}"


def test_no_column_is_still_named_after_a_task_except_the_ones_that_mean_work():
    left = {
        (name, column.name)
        for name, table in Base.metadata.tables.items()
        for column in table.columns
        if "task" in column.name
    }
    assert left == _KEEPS_THE_WORD


def test_every_renamed_index_is_an_index_the_models_declare():
    declared = {
        index.name
        for table in Base.metadata.tables.values()
        for index in table.indexes
    }
    for _, new in m._INDEXES:
        assert new in declared, new


def test_the_index_list_covers_every_index_on_a_renamed_table():
    """An index on a renamed table is an index whose generated name changed, so
    every one of them has to be in the list. Miss one and the next
    ``alembic revision --autogenerate`` proposes dropping and rebuilding it."""
    renamed_tables = {new for _, new in m._TABLES}
    affected = {
        index.name
        for name, table in Base.metadata.tables.items()
        if name in renamed_tables
        for index in table.indexes
    }
    # Plus the indexes on tables that kept their name but lost a column name.
    renamed_columns = {(t, new) for t, _, new in m._COLUMNS}
    affected |= {
        index.name
        for name, table in Base.metadata.tables.items()
        if name not in renamed_tables
        for index in table.indexes
        if any((name, column.name) in renamed_columns for column in index.columns)
    }
    assert affected - _ADDED_AFTER_0015 == {new for _, new in m._INDEXES}
    # And nothing in the exemption list has quietly stopped existing.
    assert _ADDED_AFTER_0015 <= affected


def test_nothing_is_renamed_twice():
    assert len({new for _, new in m._TABLES}) == len(m._TABLES)
    assert len({(t, new) for t, _, new in m._COLUMNS}) == len(m._COLUMNS)
    assert len({new for _, new in m._INDEXES}) == len(m._INDEXES)
    assert len({old for old, _ in m._INDEXES}) == len(m._INDEXES)
