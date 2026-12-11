"""local account views

Revision ID: 0009
Revises: 0008
Create Date: 2026-11-06 12:30:00
"""
from __future__ import annotations

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa

revision: str = '0009'
down_revision: str | None = '0008'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column('app_users', sa.Column('view_scope', sa.Text(), nullable=True))
    op.add_column('app_users', sa.Column('persona_user_id', sa.Text(), nullable=True))


def downgrade() -> None:
    op.drop_column('app_users', 'persona_user_id')
    op.drop_column('app_users', 'view_scope')
