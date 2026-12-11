"""Record successful collection spans without inventing historical coverage.

Revision ID: 0028
Revises: 0027
"""
from collections.abc import Sequence

from alembic import op
import sqlalchemy as sa

revision: str = "0028"
down_revision: str | None = "0027"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "collection_coverage",
        sa.Column("user_id", sa.Text(), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("ended_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("user_id", "started_at"),
    )
    # Deliberately no backfill from activity dates or outer watermarks: neither
    # establishes a gap-free successful read of every intervening instant.


def downgrade() -> None:
    op.drop_table("collection_coverage")
