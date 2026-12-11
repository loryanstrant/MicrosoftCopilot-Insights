"""Migration 0033, driven against a real database.

Three things arrive together and each one is load-bearing, so each is checked
against the database rather than against the migration's source: the legacy
marker on every judgement already stored, the loosened NOT NULL constraints, and
the prompt-only CHECK.

The marker is the one with money behind it. Between this deploy and an approved
cleanup — which may be days — the bumped Brief prompt versions mean every stored
judgement's ``input_hash`` is stale, and an ordinary analysis run would re-judge
and re-bill the whole tenant. The only thing standing in the way is that this
migration marked those rows, so a test that the marker lands on rows written
*before* the upgrade is a test about a bill somebody would otherwise pay.

Its own engine rather than the suite's: conftest creates the schema from
``Base.metadata``, which already carries all three changes, so nothing there
exercises the upgrade path.
"""
from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest
import sqlalchemy as sa
from alembic import command
from alembic.config import Config

_ROOT = Path(__file__).resolve().parents[1]

#: These inserts are raw SQL against a bare SQLite file, so every NOT NULL
#: column has to be named — including the two whose server default is
#: PostgreSQL's ``now()``, which SQLite has no function for.
#:
#: Every value also has to be of the column's declared type, even though SQLite
#: would accept anything: these same inserts are run against PostgreSQL in the
#: release gate, which rejects them. ``framework_version`` is an INTEGER, not
#: the "bq-N" string its name suggests.
_STAMP = "2026-12-04 06:00:00+00:00"

_MESSAGE_COLUMNS = (
    "conversation_id, message_id, user_id, kind, text, "
    "text_length, attachment_count, word_count, ingested_at"
)


def _message(conversation: str, message: str, kind: str, text: str) -> sa.TextClause:
    return sa.text(
        f"INSERT INTO messages ({_MESSAGE_COLUMNS}) VALUES "
        f"(:c, :m, 'u1', :kind, :text, :length, 0, 0, :stamp)"
    ).bindparams(
        c=conversation, m=message, kind=kind, text=text, length=len(text), stamp=_STAMP
    )


def _config(connection) -> Config:
    config = Config()
    config.set_main_option("script_location", str(_ROOT / "alembic"))
    config.attributes["connection"] = connection
    return config


