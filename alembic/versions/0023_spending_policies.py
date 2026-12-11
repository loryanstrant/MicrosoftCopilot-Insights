"""spending policies and their audiences

Five new tables and nothing else. Additive on purpose: like ``0022``, this
migration drops and alters nothing, so the uploaded credit history in
``credit_imports``, ``credit_consumption`` and ``cowork_usage_reports`` is
untouched (``docs/specs/phase-8-cost-and-value.md`` -> 8d.4).

Revision ID: 0023
Revises: 0022
Create Date: 2026-11-21 10:20:00.000000
"""
from __future__ import annotations

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = '0023'
down_revision: str | None = '0022'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_JSON = postgresql.JSONB(astext_type=sa.Text()).with_variant(sa.JSON(), 'sqlite')


def upgrade() -> None:
    op.create_table(
        'credit_spending_policies',
        sa.Column('policy_id', sa.Text(), nullable=False),
        sa.Column('odata_type', sa.Text(), nullable=True),
        sa.Column('audience', sa.Text(), nullable=True),
        sa.Column('display_name', sa.Text(), nullable=True),
        sa.Column('status', sa.Text(), nullable=True),
        sa.Column('billing_methods', sa.Text(), nullable=True),
        sa.Column('etag', sa.Text(), nullable=True),
        sa.Column('created_date_time', sa.DateTime(timezone=True), nullable=True),
        sa.Column('last_modified_date_time', sa.DateTime(timezone=True), nullable=True),
        sa.Column('period_limit_type', sa.Text(), nullable=True),
        sa.Column('period_limit_value', sa.Float(), nullable=True),
        sa.Column('period_limit_unit', sa.Text(), nullable=True),
        sa.Column('period_limit_unlimited', sa.Boolean(), nullable=True),
        sa.Column('per_user_limit_type', sa.Text(), nullable=True),
        sa.Column('per_user_limit_value', sa.Float(), nullable=True),
        sa.Column('per_user_limit_unit', sa.Text(), nullable=True),
        sa.Column('per_user_limit_unlimited', sa.Boolean(), nullable=True),
        sa.Column('email_alerts_enabled', sa.Boolean(), nullable=True),
        sa.Column('email_thresholds', _JSON, nullable=True),
        sa.Column('email_recipient_ids', _JSON, nullable=True),
        sa.Column('fetched_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('partial', sa.Boolean(), server_default='false', nullable=False),
        sa.Column('note', sa.Text(), nullable=True),
        sa.PrimaryKeyConstraint('policy_id'),
    )
    op.create_index(op.f('ix_credit_spending_policies_audience'), 'credit_spending_policies', ['audience'], unique=False)
    op.create_table(
        'credit_policy_services',
        sa.Column('id', sa.Integer(), autoincrement=True, nullable=False),
        sa.Column('policy_id', sa.Text(), nullable=False),
        sa.Column('service_id', sa.Text(), nullable=False),
        sa.Column('state', sa.Text(), nullable=True),
        sa.Column('parent_status', sa.Text(), nullable=True),
        sa.Column('parent_etag', sa.Text(), nullable=True),
        sa.Column('fetched_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('note', sa.Text(), nullable=True),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('policy_id', 'service_id', name='uq_credit_policy_service'),
    )
    op.create_index(op.f('ix_credit_policy_services_policy_id'), 'credit_policy_services', ['policy_id'], unique=False)
    op.create_index(op.f('ix_credit_policy_services_service_id'), 'credit_policy_services', ['service_id'], unique=False)
    op.create_table(
        'credit_policy_groups',
        sa.Column('id', sa.Integer(), autoincrement=True, nullable=False),
        sa.Column('policy_id', sa.Text(), nullable=False),
        sa.Column('group_id', sa.Text(), nullable=False),
        sa.Column('display_name', sa.Text(), nullable=True),
        sa.Column('fetched_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('note', sa.Text(), nullable=True),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('policy_id', 'group_id', name='uq_credit_policy_group'),
    )
    op.create_index(op.f('ix_credit_policy_groups_group_id'), 'credit_policy_groups', ['group_id'], unique=False)
    op.create_index(op.f('ix_credit_policy_groups_policy_id'), 'credit_policy_groups', ['policy_id'], unique=False)
    op.create_table(
        'credit_policy_group_members',
        sa.Column('id', sa.Integer(), autoincrement=True, nullable=False),
        sa.Column('group_id', sa.Text(), nullable=False),
        sa.Column('user_id', sa.Text(), nullable=False),
        sa.Column('fetched_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('group_id', 'user_id', name='uq_credit_policy_group_member'),
    )
    op.create_index(op.f('ix_credit_policy_group_members_group_id'), 'credit_policy_group_members', ['group_id'], unique=False)
    op.create_index(op.f('ix_credit_policy_group_members_user_id'), 'credit_policy_group_members', ['user_id'], unique=False)
    op.create_table(
        'credit_policy_group_sync',
        sa.Column('group_id', sa.Text(), nullable=False),
        sa.Column('delta_link', sa.Text(), nullable=True),
        sa.Column('members', sa.Integer(), server_default='0', nullable=False),
        sa.Column('complete', sa.Boolean(), server_default='false', nullable=False),
        sa.Column('last_full_read_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('last_delta_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('error', sa.Text(), nullable=True),
        sa.Column('note', sa.Text(), nullable=True),
        sa.Column('fetched_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.PrimaryKeyConstraint('group_id'),
    )


def downgrade() -> None:
    op.drop_table('credit_policy_group_sync')
    op.drop_index(op.f('ix_credit_policy_group_members_user_id'), table_name='credit_policy_group_members')
    op.drop_index(op.f('ix_credit_policy_group_members_group_id'), table_name='credit_policy_group_members')
    op.drop_table('credit_policy_group_members')
    op.drop_index(op.f('ix_credit_policy_groups_policy_id'), table_name='credit_policy_groups')
    op.drop_index(op.f('ix_credit_policy_groups_group_id'), table_name='credit_policy_groups')
    op.drop_table('credit_policy_groups')
    op.drop_index(op.f('ix_credit_policy_services_service_id'), table_name='credit_policy_services')
    op.drop_index(op.f('ix_credit_policy_services_policy_id'), table_name='credit_policy_services')
    op.drop_table('credit_policy_services')
    op.drop_index(op.f('ix_credit_spending_policies_audience'), table_name='credit_spending_policies')
    op.drop_table('credit_spending_policies')
