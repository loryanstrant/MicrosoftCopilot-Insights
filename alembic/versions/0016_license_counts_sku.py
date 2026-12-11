"""which subscription each daily licence row came from

``license_counts`` holds one row per Copilot-granting subscription per day
(``worker/ingest.py::sync_license_counts``), but the row never said *which*
subscription it was. On a tenant with one Copilot SKU that is invisible. On a
tenant with two — Microsoft 365 Copilot and Copilot for Sales, say — a day is
two anonymous rows, and the Licences page could total them but could never
answer "which of our subscriptions has the spare seats", which is the question
somebody opens it with.

Two nullable columns are added: ``sku_id`` and ``sku_name``. Nullable on
purpose, and deliberately **not** backfilled. The subscription identity was
never recorded, so there is nothing to recover it from: every row collected
before this migration genuinely does not know which subscription it came from,
and inventing an answer — picking the tenant's only current SKU, say — would
attribute history to a subscription that may not have existed on that day. The
page reads a null as "not recorded then" and says so, rather than showing a
breakdown that looks complete and is not.

Revision ID: 0016
Revises: 0015
Create Date: 2026-11-20 00:30:00
"""
from __future__ import annotations

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa

revision: str = '0016'
down_revision: str | None = '0015'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column('license_counts', sa.Column('sku_id', sa.Text(), nullable=True))
    op.add_column('license_counts', sa.Column('sku_name', sa.Text(), nullable=True))


def downgrade() -> None:
    op.drop_column('license_counts', 'sku_name')
    op.drop_column('license_counts', 'sku_id')
