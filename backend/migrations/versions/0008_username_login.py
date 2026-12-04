"""Require usernames and make legacy email addresses optional."""

import re

from alembic import op
import sqlalchemy as sa

revision = "0008"
down_revision = "0007"
branch_labels = None
depends_on = None

users = sa.table("users", sa.column("id"), sa.column("username"), sa.column("email"))
pattern = re.compile(r"[a-z][a-z0-9_.-]{2,49}")


def upgrade():
    db = op.get_bind()
    rows = list(db.execute(sa.select(users).order_by(users.c.id)))
    used = {row.username for row in rows if row.username and pattern.fullmatch(row.username)}
    for row in rows:
        if row.username in used:
            continue
        proposed = (row.username or (row.email or "").split("@", 1)[0]).strip().lower()
        if not pattern.fullmatch(proposed) or proposed in used:
            base = f"user-{row.id}"
            proposed = base
            suffix = 1
            while proposed in used:
                proposed = f"{base}-{suffix}"
                suffix += 1
        db.execute(users.update().where(users.c.id == row.id).values(username=proposed))
        used.add(proposed)
    with op.batch_alter_table("users") as batch:
        batch.alter_column("username", existing_type=sa.String(50), nullable=False)
        batch.alter_column("email", existing_type=sa.String(254), nullable=True)


def downgrade():
    db = op.get_bind()
    for ident in db.scalars(sa.select(users.c.id).where(users.c.email.is_(None))):
        db.execute(users.update().where(users.c.id == ident).values(
            email=f"{ident}@accounts.invalid",
        ))
    with op.batch_alter_table("users") as batch:
        batch.alter_column("email", existing_type=sa.String(254), nullable=False)
        batch.alter_column("username", existing_type=sa.String(50), nullable=True)
