"""Automatic V5 metadata registration in Atlas's database only.

Shared catalog/registries and Qdrant are read-only. The API invokes this finite
startup task, with a PostgreSQL advisory lock across transactions.
"""
import hashlib
import json
import logging
import threading
from contextlib import contextmanager
from pathlib import Path

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from .config import settings
from .db import AppSetting, Group, KnowledgeBase, User, engine, now
from .external_vectors import configured_manifest, load_manifest

STATE_KEY = "v5-auto-registration"
LOCK_KEY = 0x5A4147524F53
_process_lock = threading.Lock()


def registration_signature():
    paths = [Path(settings.bundle_path).resolve() / "catalog.json",
             Path(settings.qdrant_manifest).resolve()]
    inputs = []
    for path in paths:
        with path.open("rb") as stream:
            inputs.append((str(path), hashlib.file_digest(stream, "sha256").hexdigest()))
    return hashlib.sha256(json.dumps({"inputs": inputs, "library_id": settings.v5_library_id,
                                     "name": settings.v5_library_name, "version": 2}, sort_keys=True).encode()).hexdigest()


@contextmanager
def registration_session(*, wait=False):
    """Serialize catalog imports, including across PostgreSQL API processes."""
    if not _process_lock.acquire(blocking=wait):
        yield None
        return
    try:
        with engine.connect() as connection:
            postgres = connection.dialect.name == "postgresql"
            locked = False
            try:
                if postgres:
                    function = "pg_advisory_lock" if wait else "pg_try_advisory_lock"
                    acquired = connection.execute(text(f"SELECT {function}(:key)"), {"key": LOCK_KEY}).scalar()
                    locked = wait or bool(acquired)
                    connection.commit()
                    if not locked:
                        yield None
                        return
                with Session(bind=connection, expire_on_commit=False) as db:
                    yield db
            finally:
                if postgres and locked:
                    connection.rollback()
                    connection.execute(text("SELECT pg_advisory_unlock(:key)"), {"key": LOCK_KEY})
                    connection.commit()
    finally:
        _process_lock.release()


def auto_register():
    if not settings.v5_auto_register or not settings.bundle_path or not settings.qdrant_manifest:
        return False
    with registration_session() as db:
        return _register(db) if db is not None else False


def _register(db):
    row = db.get(AppSetting, STATE_KEY)
    previous = dict(row.value) if row else {}
    try:
        signature = registration_signature()
        if previous.get("signature") != signature:
            load_manifest.cache_clear()
        manifest = configured_manifest()
        if not manifest or manifest["version"] != 2:
            raise ValueError("Automatic registration requires a version-2 Qdrant mapping")
        administrator = db.scalar(select(User).where(User.role == "admin", User.active.is_(True))
                                  .order_by(User.created_at, User.id).limit(1))
        if not administrator:
            return False  # API bootstrap may still be starting; try again later.
        requested_id = settings.v5_library_id or previous.get("library_id")
        kb = db.get(KnowledgeBase, requested_id) if requested_id else None
        if settings.v5_library_id and not kb:
            raise ValueError("RAG_V5_LIBRARY_ID does not identify an existing Atlas library")
        if (previous.get("status") == "ready" and previous.get("signature") == signature and kb
                and all(db.get(KnowledgeBase, ident) for ident in previous.get("libraries", {}).values())
                and len(previous.get("libraries", {})) == 3):
            return False
        if not kb:
            kb = KnowledgeBase(name=settings.v5_library_name, groups=[])
            db.add(kb)
            db.flush()
            # Empty KB groups mean all users in this app. Use a new, empty
            # access group so automatic setup never publishes the corpus.
            group = Group(name=(settings.v5_library_name[:70] + " access " + kb.id[:12]),
                          description="Access to the automatically registered V5 library")
            db.add(group)
            db.flush()
            kb.groups = [group.id]
        libraries = {"text": kb}
        previous_libraries = (previous.get("libraries", {})
                              if previous.get("library_id") == kb.id else {})
        for kind, suffix in (("table", "Tables"), ("figure", "Figures")):
            companion = db.get(KnowledgeBase, previous_libraries[kind]) if kind in previous_libraries else None
            if not companion:
                companion = KnowledgeBase(name=settings.v5_library_name[:140] + " - " + suffix,
                                          groups=list(kb.groups), owner_id=kb.owner_id)
                db.add(companion)
                db.flush()
            libraries[kind] = companion
        if kb.name == settings.v5_library_name:
            kb.name = settings.v5_library_name[:140] + " - Text"
        library_ids = {kind: library.id for kind, library in libraries.items()}
        row = row or AppSetting(key=STATE_KEY)
        row.value = {"status": "registering", "library_id": kb.id, "libraries": library_ids, "signature": signature}
        db.add(row)
        db.flush()
        from .modules.registry import bundle_store
        bundle_store.cache_clear()
        from .main import ImportBody, _import_bundle
        result = _import_bundle(ImportBody(kb_id=kb.id, refresh=True), administrator, db, libraries)
        # import_bundle commits the pending receipt with the library/documents;
        # a restart between these commits reuses the recorded library identity.
        row.value = {"status": "ready", "library_id": kb.id, "library_name": kb.name,
                     "libraries": library_ids,
                     "signature": signature, "registered": result["count"],
                     "updated_at": now().isoformat()}
        db.add(row)
        db.commit()
        logging.info("V5 metadata registration ready: library=%s, sources=%s", kb.id, result["count"])
        return True
    except Exception as exc:
        db.rollback()
        detail = str(getattr(exc, "detail", exc))[:1000]
        row = db.get(AppSetting, STATE_KEY) or AppSetting(key=STATE_KEY)
        persisted = dict(row.value) if row.value else previous
        row.value = {**persisted, "status": "error", "error": detail, "updated_at": now().isoformat()}
        db.add(row)
        db.commit()
        logging.exception("Automatic V5 metadata registration failed")
        return False
