"""Cover the Where it's used language rows without scanning the messages heap.

The *Where it's used* language table (:func:`api.surfaces._languages`) reads
``locale`` for every prompt in the selection and groups it per person, joining
messages to conversations on ``conversation_id``. Carrying ``locale`` beside
the join key lets that side of the plan be satisfied from the index alone,
rather than visiting the heap for a column that sits next to prompt text.

The eligibility predicate in migration 0026 is deliberately not reused, for the
same reason 0027 does not reuse it: this table counts empty and system prompts
too, and reports them as *Not recorded*. ``locale`` itself is read through
``lower(trim(...))``, which is a grouping expression rather than a lookup, so
the bare column in the index is what that grouping needs.

This is a normal transactional CREATE INDEX, like 0026 and 0027. On a large
deployment pre-run migrations before API startup; building an index holds
writes until its transaction finishes. No deployment is part of this change,
and no speed measurement has been taken for this index.

Revision ID: 0029
Revises: 0028
"""
from __future__ import annotations
from collections.abc import Sequence
from alembic import op

revision: str = '0029'
down_revision: str | None = '0028'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None
INDEX = 'ix_messages_locale_cover'
PREDICATE = "kind = 'prompt'"


def upgrade() -> None:
    op.execute(f"CREATE INDEX {INDEX} ON messages (conversation_id, locale) WHERE {PREDICATE}")


def downgrade() -> None:
    op.execute(f"DROP INDEX {INDEX}")
