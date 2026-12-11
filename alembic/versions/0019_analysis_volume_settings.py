"""what gets analysed: everything, or a sample from each person

Collection counts everything either way. These three settings decide only what
is sent to Azure OpenAI to be judged, which is the half that costs money
(``docs/consolidation.md`` → *Collection and analysis volume*):

* ``app_config.analysis_scope`` — ``everything`` (the default, and what every
  installation does today) or ``sample``.
* ``app_config.analysis_sample_per_week`` — in sample mode, how many
  conversations per person per week are judged, newest first. Default 10.
* ``app_config.analysis_backfill_days`` — how many of the collected days a
  backfill analyses. NULL means all of them, which is a different answer from
  any number and is why this column is nullable with no default.

**No data is cleared and nothing is re-analysed.** The defaults reproduce
exactly today's behaviour, and none of the three is part of an analysis's input
hash: narrowing to a sample changes which tasks are sent from now on, not
whether an analysis already written is correct. Widening back to everything
picks the skipped tasks up on the next run, because a task that was never sent
has no analysis row to match against.

Revision ID: 0019
Revises: 0018
Create Date: 2026-11-20 11:20:00
"""
from __future__ import annotations

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa

revision: str = '0019'
down_revision: str | None = '0018'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column('app_config', sa.Column('analysis_backfill_days', sa.Integer(), nullable=True))
    op.add_column(
        'app_config',
        sa.Column('analysis_scope', sa.Text(), server_default='everything', nullable=False),
    )
    op.add_column(
        'app_config',
        sa.Column('analysis_sample_per_week', sa.Integer(), server_default='10', nullable=False),
    )


def downgrade() -> None:
    op.drop_column('app_config', 'analysis_sample_per_week')
    op.drop_column('app_config', 'analysis_scope')
    op.drop_column('app_config', 'analysis_backfill_days')
