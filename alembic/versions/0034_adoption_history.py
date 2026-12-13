"""Daily complete licence observations. Never backdate the current roster."""
import sqlalchemy as sa
from alembic import op

revision = "0034_adoption_history"
down_revision = "0033"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "license_snapshots",
        sa.Column("recorded_date", sa.Date(), primary_key=True),
        sa.Column("tenant_id", sa.Text(), primary_key=True),
        sa.Column("captured_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_table(
        "license_assignments",
        sa.Column("recorded_date", sa.Date(), primary_key=True),
        sa.Column("tenant_id", sa.Text(), primary_key=True),
        sa.Column("user_id", sa.Text(), primary_key=True),
        sa.Column("department", sa.Text()),
    )


def downgrade():
    op.drop_table("license_assignments")
    op.drop_table("license_snapshots")
