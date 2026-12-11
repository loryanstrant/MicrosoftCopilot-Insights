"""message word count

The locked panel's counts line reads "N prompts · N responses · N words"
(issue #19, ``docs/specs/access-model.md``), but the only figure the database
held was ``messages.text_length`` — a character count. Showing that under the
word "words" would be a lie, so a real word count is added alongside it:
``messages.word_count``, a whitespace split of the stored text, computed at
ingest the same way ``text_length`` already is (``worker/transforms.py``).

Existing rows are backfilled from their stored text here, in batches: a real
tenant's ``messages`` table can hold millions of rows, and this must not try
to hold them all in memory at once, or in one statement, to compute it.

What the batching does and does not buy, so nobody reads more into it: it
bounds the memory and the parameter count of any one round trip, and nothing
more. ``alembic/env.py`` wraps the whole upgrade in a single transaction, so
the backfill is all-or-nothing — an interruption rolls the column back out
with it and a re-run starts from the first key again. That is the right
semantic for a schema migration (there is no state where half the rows claim a
word count they don't have), but it has an operational consequence worth
knowing on a very large table: the API container runs migrations at startup
(``RUN_MIGRATIONS_ON_STARTUP``), so the backfill's duration is startup
duration. Backfill such a tenant out of band — run the upgrade with the
container's healthcheck start period widened, or pre-run ``alembic upgrade
head`` against the database before starting the API.

Revision ID: 0013
Revises: 0012
Create Date: 2026-11-18 14:30:00
"""
from __future__ import annotations

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa

revision: str = '0013'
down_revision: str | None = '0012'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Rows read and updated per round trip. Small enough to keep one batch's
# params off the big-memory path, large enough that a multi-million-row
# table backfills in a reasonable number of round trips.
_BATCH_SIZE = 2000

_messages = sa.table(
    "messages",
    sa.column("task_id", sa.Text()),
    sa.column("message_id", sa.Text()),
    sa.column("text", sa.Text()),
    sa.column("word_count", sa.Integer()),
)


def _backfill_word_counts(bind: sa.engine.Connection) -> None:
    """Set ``word_count`` from each row's stored text, oldest key first.

    Keyset pagination on the ``(task_id, message_id)`` primary key, rather
    than ``OFFSET``, so a batch's cost doesn't grow with how far the backfill
    has already got — important once the table is in the millions of rows.
    """
    update_stmt = sa.text(
        "UPDATE messages SET word_count = :word_count "
        "WHERE task_id = :task_id AND message_id = :message_id"
    )
    last: tuple[str, str] | None = None
    while True:
        query = (
            sa.select(_messages.c.task_id, _messages.c.message_id, _messages.c.text)
            .order_by(_messages.c.task_id, _messages.c.message_id)
            .limit(_BATCH_SIZE)
        )
        if last is not None:
            query = query.where(
                sa.tuple_(_messages.c.task_id, _messages.c.message_id) > last
            )
        rows = bind.execute(query).fetchall()
        if not rows:
            break
        params = [
            {
                "task_id": task_id,
                "message_id": message_id,
                "word_count": len((text or "").split()),
            }
            for task_id, message_id, text in rows
        ]
        bind.execute(update_stmt, params)
        last = (rows[-1][0], rows[-1][1])
        if len(rows) < _BATCH_SIZE:
            break


def upgrade() -> None:
    op.add_column(
        'messages',
        sa.Column('word_count', sa.Integer(), server_default='0', nullable=False),
    )
    _backfill_word_counts(op.get_bind())


def downgrade() -> None:
    op.drop_column('messages', 'word_count')
