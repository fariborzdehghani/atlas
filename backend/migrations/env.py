from alembic import context
from app.db import Base, engine
from app.database_guard import require_dedicated_database

config = context.config
if context.is_offline_mode():
    context.configure(
        url=str(engine.url), target_metadata=Base.metadata, literal_binds=True
    )
    with context.begin_transaction():
        context.run_migrations()
else:
    with engine.connect() as connection:
        require_dedicated_database(connection)
        # Inspection starts a read transaction; Alembic must own the DDL
        # transaction so PostgreSQL commits the migration before disconnecting.
        connection.rollback()
        context.configure(connection=connection, target_metadata=Base.metadata)
        with context.begin_transaction():
            context.run_migrations()
