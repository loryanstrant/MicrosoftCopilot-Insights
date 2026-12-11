"""Frustration and corrective-instruction findings, per prompt.

Independent of ``conversation_analysis`` and ``message_analysis`` on purpose:
the Brief writer replaces its own rows, so a finding kept beside them would be
deleted by a re-run that knows nothing about it
(``docs/specs/frustrated-prompts.md``).

Revision ID: 0032
Revises: 0031
"""
from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

revision = "0032"
down_revision = "0031"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "prompt_frustration",
        sa.Column("conversation_id", sa.Text(), nullable=False),
        sa.Column("message_id", sa.Text(), nullable=False),
        sa.Column("status", sa.Text(), server_default="ok", nullable=False),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("frustration", sa.Text(), nullable=True),
        sa.Column("correction", sa.Text(), nullable=True),
        sa.Column("input_hash", sa.Text(), nullable=True),
        sa.Column("classifier_version", sa.Text(), nullable=True),
        sa.Column("model", sa.Text(), nullable=True),
        sa.Column(
            "analysed_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "evidence",
            postgresql.JSONB(astext_type=sa.Text()).with_variant(sa.JSON(), "sqlite"),
            nullable=True,
        ),
        sa.Column("language", sa.Text(), nullable=True),
        sa.Column("language_basis", sa.Text(), nullable=True),
        # The context watermark: the newest ``messages.ingested_at`` and the row
        # count over this conversation's messages up to and including the
        # target. A finding whose stored pair no longer matches the live one is
        # about an exchange that has since changed, and reads as pending rather
        # than as a current answer (``worker.frustration.current_condition``).
        sa.Column("context_updated_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("context_message_count", sa.Integer(), nullable=True),
        sa.PrimaryKeyConstraint("conversation_id", "message_id"),
    )
    op.create_index(
        op.f("ix_prompt_frustration_status"), "prompt_frustration", ["status"], unique=False
    )
    op.create_index(
        op.f("ix_prompt_frustration_frustration"),
        "prompt_frustration",
        ["frustration"],
        unique=False,
    )
    op.create_index(
        op.f("ix_prompt_frustration_correction"),
        "prompt_frustration",
        ["correction"],
        unique=False,
    )
    op.create_index(
        op.f("ix_prompt_frustration_language"),
        "prompt_frustration",
        ["language"],
        unique=False,
    )
    # Not created here: a composite index on ``messages (conversation_id,
    # created_at)``, which is what the freshness predicate reads a prefix with.
    # ``messages`` belongs to the collector and its model declares no such
    # index, so adding one from this migration would leave the schema and the
    # ORM disagreeing. Worth measuring on a loaded tenant and adding in one
    # change that does both.


def downgrade():
    op.drop_index(op.f("ix_prompt_frustration_language"), table_name="prompt_frustration")
    op.drop_index(op.f("ix_prompt_frustration_correction"), table_name="prompt_frustration")
    op.drop_index(op.f("ix_prompt_frustration_frustration"), table_name="prompt_frustration")
    op.drop_index(op.f("ix_prompt_frustration_status"), table_name="prompt_frustration")
    op.drop_table("prompt_frustration")
