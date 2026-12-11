"""brief quality: one framework, ratings out of 3, and the old scores cleared

The judge used to be asked for seven numbers out of 10 and the code averaged
them. From version 1 of the brief-quality framework (``docs/brief-quality.md``,
issue #17) it answers three yes/no checks per lever, the rating out of 3 is how
many of them passed in order, and the score out of 10 is arithmetic over the
levers that applied. Three columns are added to carry what that needs:

* ``framework_version`` — which framework produced the row. Scores are not
  comparable across versions, so this is how a page knows not to draw a trend
  line through the change.
* ``levers_applied`` — how many levers applied, so "8" can be shown as "8, over
  five levers" instead of implying every brief was judged on the same things.
* ``lever_detail`` — the reason, the quoted evidence, the three checks and the
  tip, per lever. This is what "why did I get that?" is answered from.

**The old scores are cleared rather than converted.** A 7 out of 10 from the
old prompt and a 7 out of 10 from this one are not the same claim: the old one
was the model's own number, this one is arithmetic over checks it answered. A
conversion table would have produced numbers nobody measured, which is exactly
what ``AGENTS.md`` forbids. So every scored row has its score, its seven lever
values, its coaching text and its input hash set to NULL, and the next analysis
run judges those tasks again on the new framework — at model cost, which the
runbook now says. No installation is carrying real history through this change;
the only rows that existed were demonstration data, and the runbook says to run
the seeder again on a demonstration installation.

Revision ID: 0017
Revises: 0016
Create Date: 2026-11-20 08:10:00
"""
from __future__ import annotations

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision: str = '0017'
down_revision: str | None = '0016'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_JSON = postgresql.JSONB(astext_type=sa.Text()).with_variant(sa.JSON(), 'sqlite')

_LEVERS = ('goal', 'context', 'sources', 'expectation', 'deliverable', 'guardrails', 'done_criteria')


def upgrade() -> None:
    op.add_column('conversation_analysis', sa.Column('framework_version', sa.Integer(), nullable=True))
    op.add_column('conversation_analysis', sa.Column('levers_applied', sa.Integer(), nullable=True))
    op.add_column('conversation_analysis', sa.Column('lever_detail', _JSON, nullable=True))

    # Clear what the old framework measured, on every row that has it. A
    # cleared row shows "not judged yet" rather than a number on a scale the
    # pages no longer use. The coaching text goes with it: a tip that says
    # which lever to work on, with no rating behind it, is advice nothing
    # supports. Either a row carries this framework's judgement or it carries
    # none of it.
    columns = ', '.join(f'{lever} = NULL' for lever in _LEVERS)
    op.execute(sa.text(
        'UPDATE conversation_analysis '
        'SET delegation_score = NULL, weakest_lever = NULL, '
        f'coaching_tip = NULL, better_prompt = NULL, {columns} '
        'WHERE framework_version IS NULL'
    ))
    # Clearing the input hash is what makes the next analysis run judge these
    # tasks again rather than recognising them as unchanged. Demonstration
    # fixtures keep theirs: they are never sent to a model, so re-running the
    # seeder is what restores them (``scripts/seed_demo.py --reset``).
    op.execute(sa.text(
        "UPDATE conversation_analysis SET input_hash = NULL "
        "WHERE input_hash IS NOT NULL AND input_hash <> 'demo'"
    ))


def downgrade() -> None:
    op.drop_column('conversation_analysis', 'lever_detail')
    op.drop_column('conversation_analysis', 'levers_applied')
    op.drop_column('conversation_analysis', 'framework_version')
