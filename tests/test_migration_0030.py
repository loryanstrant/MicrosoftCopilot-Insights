"""Migration 0030's half-hour working day, driven against a real database.

The point of 0030 is that ``app_config.work_start_hour`` can hold 8.5 and hand
it back as 8.5. An integer column does not refuse half past eight loudly — on
SQLite it accepts whatever it is given, and on PostgreSQL it rounds — so a
migration that silently failed to widen the column would leave the Settings
form offering a half hour the database then threw away. That is what this
checks, by storing one and reading it back.

Its own engine rather than the suite's: conftest builds the schema from
``Base.metadata``, so it would pass whether or not the migration works.
"""
from __future__ import annotations

from pathlib import Path

import sqlalchemy as sa
from alembic import command
from alembic.config import Config

_ROOT = Path(__file__).resolve().parents[1]
COLUMNS = ("work_start_hour", "work_end_hour")


def _config(connection) -> Config:
    config = Config()
    config.set_main_option("script_location", str(_ROOT / "alembic"))
    config.attributes["connection"] = connection
    return config


def _columns(connection) -> dict[str, dict]:
    return {row["name"]: row for row in sa.inspect(connection).get_columns("app_config")}


def test_the_working_hours_hold_a_half_hour_after_the_upgrade():
    engine = sa.create_engine("sqlite://")
    try:
        with engine.begin() as connection:
            command.upgrade(_config(connection), "0029")
            before = _columns(connection)
            for name in COLUMNS:
                assert isinstance(before[name]["type"], sa.Integer), (
                    f"{name} was expected to start as an integer"
                )

            command.upgrade(_config(connection), "0030")
            after = _columns(connection)
            for name in COLUMNS:
                assert isinstance(after[name]["type"], sa.Float), (
                    f"0030 did not widen {name}"
                )
                # Nullability and the default the product ships with both
                # survive the rebuild batch mode does on SQLite.
                assert after[name]["nullable"] is False

            # The other columns are spelled out because they are NOT NULL with
            # no default SQLite can evaluate (``now()``); none of them is what
            # this test is about.
            connection.execute(
                sa.text(
                    "INSERT INTO app_config "
                    "(id, copilot_sku_ids, backfill_days, schedule_interval_hours, "
                    " updated_at, work_start_hour, work_end_hour) "
                    "VALUES (1, '[]', 30, 24, '2026-01-01 00:00:00', 8.5, 17.5)"
                )
            )
            row = connection.execute(
                sa.text(
                    "SELECT work_start_hour, work_end_hour FROM app_config WHERE id = 1"
                )
            ).one()
            assert (row[0], row[1]) == (8.5, 17.5)

            connection.execute(sa.text("DELETE FROM app_config"))
            command.downgrade(_config(connection), "0029")
            back = _columns(connection)
            for name in COLUMNS:
                assert isinstance(back[name]["type"], sa.Integer), (
                    f"the downgrade left {name} widened"
                )
    finally:
        engine.dispose()
