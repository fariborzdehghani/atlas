"""Knowledge folders, sync sources and per-library retrieval settings."""
from alembic import op
import sqlalchemy as sa

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("knowledge_bases", sa.Column("retrieval_settings", sa.JSON(), nullable=False, server_default="{}"))
    op.add_column("documents", sa.Column("folder_path", sa.String(1000), nullable=False, server_default=""))
    op.create_index("ix_documents_folder_path", "documents", ["folder_path"])
    op.create_table("knowledge_folders",
        sa.Column("id", sa.String(32), primary_key=True),
        sa.Column("kb_id", sa.String(32), sa.ForeignKey("knowledge_bases.id"), nullable=False),
        sa.Column("path", sa.String(1000), nullable=False),
        sa.UniqueConstraint("kb_id", "path"))
    op.create_index("ix_knowledge_folders_kb_id", "knowledge_folders", ["kb_id"])
    op.create_table("folder_syncs",
        sa.Column("id", sa.String(32), primary_key=True),
        sa.Column("kb_id", sa.String(32), sa.ForeignKey("knowledge_bases.id"), nullable=False),
        sa.Column("source_path", sa.String(1000), nullable=False),
        sa.Column("folder_path", sa.String(1000), nullable=False),
        sa.Column("interval_minutes", sa.Integer(), nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False),
        sa.Column("last_run", sa.DateTime(timezone=True)),
        sa.Column("result", sa.JSON(), nullable=False))
    op.create_index("ix_folder_syncs_kb_id", "folder_syncs", ["kb_id"])


def downgrade():
    op.drop_table("folder_syncs")
    op.drop_table("knowledge_folders")
    op.drop_index("ix_documents_folder_path", "documents")
    op.drop_column("documents", "folder_path")
    op.drop_column("knowledge_bases", "retrieval_settings")
