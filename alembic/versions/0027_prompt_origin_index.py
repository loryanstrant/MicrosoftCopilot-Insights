"""Cover Usage's prompt-origin counts without scanning message text.

Measured on an isolated 25,000-person synthetic dataset: 635,802 conversations,
3,811,824 messages. The actual Usage prompt-origin query scanned the entire
messages heap; a prompt-only index covers its conversation join and origin
without carrying text or responses. The eligibility predicate in migration
0026 is deliberately not reused: Usage counts empty and system prompts too.

This is a normal transactional CREATE INDEX, like 0026. On a large deployment
pre-run migrations before API startup; building an index holds writes until
its transaction finishes. No deployment is part of this change.

Revision ID: 0027
Revises: 0026
"""
from __future__ import annotations
from collections.abc import Sequence
from alembic import op

revision: str = '0027'
down_revision: str | None = '0026'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None
INDEX = 'ix_messages_prompt_origin_cover'
PREDICATE = "kind = 'prompt'"


def upgrade() -> None:
    op.execute(f"CREATE INDEX {INDEX} ON messages (conversation_id, prompt_origin) WHERE {PREDICATE}")


def downgrade() -> None:
    op.execute(f"DROP INDEX {INDEX}")
