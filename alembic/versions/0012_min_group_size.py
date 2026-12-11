"""minimum group size

The number that protects small groups becomes an administrator setting
(issue #19, ``docs/specs/access-model.md``): departments below it are folded
together on the executive pages, and the team and organisation figures on
*How you compare* are withheld. It was the ``MIN_TEAM_PEERS`` constant in
``api/metrics.py``, fixed at five.

Revision ID: 0012
Revises: 0011
Create Date: 2026-11-18 10:05:00
"""
from __future__ import annotations

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa

revision: str = '0012'
down_revision: str | None = '0011'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        'app_config',
        sa.Column('min_group_size', sa.Integer(), server_default='5', nullable=False),
    )


def downgrade() -> None:
    op.drop_column('app_config', 'min_group_size')
