""""Was this tip useful?" — one answer per person per coached task

Coaching tells people how to write a better brief, and until now nothing
recorded whether any of it landed. The build plan (``docs/build-plan.md`` →
phase 6) asks for a "Was this tip useful?" control on coaching, stored for
post-1.0 calibration: the point of keeping it is to find out which lever tips
people act on and which read as noise, before the wording is frozen.

``coaching_feedback`` is keyed on (conversation_id, user_id), so answering again
changes the answer instead of adding a second one, and a person can only ever
have one verdict per task. ``user_id`` is the Entra object id, the same string
as ``conversations.user_id``; the route derives it from the signed-in token, so
no request can name somebody else.

``tip_hash`` is a short hash of the coaching tip that was on screen when the
answer was given. The judge re-runs whenever a task's content or the judge's own
prompt version changes, and the tip can come back worded differently — without
the hash, an old thumbs-down would be read as a verdict on words that are no
longer there.

**No existing data is changed or cleared.** The table is new and starts empty,
nothing is backfilled, and nothing already analysed is re-judged: this records
what people say about the coaching, not what the coaching says. The downgrade
drops the table, which discards those answers — they are feedback and not
derived from anything, so they cannot be rebuilt.

Revision ID: 0020
Revises: 0019
Create Date: 2026-11-20 14:10:00
"""
from __future__ import annotations

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa

revision: str = '0020'
down_revision: str | None = '0019'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        'coaching_feedback',
        sa.Column('conversation_id', sa.Text(), nullable=False),
        sa.Column('user_id', sa.Text(), nullable=False),
        sa.Column('useful', sa.Boolean(), nullable=False),
        sa.Column('tip_hash', sa.Text(), nullable=True),
        sa.Column('answered_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        # One answer per person per task: answering again is an update.
        sa.PrimaryKeyConstraint('conversation_id', 'user_id'),
    )
    # "What have I answered?" is read per person, for the whole personal view at
    # once, so it is the user that is indexed and not the task.
    op.create_index(op.f('ix_coaching_feedback_user_id'), 'coaching_feedback', ['user_id'], unique=False)


def downgrade() -> None:
    op.drop_index(op.f('ix_coaching_feedback_user_id'), table_name='coaching_feedback')
    op.drop_table('coaching_feedback')
