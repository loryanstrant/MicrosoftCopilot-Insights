"""collect from every copilot app

Collection used to ask Graph for the Cowork app class alone, so every row in
``tasks`` and ``messages`` is a Cowork row and nothing recorded which app it
came from. Phase 3 (issue #18) widens collection to every Copilot app, which
needs somewhere to put the answer:

* ``messages.app_class`` / ``conversation_type`` — what Graph stamped on the
  interaction, kept raw (``shared/copilot_apps.py`` names it for the UI);
* ``messages.prompt_origin`` — ``typed`` or ``system``, so analysis can score
  only what a person actually wrote;
* ``tasks.app_class`` / ``app_name`` / ``conversation_type`` — the same answer
  for the conversation, folded from its messages;
* ``tasks.is_cowork`` — a Cowork task carries the extra Cowork fields, and the
  Cowork-only pages and the schedule and wastage analysis read this flag.

Existing rows are backfilled as Cowork, because that is what they are: the
collector could not have stored anything else. Their prompts are backfilled as
``typed`` for the same reason. This is a statement about how the rows were
collected, not a measurement of them.

The per-user watermark keys in ``ingest_state`` are renamed from ``cowork:<id>``
to ``copilot:<id>`` to match what they now track. A running deployment keeps its
position: without the rename, every user would look unseen and re-read the last
24 hours. ``audit:tenant``, ``backfill:<id>`` and ``backfillstart:<id>`` are
left alone.

Backfills are batched with keyset pagination for the reasons set out in full in
``0013_message_word_count.py``: it bounds one round trip's memory and parameter
count and nothing else. ``alembic/env.py`` wraps the whole upgrade in a single
transaction, so this is still all-or-nothing, and the API container runs
migrations at startup (``RUN_MIGRATIONS_ON_STARTUP``), so on a very large table
the backfill's duration is startup duration — pre-run ``alembic upgrade head``
against the database before starting the API for such a tenant.

Revision ID: 0014
Revises: 0013
Create Date: 2026-11-19 10:00:00
"""
from __future__ import annotations

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa

revision: str = '0014'
down_revision: str | None = '0013'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Rows per round trip, as in 0013.
_BATCH_SIZE = 2000

# What every already-collected row is, spelled out rather than imported:
# a migration has to keep saying the same thing after the application's
# constants move on.
_COWORK_APP_CLASS = "IPM.SkypeTeams.Message.Copilot.CoworkChat"
_COWORK_APP_NAME = "Cowork"
_COWORK_CONVERSATION_TYPE = "coworkchat"
_ORIGIN_TYPED = "typed"

_OLD_WATERMARK_PREFIX = "cowork:"
_NEW_WATERMARK_PREFIX = "copilot:"

_messages = sa.table(
    "messages",
    sa.column("task_id", sa.Text()),
    sa.column("message_id", sa.Text()),
    sa.column("kind", sa.Text()),
    sa.column("app_class", sa.Text()),
    sa.column("conversation_type", sa.Text()),
    sa.column("prompt_origin", sa.Text()),
)

_tasks = sa.table(
    "tasks",
    sa.column("task_id", sa.Text()),
    sa.column("app_class", sa.Text()),
    sa.column("app_name", sa.Text()),
    sa.column("conversation_type", sa.Text()),
    sa.column("is_cowork", sa.Boolean()),
)

_ingest_state = sa.table("ingest_state", sa.column("key", sa.Text()))


def _message_key(row: sa.Row) -> tuple[str, str]:
    return (row[0], row[1])


def _backfill_messages(bind: sa.engine.Connection) -> None:
    """Mark every collected message as Cowork, and its prompts as typed.

    Only rows that have no app yet (``app_class IS NULL``). The column was added
    a few statements ago, so on a normal upgrade that is every row; the guard is
    there because the batch window is a key range rather than a row list, and a
    row written inside the range while the backfill walks it already knows its
    own app and must not be relabelled as Cowork. It also makes a re-run
    harmless.
    """
    key = sa.tuple_(_messages.c.task_id, _messages.c.message_id)
    last: tuple[str, str] | None = None
    while True:
        query = (
            sa.select(_messages.c.task_id, _messages.c.message_id)
            .where(_messages.c.app_class.is_(None))
            .order_by(_messages.c.task_id, _messages.c.message_id)
            .limit(_BATCH_SIZE)
        )
        if last is not None:
            query = query.where(key > last)
        rows = bind.execute(query).fetchall()
        if not rows:
            break
        first, end = _message_key(rows[0]), _message_key(rows[-1])
        bind.execute(
            _messages.update()
            .where(key >= first)
            .where(key <= end)
            .where(_messages.c.app_class.is_(None))
            .values(
                app_class=_COWORK_APP_CLASS,
                conversation_type=_COWORK_CONVERSATION_TYPE,
                # Responses have no origin: only a prompt was written by
                # somebody or raised by something.
                prompt_origin=sa.case(
                    (_messages.c.kind == "prompt", sa.literal(_ORIGIN_TYPED)),
                    else_=sa.null(),
                ),
            )
        )
        last = end
        if len(rows) < _BATCH_SIZE:
            break


