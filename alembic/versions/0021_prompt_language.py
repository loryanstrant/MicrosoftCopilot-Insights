"""What a brief was written in, so the Brief score isn't guessed in a language it can't read

The brief-quality framework was written and checked in English
(``docs/brief-quality.md``). Sent a brief in Japanese, the judge would still
answer with a number out of ten and a tip telling the person to write a better
brief — a guess wearing a measurement's clothes. So the worker now reads what
each brief was written in (``shared/language.py``) and holds back the ones the
scoring has not been proven in, recording ``status =
'language_not_validated'`` instead of sending them.

Two columns, because "Japanese, measured from the characters" and "Japanese,
because the Copilot client was set to Japanese" are different claims and the
page says which one it is.

**No existing data is changed.** Both columns are nullable and nothing is
backfilled: no row already in the table recorded a language, and inventing one
after the fact — from a locale that may since have changed, for a brief that
has already been scored — would be writing a measurement nobody took. Existing
analyses keep their scores. The next run re-reads any task whose content has
changed anyway, and that one records its language.

The downgrade drops the columns. Any ``language_not_validated`` row left behind
would then read as an unknown status; the worker re-plans such a task, finds no
good analysis and sends it, which is the behaviour before this existed.

Revision ID: 0021
Revises: 0020
Create Date: 2026-11-20 21:40:00
"""
from __future__ import annotations

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa

revision: str = '0021'
down_revision: str | None = '0020'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column('conversation_analysis', sa.Column('language', sa.Text(), nullable=True))
    op.add_column('conversation_analysis', sa.Column('language_basis', sa.Text(), nullable=True))
    # "Which briefs were held back, and in what?" is a question the coverage
    # line on every scored page asks, so the language is indexed and the basis
    # — which is only ever read alongside a row already found — is not.
    op.create_index(
        op.f('ix_conversation_analysis_language'), 'conversation_analysis', ['language'], unique=False
    )


def downgrade() -> None:
    op.drop_index(op.f('ix_conversation_analysis_language'), table_name='conversation_analysis')
    op.drop_column('conversation_analysis', 'language_basis')
    op.drop_column('conversation_analysis', 'language')
