"""Record embedding input counts for each import job."""

from alembic import op
import sqlalchemy as sa

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("jobs", sa.Column("embedding_usage", sa.JSON(), nullable=True))


def downgrade():
    op.drop_column("jobs", "embedding_usage")
