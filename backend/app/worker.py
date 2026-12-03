"""Optional one-shot maintenance command; exits when current work is finished."""
import asyncio

from .database_guard import require_dedicated_database
from .db import DB
from .folder_sync import sync_one
from .ingestion import process_one
from .v5_registration import auto_register


async def main():
    with DB() as db:
        require_dedicated_database(db.connection())
    auto_register()
    seen = set()
    while await sync_one(seen=seen):
        pass
    while await process_one():
        pass


if __name__ == "__main__":
    asyncio.run(main())
