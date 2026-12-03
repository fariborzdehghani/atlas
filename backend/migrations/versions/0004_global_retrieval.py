"""Use application settings for all knowledge bases."""
from alembic import op
import sqlalchemy as sa

revision = "0004"
down_revision = "0003"
branch_labels = None
depends_on = None


def upgrade():
    # Existing application settings remain authoritative; KB overrides are retired.
    op.drop_column("knowledge_bases", "retrieval_settings")


def downgrade():
    op.add_column("knowledge_bases", sa.Column(
        "retrieval_settings", sa.JSON(), nullable=False, server_default="{}"
    ))
