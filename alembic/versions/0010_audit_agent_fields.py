"""audit agent fields

Store the agent fields Purview puts on CopilotInteraction audit records, so agent
history builds up from version 1 for the version 2 Agents page (issue #8).

Revision ID: 0010
Revises: 0009
Create Date: 2026-11-17 19:00:00
"""
from __future__ import annotations

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa

revision: str = '0010'
down_revision: str | None = '0009'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column('audit_records', sa.Column('agent_id', sa.Text(), nullable=True))
    op.add_column('audit_records', sa.Column('agent_version', sa.Text(), nullable=True))
    op.add_column('audit_records', sa.Column('app_host', sa.Text(), nullable=True))
    op.create_index('ix_audit_records_agent_name', 'audit_records', ['agent_name'])


def downgrade() -> None:
    op.drop_index('ix_audit_records_agent_name', table_name='audit_records')
    op.drop_column('audit_records', 'app_host')
    op.drop_column('audit_records', 'agent_version')
    op.drop_column('audit_records', 'agent_id')
