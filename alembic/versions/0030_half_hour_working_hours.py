"""Let the working day start and end on a half hour.

``work_start_hour`` and ``work_end_hour`` have been whole-hour integers since
migration 0003, so an organisation that starts at half eight had to claim it
started at eight or at nine. That is not a cosmetic rounding: every off-hours
verdict (:func:`worker.derive.is_off_hours`) is drawn at that line, so up to an
hour of each day was filed on the wrong side of it.

Widening both columns to a float is the whole change. Nothing is dropped and
nothing is rewritten: 8 read as an integer and 8.0 read as a float are the same
instant, so every existing row keeps the day it already had, and the Settings
form offers the same whole hours it always did plus the halves between them.

PostgreSQL needs the cast spelled out on the way in and the rounding spelled
out on the way back; SQLite cannot alter a column at all, so it goes through
batch mode, which rebuilds the table. The downgrade rounds to the nearest whole
hour, which is lossy by design — an integer column cannot hold half past, and
the alternative is refusing to go back.

Revision ID: 0030
Revises: 0029
"""
from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = '0030'
down_revision: str | None = '0029'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TABLE = 'app_config'
COLUMNS = (('work_start_hour', '8'), ('work_end_hour', '18'))


def upgrade() -> None:
    dialect = op.get_bind().dialect.name
    if dialect == 'postgresql':
        for name, default in COLUMNS:
            op.alter_column(
                TABLE,
                name,
                type_=sa.Float(),
                existing_type=sa.Integer(),
                existing_nullable=False,
                existing_server_default=sa.text(default),
                postgresql_using=f'{name}::double precision',
            )
        return
    with op.batch_alter_table(TABLE) as batch:
        for name, default in COLUMNS:
            batch.alter_column(
                name,
                type_=sa.Float(),
                existing_type=sa.Integer(),
                existing_nullable=False,
                existing_server_default=sa.text(default),
            )


def downgrade() -> None:
    dialect = op.get_bind().dialect.name
    if dialect == 'postgresql':
        for name, default in COLUMNS:
            op.alter_column(
                TABLE,
                name,
                type_=sa.Integer(),
                existing_type=sa.Float(),
                existing_nullable=False,
                existing_server_default=sa.text(default),
                postgresql_using=f'round({name})::integer',
            )
        return
    # SQLite has no server-side ``round`` worth trusting for the half-way case
    # and stores whatever it was given anyway, so the rebuild carries the values
    # across unchanged and the column type is what actually changes back.
    with op.batch_alter_table(TABLE) as batch:
        for name, default in COLUMNS:
            batch.alter_column(
                name,
                type_=sa.Integer(),
                existing_type=sa.Float(),
                existing_nullable=False,
                existing_server_default=sa.text(default),
            )
