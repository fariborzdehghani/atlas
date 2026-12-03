"""Periodic incremental sync; never delete indexed documents on source deletion."""
from datetime import timezone
from fastapi import UploadFile
from sqlalchemy import select
from .db import DB, FolderSync, KnowledgeBase, Document, now
from .knowledge_api import source_directory
from .documents import UPLOAD_EXTENSIONS, store_upload


async def sync_one(seen=None):
    with DB() as db:
        current = now()
        source = next((s for s in db.scalars(select(FolderSync).where(FolderSync.enabled.is_(True)))
            if (seen is None or s.id not in seen) and (s.last_run is None or
                (current - s.last_run.replace(tzinfo=timezone.utc)).total_seconds() >= s.interval_minutes * 60)), None)
        if not source:
            return False
        if seen is not None:
            seen.add(source.id)
        source.last_run = current
        db.commit()
        counts = {"created": 0, "updated": 0, "unchanged": 0, "skipped": 0, "errors": []}
        try:
            root = source_directory(source.source_path)
            kb = db.get(KnowledgeBase, source.kb_id)
            processed = 0
            # Do not follow directory symlinks or permit file symlinks outside this source.
            for path in root.rglob("*"):
                if not path.is_file() or path.suffix.lower() not in UPLOAD_EXTENSIONS:
                    continue
                if not path.resolve().is_relative_to(root) or path.is_symlink():
                    counts["skipped"] += 1
                    continue
                processed += 1
                if processed > 2000:
                    counts["errors"].append("حداکثر ۲۰۰۰ فایل در هر اتصال مجاز است.")
                    break
                relative = path.relative_to(root)
                folder = "/".join(p for p in (source.folder_path, relative.parent.as_posix()) if p and p != ".")
                try:
                    with path.open("rb") as handle:
                        result = await store_upload(UploadFile(handle, filename=path.name), kb, db,
                            "", "", "technical", "general", "", "unknown", folder, True)
                    doc = db.get(Document, result["id"])
                    doc.attributes = {**doc.attributes, "sync_source_id": source.id}
                    db.commit()
                    counts[result["sync_status"]] += 1
                except Exception as exc:
                    db.rollback()
                    if len(counts["errors"]) < 20:
                        counts["errors"].append(f"{relative}: {getattr(exc, 'detail', 'خطا در خواندن فایل')}")
            source.result = counts
        except Exception:
            db.rollback()
            source.result = {**counts, "errors": ["پوشه مبدأ در دسترس نیست. مسیر و مجوز خواندن را بررسی کنید."]}
        db.commit()
    return True
