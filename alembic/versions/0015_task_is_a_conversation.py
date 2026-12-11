"""rename task to conversation

Collection used to read the Cowork app class alone, so a row in ``tasks`` could
only ever be a Cowork task and the table was named after it. 0014 widened
collection to every Copilot app, and the name stopped being true: a row in that
table is now a conversation in Word, Outlook, BizChat or anywhere else Copilot
runs, and only the ones with ``is_cowork`` set are Cowork tasks.

So the schema is renamed to say what it holds. Eight tables, thirteen columns
and twenty-one indexes, and nothing else: no data is read, no row is written and
no column changes type. On PostgreSQL every statement here is a catalogue
update, so this is fast on a table of any size — unlike 0013 and 0014, which had
to walk every row.

The names that deliberately do NOT change, because "task" is the right word for
them:

* ``conversation_analysis.task_type`` and ``use_cases.task_type`` — the kind of
  WORK ("research", "drafting"), not the kind of conversation. Renaming it would
  also collide with ``conversation_type``, which is Graph's own field and is
  already on this table.
* ``cowork_usage_reports.total_tasks`` / ``scheduled_tasks`` /
  ``user_initiated_tasks`` — Microsoft's column names in the admin-centre Cowork
  usage export, kept as the export spells them.

Index names are renamed because they are load-bearing, not cosmetic: SQLAlchemy
derives ``ix_<table>_<column>`` from the model, so an index left under its old
name is an index the next ``alembic revision --autogenerate`` proposes dropping
and rebuilding. ``ALTER INDEX ... RENAME`` is a catalogue update and does not
touch the index itself.

Primary-key constraints are left alone on purpose. PostgreSQL named them
``tasks_pkey``, ``task_audit_pkey`` and so on when the tables were created, and
those names appear nowhere in the model — SQLAlchemy does not generate a name
for an unnamed primary key, so autogenerate never compares them and nothing
breaks by leaving them. Renaming a constraint is also the one operation in this
file that would need a different spelling per dialect.

Revision ID: 0015
Revises: 0014
Create Date: 2026-11-19 14:00:00
"""
from __future__ import annotations

from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa

revision: str = '0015'
down_revision: str | None = '0014'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# (old, new). Order is irrelevant: there are no foreign keys in this schema.
_TABLES: tuple[tuple[str, str], ...] = (
    ('tasks', 'conversations'),
    ('task_audit', 'conversation_audit'),
    ('task_tools', 'conversation_tools'),
    ('task_files', 'conversation_files'),
    ('task_approvals', 'conversation_approvals'),
    ('task_insights', 'conversation_insights'),
    ('task_analysis', 'conversation_analysis'),
    ('task_costs', 'conversation_costs'),
)

# (table, old column, new column), using each table's NEW name — the columns are
# renamed after the tables are.
_COLUMNS: tuple[tuple[str, str, str], ...] = (
    ('conversations', 'task_id', 'conversation_id'),
    ('conversations', 'task_date', 'conversation_date'),
    ('messages', 'task_id', 'conversation_id'),
    ('audit_records', 'task_id', 'conversation_id'),
    ('findings', 'task_id', 'conversation_id'),
    ('conversation_audit', 'task_id', 'conversation_id'),
    ('conversation_tools', 'task_id', 'conversation_id'),
    ('conversation_files', 'task_id', 'conversation_id'),
    ('conversation_approvals', 'task_id', 'conversation_id'),
    ('conversation_insights', 'task_id', 'conversation_id'),
    ('conversation_analysis', 'task_id', 'conversation_id'),
    ('conversation_costs', 'task_id', 'conversation_id'),
    ('schedules', 'setup_task_id', 'setup_conversation_id'),
)

# (old, new). Every index whose name embeds a renamed table or a renamed column.
# ``ix_conversation_analysis_task_type`` is in the list because its TABLE was
# renamed; its column keeps the word task, and so does the tail of its name.
_INDEXES: tuple[tuple[str, str], ...] = (
    ('ix_tasks_app_class', 'ix_conversations_app_class'),
    ('ix_tasks_app_name', 'ix_conversations_app_name'),
    ('ix_tasks_conversation_type', 'ix_conversations_conversation_type'),
    ('ix_tasks_is_cowork', 'ix_conversations_is_cowork'),
    ('ix_tasks_started_at', 'ix_conversations_started_at'),
    ('ix_tasks_task_date', 'ix_conversations_conversation_date'),
    ('ix_tasks_user_id', 'ix_conversations_user_id'),
    ('ix_audit_records_task_id', 'ix_audit_records_conversation_id'),
    ('ix_task_audit_primary_model', 'ix_conversation_audit_primary_model'),
    ('ix_task_tools_tool_group', 'ix_conversation_tools_tool_group'),
    ('ix_task_insights_excluded', 'ix_conversation_insights_excluded'),
    ('ix_task_insights_fingerprint', 'ix_conversation_insights_fingerprint'),
    ('ix_task_insights_kind', 'ix_conversation_insights_kind'),
    ('ix_task_insights_schedule_id', 'ix_conversation_insights_schedule_id'),
    ('ix_task_analysis_business_function', 'ix_conversation_analysis_business_function'),
    ('ix_task_analysis_outcome', 'ix_conversation_analysis_outcome'),
    ('ix_task_analysis_schedule_id', 'ix_conversation_analysis_schedule_id'),
    ('ix_task_analysis_status', 'ix_conversation_analysis_status'),
    ('ix_task_analysis_task_type', 'ix_conversation_analysis_task_type'),
    ('ix_task_analysis_use_case', 'ix_conversation_analysis_use_case'),
    ('ix_task_costs_user_id', 'ix_conversation_costs_user_id'),
)


def _rename_indexes(pairs: Sequence[tuple[str, str]]) -> None:
    """Rename each index, then prove none of the old names survived.

    ``IF EXISTS`` keeps a re-run and a partially-applied database harmless, but
    on its own it would also swallow a name misspelled in ``_INDEXES`` — leaving
    a stale index behind silently, which is the failure this rename exists to
    prevent. So the renames are followed by a check of the catalogue.

    PostgreSQL only. SQLite has no ``ALTER INDEX``, and nothing runs Alembic
    against SQLite here: the tests build their schema from the models with
    ``Base.metadata.create_all``, which names the indexes correctly from the
    start.
    """
    bind = op.get_bind()
    if bind.dialect.name != 'postgresql':
        return
    for old, new in pairs:
        op.execute(f'ALTER INDEX IF EXISTS "{old}" RENAME TO "{new}"')
    left = bind.execute(
        sa.text(
            "SELECT indexname FROM pg_indexes"
            " WHERE schemaname = current_schema()"
            "   AND indexname = ANY(:names)"
        ),
        {'names': [old for old, _ in pairs]},
    ).scalars().all()
    if left:
        raise RuntimeError(
            'these indexes were not renamed, so the name in the migration does '
            f'not match the name in the database: {sorted(left)}'
        )


def upgrade() -> None:
    for old, new in _TABLES:
        op.rename_table(old, new)
    for table, old, new in _COLUMNS:
        op.alter_column(table, old, new_column_name=new)
    _rename_indexes(_INDEXES)


def downgrade() -> None:
    # Indexes first, so their names still match the tables they are being named
    # after at every point in between.
    _rename_indexes([(new, old) for old, new in _INDEXES])
    for table, old, new in _COLUMNS:
        op.alter_column(table, new, new_column_name=old)
    for old, new in _TABLES:
        op.rename_table(new, old)
