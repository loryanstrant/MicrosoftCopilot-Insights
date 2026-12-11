"""prompt reader group

Reading other people's prompt and response text becomes its own permission
(issue #4): an Entra group on top of the organisation view.

Revision ID: 0011
Revises: 0010
Create Date: 2026-11-17 19:10:00
"""
from __future__ import annotations

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa

revision: str = '0011'
down_revision: str | None = '0010'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column('app_config', sa.Column('prompt_reader_group_id', sa.Text(), nullable=True))


def downgrade() -> None:
    op.drop_column('app_config', 'prompt_reader_group_id')
