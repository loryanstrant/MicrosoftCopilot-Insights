"""index the two directory slicers that were measured to need it

Two indexes, and only two. Ten were proposed from reading the queries; these
are the ones ``EXPLAIN (ANALYZE, BUFFERS)`` confirmed against a loaded
PostgreSQL, on the 25,000-person load test (issue #93):

* ``entra_users (department)`` — Seq Scan, 918 buffers / 14.4 ms, becomes an
  Index Only Scan, 25 buffers / 3.88 ms.
* ``entra_users (country)`` — 918 buffers / 9.4 ms becomes 24 buffers / 3.87 ms.

The other eight are left out on purpose. They were measured against a database
that turned out to hold 2,096 conversations rather than the 647,653 the analysis
assumed, so the planner ignored them: that makes them **unproven, not
disproven**, and an index nobody has shown to help is write cost and disk for
nothing. They come back when there is a measurement behind them.

Revision ID: 0025
Revises: 0024
Create Date: 2026-11-22 16:40:00.000000
"""
from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = '0025'
down_revision: str | None = '0024'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_index(op.f('ix_entra_users_department'), 'entra_users', ['department'], unique=False)
    op.create_index(op.f('ix_entra_users_country'), 'entra_users', ['country'], unique=False)


def downgrade() -> None:
    op.drop_index(op.f('ix_entra_users_country'), table_name='entra_users')
    op.drop_index(op.f('ix_entra_users_department'), table_name='entra_users')
