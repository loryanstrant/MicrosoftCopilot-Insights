"""Versioned business targets and evidence."""
from alembic import op
import sqlalchemy as sa

revision = "0035_outcome_targets"
down_revision = '0034_adoption_history'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "outcome_target_revisions",
        sa.Column("workspace", sa.String(64), primary_key=True),
        sa.Column("target_id", sa.String(36), primary_key=True),
        sa.Column("revision", sa.Integer(), primary_key=True),
        sa.Column("document", sa.JSON(), nullable=False),
        sa.Column("recorded_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )


def downgrade() -> None:
    op.drop_table("outcome_target_revisions")
