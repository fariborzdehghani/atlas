"""Refuse a shared application schema before bootstrap or migrations write."""
from sqlalchemy import inspect


def require_dedicated_database(connection):
    from .db import Base

    existing = set(inspect(connection).get_table_names())
    allowed = set(Base.metadata.tables) | {"alembic_version"}
    if existing - allowed:
        raise RuntimeError(
            "RAG_DATABASE_URL must point to a dedicated Atlas database; "
            "unrelated application tables were found. No migration/bootstrap was run."
        )
