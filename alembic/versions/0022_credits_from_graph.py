"""credits from graph

Eight new tables and nothing else. Additive on purpose: the uploaded credit
history in ``credit_imports``, ``credit_consumption`` and
``cowork_usage_reports`` stays exactly where it is even though phase 8d removes
the page that put it there. Deleting somebody's history to tidy up a schema is
not a trade this product makes.

Revision ID: 0022
Revises: 0021
Create Date: 2026-11-21 06:40:00.000000
"""
from __future__ import annotations

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa

revision: str = '0022'
down_revision: str | None = '0021'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        'credit_balances',
        sa.Column('billing_method', sa.Text(), nullable=False),
        sa.Column('purchased_quantity', sa.Float(), nullable=True),
        sa.Column('consumed_quantity', sa.Float(), nullable=True),
        sa.Column('remaining_quantity', sa.Float(), nullable=True),
        sa.Column('unit', sa.Text(), nullable=True),
        sa.Column('provider_as_of', sa.DateTime(timezone=True), nullable=True),
        sa.Column('fetched_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('partial', sa.Boolean(), server_default='false', nullable=False),
        sa.Column('note', sa.Text(), nullable=True),
        sa.PrimaryKeyConstraint('billing_method'),
    )
    op.create_table(
        'credit_day_status',
        sa.Column('id', sa.Integer(), autoincrement=True, nullable=False),
        sa.Column('report', sa.Text(), nullable=False),
        sa.Column('usage_date', sa.Date(), nullable=False),
        sa.Column('complete', sa.Boolean(), server_default='false', nullable=False),
        sa.Column('rows', sa.Integer(), server_default='0', nullable=False),
        sa.Column('data_unavailable', sa.Boolean(), server_default='false', nullable=False),
        sa.Column('error', sa.Text(), nullable=True),
        sa.Column('note', sa.Text(), nullable=True),
        sa.Column('provider_as_of', sa.DateTime(timezone=True), nullable=True),
        sa.Column('fetched_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('report', 'usage_date', name='uq_credit_day_status'),
    )
    op.create_index(op.f('ix_credit_day_status_report'), 'credit_day_status', ['report'], unique=False)
    op.create_index(op.f('ix_credit_day_status_usage_date'), 'credit_day_status', ['usage_date'], unique=False)
    op.create_table(
        'credit_service_days',
        sa.Column('id', sa.Integer(), autoincrement=True, nullable=False),
        sa.Column('usage_date', sa.Date(), nullable=False),
        sa.Column('service_id', sa.Text(), nullable=False),
        sa.Column('consumed_quantity', sa.Float(), nullable=True),
        sa.Column('unit', sa.Text(), nullable=True),
        sa.Column('fetched_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('partial', sa.Boolean(), server_default='false', nullable=False),
        sa.Column('note', sa.Text(), nullable=True),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('usage_date', 'service_id', name='uq_credit_service_day'),
    )
    op.create_index(op.f('ix_credit_service_days_service_id'), 'credit_service_days', ['service_id'], unique=False)
    op.create_index(op.f('ix_credit_service_days_usage_date'), 'credit_service_days', ['usage_date'], unique=False)
    op.create_table(
        'credit_user_days',
        sa.Column('id', sa.Integer(), autoincrement=True, nullable=False),
        sa.Column('usage_date', sa.Date(), nullable=False),
        sa.Column('user_id', sa.Text(), nullable=False),
        sa.Column('consumed_quantity', sa.Float(), nullable=True),
        sa.Column('unit', sa.Text(), nullable=True),
        sa.Column('session_count', sa.Integer(), nullable=True),
        sa.Column('fetched_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('partial', sa.Boolean(), server_default='false', nullable=False),
        sa.Column('note', sa.Text(), nullable=True),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('usage_date', 'user_id', name='uq_credit_user_day'),
    )
    op.create_index(op.f('ix_credit_user_days_usage_date'), 'credit_user_days', ['usage_date'], unique=False)
    op.create_index(op.f('ix_credit_user_days_user_id'), 'credit_user_days', ['user_id'], unique=False)
    op.create_table(
        'credit_group_days',
        sa.Column('id', sa.Integer(), autoincrement=True, nullable=False),
        sa.Column('usage_date', sa.Date(), nullable=False),
        sa.Column('group_id', sa.Text(), nullable=False),
        sa.Column('consumed_quantity', sa.Float(), nullable=True),
        sa.Column('unit', sa.Text(), nullable=True),
        sa.Column('session_count', sa.Integer(), nullable=True),
        sa.Column('fetched_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('partial', sa.Boolean(), server_default='false', nullable=False),
        sa.Column('note', sa.Text(), nullable=True),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('usage_date', 'group_id', name='uq_credit_group_day'),
    )
    op.create_index(op.f('ix_credit_group_days_group_id'), 'credit_group_days', ['group_id'], unique=False)
    op.create_index(op.f('ix_credit_group_days_usage_date'), 'credit_group_days', ['usage_date'], unique=False)
    op.create_table(
        'credit_funding_months',
        sa.Column('id', sa.Integer(), autoincrement=True, nullable=False),
        sa.Column('period_month', sa.Text(), nullable=False),
        sa.Column('funding_class', sa.Text(), nullable=False),
        sa.Column('consumed_quantity', sa.Float(), nullable=True),
        sa.Column('unit', sa.Text(), nullable=True),
        sa.Column('provider_as_of', sa.DateTime(timezone=True), nullable=True),
        sa.Column('fetched_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('partial', sa.Boolean(), server_default='false', nullable=False),
        sa.Column('note', sa.Text(), nullable=True),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('period_month', 'funding_class', name='uq_credit_funding_month'),
    )
    op.create_index(op.f('ix_credit_funding_months_funding_class'), 'credit_funding_months', ['funding_class'], unique=False)
    op.create_index(op.f('ix_credit_funding_months_period_month'), 'credit_funding_months', ['period_month'], unique=False)
    op.create_table(
        'credit_user_services',
        sa.Column('id', sa.Integer(), autoincrement=True, nullable=False),
        sa.Column('usage_date', sa.Date(), nullable=False),
        sa.Column('user_id', sa.Text(), nullable=False),
        sa.Column('service_id', sa.Text(), nullable=False),
        sa.Column('consumed_quantity', sa.Float(), nullable=True),
        sa.Column('unit', sa.Text(), nullable=True),
        sa.Column('fetched_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('partial', sa.Boolean(), server_default='false', nullable=False),
        sa.Column('note', sa.Text(), nullable=True),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('usage_date', 'user_id', 'service_id', name='uq_credit_user_service'),
    )
    op.create_index(op.f('ix_credit_user_services_service_id'), 'credit_user_services', ['service_id'], unique=False)
    op.create_index(op.f('ix_credit_user_services_usage_date'), 'credit_user_services', ['usage_date'], unique=False)
    op.create_index(op.f('ix_credit_user_services_user_id'), 'credit_user_services', ['user_id'], unique=False)
    op.create_table(
        'credit_sessions',
        sa.Column('session_id', sa.Text(), nullable=False),
        sa.Column('user_id', sa.Text(), nullable=False),
        sa.Column('source_session_id', sa.Text(), nullable=True),
        sa.Column('started_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('ended_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('consumed_quantity', sa.Float(), nullable=True),
        sa.Column('unit', sa.Text(), nullable=True),
        sa.Column('usage_date', sa.Date(), nullable=False),
        sa.Column('fetched_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.Column('partial', sa.Boolean(), server_default='false', nullable=False),
        sa.Column('note', sa.Text(), nullable=True),
        sa.PrimaryKeyConstraint('session_id'),
    )
    op.create_index(op.f('ix_credit_sessions_started_at'), 'credit_sessions', ['started_at'], unique=False)
    op.create_index(op.f('ix_credit_sessions_usage_date'), 'credit_sessions', ['usage_date'], unique=False)
    op.create_index(op.f('ix_credit_sessions_user_id'), 'credit_sessions', ['user_id'], unique=False)


def downgrade() -> None:
    op.drop_index(op.f('ix_credit_sessions_user_id'), table_name='credit_sessions')
    op.drop_index(op.f('ix_credit_sessions_usage_date'), table_name='credit_sessions')
    op.drop_index(op.f('ix_credit_sessions_started_at'), table_name='credit_sessions')
    op.drop_table('credit_sessions')
    op.drop_index(op.f('ix_credit_user_services_user_id'), table_name='credit_user_services')
    op.drop_index(op.f('ix_credit_user_services_usage_date'), table_name='credit_user_services')
    op.drop_index(op.f('ix_credit_user_services_service_id'), table_name='credit_user_services')
    op.drop_table('credit_user_services')
    op.drop_index(op.f('ix_credit_funding_months_period_month'), table_name='credit_funding_months')
    op.drop_index(op.f('ix_credit_funding_months_funding_class'), table_name='credit_funding_months')
    op.drop_table('credit_funding_months')
    op.drop_index(op.f('ix_credit_group_days_usage_date'), table_name='credit_group_days')
    op.drop_index(op.f('ix_credit_group_days_group_id'), table_name='credit_group_days')
    op.drop_table('credit_group_days')
    op.drop_index(op.f('ix_credit_user_days_user_id'), table_name='credit_user_days')
    op.drop_index(op.f('ix_credit_user_days_usage_date'), table_name='credit_user_days')
    op.drop_table('credit_user_days')
    op.drop_index(op.f('ix_credit_service_days_usage_date'), table_name='credit_service_days')
    op.drop_index(op.f('ix_credit_service_days_service_id'), table_name='credit_service_days')
    op.drop_table('credit_service_days')
    op.drop_index(op.f('ix_credit_day_status_usage_date'), table_name='credit_day_status')
    op.drop_index(op.f('ix_credit_day_status_report'), table_name='credit_day_status')
    op.drop_table('credit_day_status')
    op.drop_table('credit_balances')
