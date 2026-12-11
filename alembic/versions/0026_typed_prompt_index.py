"""index the typed-prompt test the coverage line asks 631,132 times

The *awaiting analysis* figure on the coverage line has to decide, for every
conversation, whether anybody actually typed a prompt into it — a schedule
running itself is not work anybody is waiting on a score for. It asks that as
an ``EXISTS`` against ``messages``, and because the question sits under an
``OR`` beside the schedule-setup test, PostgreSQL cannot fold it into a single
join: it runs the subquery once per conversation.

Measured on the 25,000-person load test (issue #93), 637,607 conversations and
3,825,234 messages:

* ``EXPLAIN (ANALYZE, BUFFERS)`` showed ``SubPlan 1`` executed 631,132 times
  against ``messages_pkey``, reading 430,812 pages from disk — 6.30 s for one
  count, and the count is asked up to three times in one request.
* With this index the same plan becomes an index-only probe and the count takes
  3.16 s. The Patterns page went from 7.32 s to 6.21 s, *Your coaching* from
  5.80 s + 7.33 s across its two slow requests to 3.35 s + 5.82 s.

It is partial and it carries no payload, so it is 51 MB beside the 2,636 MB
the ``messages`` table itself takes: it indexes only the rows that satisfy the
test, which is what makes the probe index-only. The predicate is written to
match :data:`api.metrics.HAS_TYPED_PROMPT` exactly — if that condition ever
changes, this stops being used and the page quietly slows down again rather
than breaking, so the two are noted on each other.

Raw SQL rather than ``op.create_index``: Alembic's dialect keyword for a
partial index is per-dialect, and this predicate is valid as written on both
PostgreSQL and SQLite.

**Operationally, on a tenant that already holds millions of messages.** This
is a plain ``CREATE INDEX``, not ``CONCURRENTLY``: it takes a lock that holds
writes to ``messages`` off for as long as the build takes, and the API
container runs migrations at startup (``RUN_MIGRATIONS_ON_STARTUP``), so on a
redeploy the collector may still be inserting against the previous image while
that lock is held. ``CONCURRENTLY`` is not the answer — it cannot run inside
the single transaction ``alembic/env.py`` wraps every upgrade in, and this
index has to be all-or-nothing with the rest of the revision. Do what 0013 and
0014 ask for on a large tenant: pre-run ``alembic upgrade head`` against the
database before starting the API, rather than discovering the wait as startup
time. On the 2,636 MB ``messages`` table measured above — 3,825,234 rows —
building it took **4.2 seconds**, so this is a caution rather than an outage.

Revision ID: 0026
Revises: 0025
Create Date: 2026-11-22 17:05:00.000000
"""
from __future__ import annotations

from collections.abc import Sequence

from alembic import op

revision: str = '0026'
down_revision: str | None = '0025'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

INDEX = "ix_messages_typed_prompt"

# Kept character for character beside ``api.metrics.HAS_TYPED_PROMPT``. A
# planner only uses a partial index when it can prove the query's condition
# implies the index's, and it does that by matching the expressions rather than
# by understanding them.
PREDICATE = (
    "kind = 'prompt' AND text IS NOT NULL AND text <> '' "
    "AND coalesce(prompt_origin, 'typed') <> 'system'"
)


def upgrade() -> None:
    op.execute(f"CREATE INDEX {INDEX} ON messages (conversation_id) WHERE {PREDICATE}")


def downgrade() -> None:
    op.execute(f"DROP INDEX {INDEX}")
