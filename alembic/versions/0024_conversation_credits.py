"""what each Cowork task cost, from Microsoft's own billing sessions

One new table and nothing else. Additive like ``0022`` and ``0023``:
``conversation_costs`` is left exactly as it is, because the figure built from
the uploaded export and the figure matched to a billing session are two
different answers and the uploaded one keeps its rows
(``docs/specs/phase-8-cost-and-value.md`` -> 8d.4).

Revision ID: 0024
Revises: 0023
Create Date: 2026-11-21 13:10:00.000000
"""
from __future__ import annotations

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa

revision: str = '0024'
down_revision: str | None = '0023'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        'conversation_credits',
        sa.Column('conversation_id', sa.Text(), nullable=False),
        sa.Column('user_id', sa.Text(), nullable=False),
        sa.Column('usage_date', sa.Date(), nullable=False),
        sa.Column('credits', sa.Float(), nullable=False),
        sa.Column('unit', sa.Text(), nullable=True),
        sa.Column('basis', sa.Text(), nullable=False),
        sa.Column('session_id', sa.Text(), nullable=True),
        sa.Column('sessions', sa.Integer(), server_default='0', nullable=False),
        sa.Column('fetched_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('partial', sa.Boolean(), server_default='false', nullable=False),
        sa.Column('note', sa.Text(), nullable=True),
        sa.PrimaryKeyConstraint('conversation_id'),
    )
    op.create_index(op.f('ix_conversation_credits_basis'), 'conversation_credits', ['basis'], unique=False)
    op.create_index(op.f('ix_conversation_credits_usage_date'), 'conversation_credits', ['usage_date'], unique=False)
    op.create_index(op.f('ix_conversation_credits_user_id'), 'conversation_credits', ['user_id'], unique=False)


def downgrade() -> None:
    op.drop_index(op.f('ix_conversation_credits_user_id'), table_name='conversation_credits')
    op.drop_index(op.f('ix_conversation_credits_usage_date'), table_name='conversation_credits')
    op.drop_index(op.f('ix_conversation_credits_basis'), table_name='conversation_credits')
    op.drop_table('conversation_credits')
