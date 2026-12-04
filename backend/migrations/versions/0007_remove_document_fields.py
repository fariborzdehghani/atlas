"""Remove user-assigned document classification fields."""

from alembic import op
import sqlalchemy as sa

revision = "0007"
down_revision = "0006"
branch_labels = None
depends_on = None


def upgrade():
    for name in ("site", "domain", "category", "equipment", "applicability"):
        op.drop_column("documents", name)


def downgrade():
    op.add_column("documents", sa.Column("site", sa.String(40), nullable=False, server_default=""))
    op.add_column("documents", sa.Column("domain", sa.String(30), nullable=False, server_default="technical"))
    op.add_column("documents", sa.Column("category", sa.String(80), nullable=False, server_default="general"))
    op.add_column("documents", sa.Column("equipment", sa.JSON(), nullable=False, server_default="[]"))
    op.add_column("documents", sa.Column("applicability", sa.String(30), nullable=False, server_default="unknown"))

    # Imported classifications can be reconstructed from their original catalog.
    documents = sa.table(
        "documents", sa.column("id"), sa.column("attributes", sa.JSON()),
        sa.column("site"), sa.column("domain"), sa.column("category"),
        sa.column("equipment", sa.JSON()), sa.column("applicability"),
    )
    db = op.get_bind()
    update = documents.update().where(documents.c.id == sa.bindparam("document_id"))
    for batch in db.execute(sa.select(documents.c.id, documents.c.attributes)).partitions(500):
        rows = []
        for document_id, attributes in batch:
            entry = attributes.get("catalog_entry") or {}
            company_source = bool(attributes.get("openwebui_file_id"))
            if entry or company_source:
                site = entry.get("site") or ""
                rows.append({
                    "document_id": document_id, "site": site,
                    "domain": entry.get("domain", "nontechnical" if company_source else "technical"),
                    "category": entry.get("category", "general"),
                    "equipment": entry.get("equipment_tags", []),
                    "applicability": entry.get("document_scope") or (
                        "company-wide" if company_source else "site-specific" if site else "unknown"
                    ),
                })
        if rows:
            db.execute(update, rows)