def _backfill_tasks(bind: sa.engine.Connection) -> None:
    """Mark every collected conversation as a Cowork task.

    ``app_name IS NULL`` for the same reason as the messages backfill: the key
    range can gain a row that already knows which app it came from.
    """
    last: str | None = None
    while True:
        query = (
            sa.select(_tasks.c.task_id)
            .where(_tasks.c.app_name.is_(None))
            .order_by(_tasks.c.task_id)
            .limit(_BATCH_SIZE)
        )
        if last is not None:
            query = query.where(_tasks.c.task_id > last)
        rows = bind.execute(query).fetchall()
        if not rows:
            break
        first, end = rows[0][0], rows[-1][0]
        bind.execute(
            _tasks.update()
            .where(_tasks.c.task_id >= first)
            .where(_tasks.c.task_id <= end)
            .where(_tasks.c.app_name.is_(None))
            .values(
                app_class=_COWORK_APP_CLASS,
                app_name=_COWORK_APP_NAME,
                conversation_type=_COWORK_CONVERSATION_TYPE,
                is_cowork=True,
            )
        )
        last = end
        if len(rows) < _BATCH_SIZE:
            break


def _rename_watermarks(bind: sa.engine.Connection, old: str, new: str) -> None:
    """Re-prefix the per-user interaction watermarks, keeping their position.

    One statement: there is one row per licensed user, not one per message.
    """
    bind.execute(
        _ingest_state.update()
        .where(_ingest_state.c.key.like(f"{old}%"))
        .values(
            key=sa.literal(new) + sa.func.substr(_ingest_state.c.key, len(old) + 1)
        )
    )


def upgrade() -> None:
    op.add_column('messages', sa.Column('app_class', sa.Text(), nullable=True))
    op.add_column('messages', sa.Column('conversation_type', sa.Text(), nullable=True))
    op.add_column('messages', sa.Column('prompt_origin', sa.Text(), nullable=True))
    op.create_index(op.f('ix_messages_app_class'), 'messages', ['app_class'], unique=False)
    op.create_index(op.f('ix_messages_prompt_origin'), 'messages', ['prompt_origin'], unique=False)

    op.add_column('tasks', sa.Column('app_class', sa.Text(), nullable=True))
    op.add_column('tasks', sa.Column('app_name', sa.Text(), nullable=True))
    op.add_column('tasks', sa.Column('conversation_type', sa.Text(), nullable=True))
    op.add_column(
        'tasks',
        sa.Column(
            'is_cowork', sa.Boolean(), server_default=sa.text('false'), nullable=False
        ),
    )
    op.create_index(op.f('ix_tasks_app_class'), 'tasks', ['app_class'], unique=False)
    op.create_index(op.f('ix_tasks_app_name'), 'tasks', ['app_name'], unique=False)
    op.create_index(
        op.f('ix_tasks_conversation_type'), 'tasks', ['conversation_type'], unique=False
    )
    op.create_index(op.f('ix_tasks_is_cowork'), 'tasks', ['is_cowork'], unique=False)

    bind = op.get_bind()
    _backfill_messages(bind)
    _backfill_tasks(bind)
    _rename_watermarks(bind, _OLD_WATERMARK_PREFIX, _NEW_WATERMARK_PREFIX)


def downgrade() -> None:
    # The watermarks are renamed back first: the collector this schema belongs
    # to reads the old prefix, and a downgrade that left them renamed would
    # leave every user looking unseen.
    _rename_watermarks(op.get_bind(), _NEW_WATERMARK_PREFIX, _OLD_WATERMARK_PREFIX)

    op.drop_index(op.f('ix_tasks_is_cowork'), table_name='tasks')
    op.drop_index(op.f('ix_tasks_conversation_type'), table_name='tasks')
    op.drop_index(op.f('ix_tasks_app_name'), table_name='tasks')
    op.drop_index(op.f('ix_tasks_app_class'), table_name='tasks')
    op.drop_column('tasks', 'is_cowork')
    op.drop_column('tasks', 'conversation_type')
    op.drop_column('tasks', 'app_name')
    op.drop_column('tasks', 'app_class')

    op.drop_index(op.f('ix_messages_prompt_origin'), table_name='messages')
    op.drop_index(op.f('ix_messages_app_class'), table_name='messages')
    op.drop_column('messages', 'prompt_origin')
    op.drop_column('messages', 'conversation_type')
    op.drop_column('messages', 'app_class')
