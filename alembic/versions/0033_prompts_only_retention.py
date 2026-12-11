"""Prompts-only retention: mark the old judgements, loosen the zeros, guard the table.

Three things, in this order, and nothing is deleted by any of them
(``docs/specs/prompts-only-retention.md``):

1. ``conversation_analysis.legacy_basis`` arrives and **every row already in the
   table is marked** ``response_visible``. Every stored judgement was made while
   Copilot's reply was shown to the judge, so every one of them cites evidence
   this product no longer holds. The marker is what lets the Brief writer skip
   them instead of re-judging a whole tenant's history the first time the worker
   runs — the model bill for that is the tenant's, and nobody asked for it.
   Written here rather than by the cleanup on purpose: the deploy comes first
   and the cleanup needs a separate human go-ahead, so between the two the
   marker has to already be in place.

2. The columns that held a figure read from Copilot's reply stop being
   ``NOT NULL``. The code writes NULL into them now, because *unavailable* is
   what is true; without this the first write after the deploy fails.

3. ``messages`` gets ``CHECK (kind = 'prompt')`` — the last line of defence
   under the ingest filter and the write guard.

On PostgreSQL that constraint is added ``NOT VALID``: it is enforced on every
row written from now on, and the reply rows already in the table are left where
they are rather than failing this migration. Validating it is the cleanup's
reported last step, once those rows are gone.

On SQLite there is no ``NOT VALID``, and adding a ``CHECK`` means rebuilding the
table and copying every row through it. So this refuses to run while a reply row
is still there, loudly and with a count, instead of half-copying the table: run
the cleanup first on SQLite. (Production is PostgreSQL; SQLite is development
and the test suite, where the rows are seeded prompt-only to begin with.)

That refusal is checked **before step 1**, not at step 3 where it reads: a
migration that is going to refuse must do so before its first DDL statement, or
a refused upgrade leaves the marker column and its index behind.

Revision ID: 0033
Revises: 0032
"""
from alembic import op
import sqlalchemy as sa

revision = "0033"
down_revision = "0032"
branch_labels = None
depends_on = None

#: The constraint, named once so the cleanup's ``VALIDATE CONSTRAINT`` and the
#: ORM's own ``CheckConstraint`` cannot drift from what is actually created.
CHECK_NAME = "ck_messages_prompt_only"
CHECK_SQL = "kind = 'prompt'"

#: What :data:`worker.analysis.LEGACY_BASIS` holds. Repeated as a literal rather
#: than imported: a migration has to keep saying what it said when it ran, and
#: importing from the application would let a later rename rewrite history.
LEGACY_BASIS = "response_visible"

#: NOT NULL constraints to loosen, as (table, column, type). Each held a figure
#: measured from Copilot's replies; see the table-by-table list in the spec.
NULLABLE = [
    # How many messages came back and how many of those said nothing.
    ("conversations", "response_count", sa.Integer()),
    ("conversations", "empty_response_count", sa.Integer()),
    # Whether a task waited on an approval, and whether it came back empty.
    ("conversation_insights", "waited_for_approval", sa.Boolean()),
    ("conversation_insights", "empty_result", sa.Boolean()),
    # The same two figures summed over a schedule's runs.
    ("schedules", "empty_runs", sa.Integer()),
    ("schedules", "active_seconds", sa.Integer()),
]


def upgrade():
    bind = op.get_bind()
    sqlite = bind.dialect.name == "sqlite"

    # 0. On SQLite, refuse before touching anything. This check used to sit
    # down with step 3, where it belongs logically — and that was a defect: by
    # then the marker column and its index had already been created, so a
    # refused upgrade left half of itself behind for anyone looking at that
    # connection. A migration that is going to refuse has to refuse before its
    # first DDL statement, not after two of them.
    if sqlite:
        replies = bind.execute(
            sa.text("SELECT count(*) FROM messages WHERE kind <> :kind").bindparams(kind="prompt")
        ).scalar_one()
        if replies:
            raise RuntimeError(
                f"{replies} rows in messages are not prompts, and SQLite cannot add a "
                f"CHECK constraint without copying every row through it. Run "
                f"scripts/cleanup_responses.py (dry run first) and then this migration. "
                f"On PostgreSQL the constraint is added NOT VALID and this does not arise."
            )

    # 1. The marker, and every existing row marked.
    op.add_column("conversation_analysis", sa.Column("legacy_basis", sa.Text(), nullable=True))
    op.create_index(
        op.f("ix_conversation_analysis_legacy_basis"),
        "conversation_analysis",
        ["legacy_basis"],
        unique=False,
    )
    # Every row, not a filtered subset: the column was added one statement ago,
    # so every row in the table predates prompts-only by construction. A
    # ``WHERE`` here would be a claim about which ones, and there is nothing to
    # read it from.
    op.execute(
        sa.text("UPDATE conversation_analysis SET legacy_basis = :basis").bindparams(
            basis=LEGACY_BASIS
        )
    )

    # 2. The zeros that are no longer true become nullable.
    for table, column, type_ in NULLABLE:
        with op.batch_alter_table(table) as batch:
            batch.alter_column(column, existing_type=type_, nullable=True)

    # 3. The constraint. The reply rows were counted in step 0, before any of
    # the above ran, so there is nothing left to check here.
    if sqlite:
        with op.batch_alter_table("messages") as batch:
            batch.create_check_constraint(CHECK_NAME, CHECK_SQL)
    else:
        # NOT VALID: enforced on every write from here on, and the rows already
        # there are the cleanup's business, not this migration's.
        op.execute(
            sa.text(
                f"ALTER TABLE messages ADD CONSTRAINT {CHECK_NAME} "
                f"CHECK ({CHECK_SQL}) NOT VALID"
            )
        )


def downgrade():
    bind = op.get_bind()
    if bind.dialect.name == "sqlite":
        with op.batch_alter_table("messages") as batch:
            batch.drop_constraint(CHECK_NAME, type_="check")
    else:
        op.execute(sa.text(f"ALTER TABLE messages DROP CONSTRAINT {CHECK_NAME}"))

    # Back to NOT NULL. The rows written while this migration was applied hold
    # NULL in these columns, so they are filled with 0 first — which is the
    # fabricated zero this whole change exists to stop publishing. That is what
    # a downgrade means here, and it is why rolling back is a rollback of the
    # product's honesty and not just of its schema: say so in the runbook.
    for table, column, type_ in NULLABLE:
        default = "0" if isinstance(type_, sa.Integer) else "false"
        op.execute(sa.text(f"UPDATE {table} SET {column} = {default} WHERE {column} IS NULL"))
        with op.batch_alter_table(table) as batch:
            batch.alter_column(column, existing_type=type_, nullable=False)

    op.drop_index(op.f("ix_conversation_analysis_legacy_basis"), table_name="conversation_analysis")
    op.drop_column("conversation_analysis", "legacy_basis")
