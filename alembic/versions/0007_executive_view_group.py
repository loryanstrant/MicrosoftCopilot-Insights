"""executive view group

Revision ID: 0007
Revises: 0006
Create Date: 2026-11-04 10:30:00
"""
from __future__ import annotations

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa

revision: str = '0007'
down_revision: str | None = '0006'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column('app_config', sa.Column('exec_view_group_id', sa.Text(), nullable=True))


def downgrade() -> None:
    op.drop_column('app_config', 'exec_view_group_id')
