"""the Prompt Analyser's carry-overs: sentiment, an adoption insight, and the governance flags

Insights replaces the Prompt Analyser as well as the usage reporter, so the
things that product measured and this one did not have to arrive here before a
tenant can be asked to switch off (``docs/parity.md``). This migration carries
over the three it was missing:

* ``conversation_analysis.sentiment`` — how the person sounded across their own
  prompts. Their tone, not whether the task went well.
* ``conversation_analysis.insight`` — one sentence for whoever is responsible
  for Copilot adoption, which is a different reader from ``coaching_tip``'s.
  The Prompt Analyser's *theme* and *improvement* are not added again: this
  product already has them as ``summary`` and ``coaching_tip``, and two columns
  for one meaning is how a report ends up disagreeing with itself.
* ``message_analysis`` — one row per prompt a person actually typed, carrying
  that prompt's sentiment, what it asked for, and three 1-10 confidences: does
  it contain somebody's name, personal or confidential information, profanity.

The confidences are stored as the model answered them (clamped to 1-10), not as
yes/no. ``shared.governance.FLAG_THRESHOLD`` turns one into "yes, it contains
one" on read, at the same 7 the Prompt Analyser used, so the same prompts are
flagged after a move as before it. ``conversation_analysis.sensitive_info`` now
means "one of this task's prompts crossed that line" and is derived rather than
asked for.

These are columns on their own table rather than on ``messages`` because
``messages`` is rebuilt from Graph at every collection: a judgement written
there would be deleted by the next ingest.

Also ``app_config.analysis_mode``: ``merged`` (the default, one call per task)
or ``split`` (a second, governance-only call, which is the half an organisation
can point at a cheaper model or its own classifier).

**No data is cleared and no backfill runs.** The judge's prompt version is part
of every analysis's input hash, and it moves to ``bq-2`` with this change, so
the next analysis run re-judges every task on its own and fills the new columns
at model cost — which ``docs/implementation/11-operations-runbook.md`` already
says an upgrade to the judge costs. A demonstration installation re-runs
``python -m scripts.seed_demo --reset``.

Revision ID: 0018
Revises: 0017
Create Date: 2026-11-20 10:40:00
"""
from __future__ import annotations

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa

revision: str = '0018'
down_revision: str | None = '0017'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column('conversation_analysis', sa.Column('sentiment', sa.Text(), nullable=True))
    op.add_column('conversation_analysis', sa.Column('insight', sa.Text(), nullable=True))
    op.create_index(
        op.f('ix_conversation_analysis_sentiment'), 'conversation_analysis', ['sentiment'], unique=False
    )

    op.add_column(
        'app_config',
        sa.Column('analysis_mode', sa.Text(), server_default='merged', nullable=False),
    )

    op.create_table(
        'message_analysis',
        sa.Column('conversation_id', sa.Text(), nullable=False),
        sa.Column('message_id', sa.Text(), nullable=False),
        sa.Column('prompt_index', sa.Integer(), nullable=False),
        sa.Column('sentiment', sa.Text(), nullable=True),
        sa.Column('category', sa.Text(), nullable=True),
        sa.Column('name_confidence', sa.Integer(), nullable=True),
        sa.Column('sensitive_confidence', sa.Integer(), nullable=True),
        sa.Column('profanity_confidence', sa.Integer(), nullable=True),
        sa.Column('analysed_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        # The same key as ``messages``: a Graph message id is a millisecond
        # timestamp, so two people's prompts can share one.
        sa.PrimaryKeyConstraint('conversation_id', 'message_id'),
    )
    op.create_index(op.f('ix_message_analysis_sentiment'), 'message_analysis', ['sentiment'], unique=False)
    op.create_index(op.f('ix_message_analysis_category'), 'message_analysis', ['category'], unique=False)


def downgrade() -> None:
    op.drop_index(op.f('ix_message_analysis_category'), table_name='message_analysis')
    op.drop_index(op.f('ix_message_analysis_sentiment'), table_name='message_analysis')
    op.drop_table('message_analysis')
    op.drop_column('app_config', 'analysis_mode')
    op.drop_index(op.f('ix_conversation_analysis_sentiment'), table_name='conversation_analysis')
    op.drop_column('conversation_analysis', 'insight')
    op.drop_column('conversation_analysis', 'sentiment')