def _migration():
    path = _ROOT / "alembic" / "versions" / "0033_prompts_only_retention.py"
    spec = importlib.util.spec_from_file_location("migration_0033", path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _nullable(connection, table: str) -> dict[str, bool]:
    return {c["name"]: c["nullable"] for c in sa.inspect(connection).get_columns(table)}


def _engine():
    return sa.create_engine("sqlite://")


def test_every_judgement_already_stored_is_marked_as_made_the_old_way():
    """A row written at 0032 comes out of 0033 marked ``response_visible``.

    Not a subset and not the ones that look legacy: every row in the table
    predates prompts-only by construction, because the column did not exist
    until this upgrade added it.
    """
    engine = _engine()
    try:
        with engine.begin() as connection:
            command.upgrade(_config(connection), "0032")
            assert "legacy_basis" not in _nullable(connection, "conversation_analysis")

            # Two judgements stored under the old rule: one good, one failed.
            connection.execute(
                sa.text(
                    "INSERT INTO conversation_analysis "
                    "(conversation_id, status, input_hash, delegation_score, "
                    " framework_version, summary, scored, sensitive_info, analysed_at) "
                    "VALUES ('c-ok', 'ok', 'hash-old', 7, 1, 'It went well.', "
                    "        1, 0, :stamp), "
                    "       ('c-bad', 'failed', NULL, NULL, NULL, NULL, 0, 0, :stamp)"
                ).bindparams(stamp=_STAMP)
            )

            command.upgrade(_config(connection), "0033")

            rows = dict(
                connection.execute(
                    sa.text("SELECT conversation_id, legacy_basis FROM conversation_analysis")
                ).all()
            )
            assert rows == {"c-ok": "response_visible", "c-bad": "response_visible"}
            # And nothing else about them moved: the marker records what the
            # judge saw, it does not re-score or clear anything. Clearing the
            # narrative is the cleanup's job and needs its own approval.
            kept = connection.execute(
                sa.text(
                    "SELECT delegation_score, framework_version, summary, input_hash "
                    "FROM conversation_analysis WHERE conversation_id = 'c-ok'"
                )
            ).one()
            assert tuple(kept) == (7, 1, "It went well.", "hash-old")
    finally:
        engine.dispose()


def test_a_judgement_written_after_the_upgrade_is_not_marked():
    """The marker means "this one saw a reply", so it has to stay empty."""
    engine = _engine()
    try:
        with engine.begin() as connection:
            command.upgrade(_config(connection), "0033")
            connection.execute(
                sa.text(
                    "INSERT INTO conversation_analysis (conversation_id, status, scored, "
                    "sensitive_info, analysed_at) VALUES ('c-new', 'ok', 1, 0, :stamp)"
                ).bindparams(stamp=_STAMP)
            )
            assert connection.execute(
                sa.text("SELECT legacy_basis FROM conversation_analysis")
            ).scalar_one() is None
    finally:
        engine.dispose()


def test_the_marker_is_indexed_because_the_judge_filters_on_it():
    engine = _engine()
    try:
        with engine.begin() as connection:
            command.upgrade(_config(connection), "0033")
            names = {
                row["name"]
                for row in sa.inspect(connection).get_indexes("conversation_analysis")
            }
            assert "ix_conversation_analysis_legacy_basis" in names
    finally:
        engine.dispose()


def test_the_columns_that_held_a_reply_derived_figure_accept_null():
    """Without this the first write after the deploy fails.

    The code writes NULL into every one of these, because *unavailable* is what
    is true. They were ``NOT NULL`` with a zero in them, which is the claim the
    whole change exists to stop making.
    """
    engine = _engine()
    try:
        with engine.begin() as connection:
            command.upgrade(_config(connection), "0032")
            before = {
                (t, c): _nullable(connection, t)[c]
                for t, c, _ in _migration().NULLABLE
            }
            assert not any(before.values()), f"expected NOT NULL at 0032, got {before}"

            command.upgrade(_config(connection), "0033")
            after = {
                (t, c): _nullable(connection, t)[c]
                for t, c, _ in _migration().NULLABLE
            }
            assert all(after.values()), f"0033 left a NOT NULL behind: {after}"
    finally:
        engine.dispose()


def test_the_database_itself_refuses_a_row_that_is_not_a_prompt():
    """The fourth enforcement point, under the transform and the write guard.

    Raw SQL and the demo seeder write ``Message`` rows without going through
    ``store_messages``, so this is the only thing covering them.
    """
    engine = _engine()
    try:
        with engine.begin() as connection:
            command.upgrade(_config(connection), "0033")
            connection.execute(_message("c1", "m1", "prompt", "Summarise my inbox."))
            with pytest.raises(sa.exc.IntegrityError):
                connection.execute(_message("c1", "m2", "response", "Here are 4 emails."))
    finally:
        engine.dispose()


def test_on_sqlite_a_stored_reply_stops_the_upgrade_with_a_count():
    """It cannot copy the row through the new CHECK, so it refuses to try.

    SQLite has no ``NOT VALID``, so adding the constraint rebuilds the table and
    copies every row through it — and a half-copied ``messages`` table is a far
    worse outcome than a failed upgrade. The error carries a count and the next
    step, and no wording from any row.
    """
    engine = _engine()
    try:
        with engine.begin() as connection:
            command.upgrade(_config(connection), "0032")
            connection.execute(_message("c1", "m1", "response", "FICTIONAL_REPLY_CANARY"))
            with pytest.raises(RuntimeError) as raised:
                command.upgrade(_config(connection), "0033")
            message = str(raised.value)
            assert "1 rows in messages are not prompts" in message
            assert "cleanup" in message
            assert "FICTIONAL_REPLY_CANARY" not in message
    finally:
        engine.dispose()


def test_a_refused_upgrade_leaves_nothing_of_itself_behind():
    """It refuses before its first schema change, not after two of them.

    The count that refuses used to sit with the constraint, at the end — by
    which point the marker column and its index had already been created, so a
    refused upgrade left half of itself in place on the connection that ran it.
    Half-applied is the worst outcome available to a migration: the next
    attempt fails on "column already exists" rather than on the reply rows,
    which points whoever is reading the error at the wrong problem entirely.
    """
    engine = _engine()
    try:
        with engine.begin() as connection:
            command.upgrade(_config(connection), "0032")
            connection.execute(_message("c1", "m1", "response", "FICTIONAL_REPLY_CANARY"))

            with pytest.raises(RuntimeError):
                command.upgrade(_config(connection), "0033")

            # The marker column, its index, and the loosened NOT NULLs: none of
            # the three happened, so the database is exactly at 0032.
            inspector = sa.inspect(connection)
            assert "legacy_basis" not in _nullable(connection, "conversation_analysis")
            names = {row["name"] for row in inspector.get_indexes("conversation_analysis")}
            assert "ix_conversation_analysis_legacy_basis" not in names
            still_strict = {
                (t, c): _nullable(connection, t)[c] for t, c, _ in _migration().NULLABLE
            }
            assert not any(still_strict.values()), f"a NOT NULL was loosened: {still_strict}"
            # And the row it refused over is untouched — it refuses, it never
            # deletes. Deleting is the cleanup's job and needs its own approval.
            assert connection.execute(
                sa.text("SELECT count(*) FROM messages WHERE kind <> 'prompt'")
            ).scalar_one() == 1
    finally:
        engine.dispose()


def test_the_round_trip_puts_everything_back():
    """upgrade → downgrade → upgrade, which is what the release runs.

    The downgrade refills the loosened columns with zeros — fabricated figures,
    and the spec says so under *Rolling back*. What is checked here is that it
    completes and that re-upgrading restores all three changes.
    """
    engine = _engine()
    try:
        with engine.begin() as connection:
            command.upgrade(_config(connection), "0033")
            command.downgrade(_config(connection), "0032")
            assert "legacy_basis" not in _nullable(connection, "conversation_analysis")
            assert not _nullable(connection, "conversations")["response_count"]

            command.upgrade(_config(connection), "0033")
            assert "legacy_basis" in _nullable(connection, "conversation_analysis")
            assert _nullable(connection, "conversations")["response_count"]
            with pytest.raises(sa.exc.IntegrityError):
                connection.execute(_message("c1", "m1", "response", "Here are 4 emails."))
    finally:
        engine.dispose()


def test_the_constraint_name_is_the_one_the_model_and_the_cleanup_use():
    """Three places name it and none of them share a constant.

    The ORM declares it, this migration creates it, and the cleanup's last step
    runs ``VALIDATE CONSTRAINT`` on it by name. A rename in one of the three is
    silent: PostgreSQL would report "constraint does not exist" on a run nobody
    is watching, at the end of the only step that deletes anything.
    """
    from shared.models import Message

    names = {c.name for c in Message.__table__.constraints}
    assert _migration().CHECK_NAME in names
    assert _migration().CHECK_SQL == "kind = 'prompt'"
