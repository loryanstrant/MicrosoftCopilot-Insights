"""executive use-case minimum

Revision ID: 0008
Revises: 0007
Create Date: 2026-11-06 11:30:00
"""
from __future__ import annotations

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa

revision: str = '0008'
down_revision: str | None = '0007'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        'app_config',
        sa.Column('exec_use_case_min_people', sa.Integer(), server_default='5', nullable=False),
    )


def downgrade() -> None:
    op.drop_column('app_config', 'exec_use_case_min_people')
