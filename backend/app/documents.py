"""Document serialization and atomic upload replacement shared by HTTP and sync."""
import hashlib
import logging
import re
from pathlib import Path
from fastapi import HTTPException
from sqlalchemy import select
from .config import settings
from .db import Document, Job, uid
from .knowledge import ensure_folders, folder_path

UPLOAD_EXTENSIONS = frozenset({
    ".pdf", ".doc", ".docx", ".md", ".txt", ".csv", ".png", ".jpg", ".jpeg", ".webp"
})


def doc_json(d):
    return {
        **{
            k: getattr(d, k)
            for k in [
                "id",
                "kb_id",
                "title",
                "filename",
                "folder_path",
                "status",
                "error",
                "site",
                "domain",
                "category",
                "equipment",
                "applicability",
                "created_at",
            ]
        },
        "chunk_count": d.attributes.get("chunk_count", 0),
        "catalog_only": bool(d.attributes.get("catalog_only")),
        "kind": "table"
        if "table" in d.attributes
        else "figure"
        if d.attributes.get("figure")
        else "document",
    }


async def store_upload(
    file, kb, db, title, site, domain, category, equipment, applicability,
    folder="", sync=False,
):
    folder = folder_path(folder)
    suffix = Path(file.filename or "").suffix.lower()
    if suffix not in UPLOAD_EXTENSIONS:
        raise HTTPException(422, "قالب‌های مجاز PDF، Word، Markdown، متن، CSV و تصویر هستند.")
    if domain not in {"technical", "nontechnical"} or applicability not in {
        "unknown",
        "site-specific",
        "company-wide",
    }:
        raise HTTPException(422, "دامنه یا کاربرد سند معتبر نیست.")
    if applicability == "site-specific" and not site.strip():
        raise HTTPException(422, "سایت سند را مشخص کنید.")
    if site and not re.fullmatch(r"S\d{1,3}", site.upper()):
        raise HTTPException(422, "سایت را مانند S1 یا S2 وارد کنید.")
    from .domain.gateway.routing import canonical_tag

    tags = [canonical_tag(t.strip()) for t in re.split("[,،]", equipment) if t.strip()]
    if None in tags:
        raise HTTPException(422, "شناسه تجهیز معتبر نیست.")
    ident = uid()
    directory = settings.data_dir / "uploads"
    directory.mkdir(exist_ok=True)
    path = directory / (ident + suffix)
    size = 0
    digest = hashlib.sha256()
    try:
        with path.open("wb") as f:
            while data := await file.read(1024 * 1024):
                size += len(data)
                if size > settings.max_upload_mb * 1024 * 1024:
                    raise HTTPException(413, "حجم فایل بیشتر از حد مجاز است.")
                f.write(data)
                digest.update(data)
        if not size:
            raise HTTPException(422, "فایل خالی است.")
        if suffix in {".png", ".jpg", ".jpeg", ".webp"}:
            from PIL import Image

            with Image.open(path) as im:
                im.verify()
        filename = Path((file.filename or "document").replace("\\", "/")).name[:500]
        existing = list(db.scalars(select(Document).where(
            Document.kb_id == kb.id, Document.folder_path == folder,
            Document.filename == filename))) if sync else []
        if len(existing) > 1:
            raise HTTPException(409, "بیش از یک سند با این نام وجود دارد؛ ابتدا نام‌های تکراری را اصلاح کنید.")
        previous = existing[0] if existing else None
        if previous and previous.attributes.get("sha256") == digest.hexdigest():
            path.unlink(missing_ok=True)
            return {**doc_json(previous), "sync_status": "unchanged"}
        if previous and previous.status in {"queued", "processing"}:
            raise HTTPException(409, "نسخه قبلی این فایل در صف پردازش است؛ پس از پایان دوباره همگام کنید.")
        ensure_folders(db, kb.id, folder)
        row = previous or Document(
            id=ident,
            kb_id=kb.id,
            title=(title.strip() or file.filename or "سند")[:500],
            filename=filename,
            folder_path=folder,
            path=str(path.resolve()),
            site=site.upper().strip(),
            domain=domain,
            category=category[:80],
            equipment=tags,
            applicability=applicability,
        )
        old_path = Path(previous.path) if previous else None
        row.path = str(path.resolve())
        row.status = "queued"
        row.error = ""
        row.attributes = {**(row.attributes or {}), "sha256": digest.hexdigest()}
        db.add(row)
        db.flush()
        db.add(Job(document_id=row.id))
        db.commit()
        if old_path and old_path.is_relative_to((settings.data_dir / "uploads").resolve()):
            try:
                old_path.unlink(missing_ok=True)
            except OSError:
                logging.warning("Could not remove a superseded uploaded file: %s", previous.id)
        return {**doc_json(row), "sync_status": "updated" if previous else "created"}
    except Exception:
        path.unlink(missing_ok=True)
        raise
