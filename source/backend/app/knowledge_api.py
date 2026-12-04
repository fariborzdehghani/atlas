"""Folder management and non-destructive, incremental directory synchronization."""
from pathlib import Path
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from .auth import current_user, editor, admin, accessible_kb
from .config import settings
from .db import get_db, KnowledgeBase, KnowledgeFolder, FolderSync, Document, Job
from .knowledge import ensure_folders, folder_path

router = APIRouter(prefix="/api/knowledge")


def library(db, user, ident):
    kb = db.get(KnowledgeBase, ident)
    if not kb or not accessible_kb(user, kb):
        raise HTTPException(404, "پایگاه دانش پیدا نشد.")
    return kb


class FolderBody(BaseModel):
    path: str = Field(max_length=1000)


@router.get("/{ident}/folders")
def folders(ident: str, user=Depends(current_user), db=Depends(get_db)):
    library(db, user, ident)
    return list(db.scalars(select(KnowledgeFolder.path).where(KnowledgeFolder.kb_id == ident).order_by(KnowledgeFolder.path)))


@router.post("/{ident}/folders")
def create_folder(ident: str, body: FolderBody, user=Depends(editor), db=Depends(get_db)):
    library(db, user, ident)
    path = ensure_folders(db, ident, body.path)
    db.commit()
    return {"path": path}


class RenameBody(BaseModel):
    path: str
    destination: str


@router.put("/{ident}/folders")
def rename_folder(ident: str, body: RenameBody, user=Depends(editor), db=Depends(get_db)):
    library(db, user, ident)
    src, dst = folder_path(body.path), folder_path(body.destination)
    if not src or not dst or dst == src or dst.startswith(src + "/"):
        raise HTTPException(422, "مقصد پوشه معتبر نیست.")
    rows = list(db.scalars(select(KnowledgeFolder).where(KnowledgeFolder.kb_id == ident)))
    if src not in {r.path for r in rows}:
        raise HTTPException(404, "پوشه پیدا نشد.")
    moving = [r for r in rows if r.path == src or r.path.startswith(src + "/")]
    destinations = {dst + r.path[len(src):] for r in moving}
    if any(r.path in destinations and r not in moving for r in rows):
        raise HTTPException(409, "پوشه مقصد از قبل وجود دارد.")
    for path in destinations:
        folder_path(path)
    # Active syncs own their target tree; avoid silently recreating renamed paths.
    syncs = list(db.scalars(select(FolderSync).where(FolderSync.kb_id == ident)))
    if any(s.folder_path == src or s.folder_path.startswith(src + "/") or src.startswith(s.folder_path + "/") or not s.folder_path for s in syncs):
        raise HTTPException(409, "ابتدا اتصال همگام‌سازی این پوشه را حذف کنید.")
    for row in moving:
        row.path = dst + row.path[len(src):]
    for doc in db.scalars(select(Document).where(Document.kb_id == ident)):
        if doc.folder_path == src or doc.folder_path.startswith(src + "/"):
            doc.folder_path = dst + doc.folder_path[len(src):]
    ensure_folders(db, ident, dst)
    db.commit()
    return {"ok": True}


@router.delete("/{ident}/folders")
def delete_folder(ident: str, path: str, user=Depends(editor), db=Depends(get_db)):
    library(db, user, ident)
    path = folder_path(path)
    if not path:
        raise HTTPException(422, "پوشه ریشه حذف نمی‌شود.")
    descendants = lambda p: p == path or p.startswith(path + "/")
    if any(descendants(p) for p in db.scalars(select(Document.folder_path).where(Document.kb_id == ident))):
        raise HTTPException(409, "ابتدا فایل‌های این پوشه و زیرپوشه‌ها را منتقل یا حذف کنید.")
    if any(descendants(p) or not p or path.startswith(p + "/") for p in db.scalars(select(FolderSync.folder_path).where(FolderSync.kb_id == ident))):
        raise HTTPException(409, "ابتدا اتصال همگام‌سازی این پوشه را حذف کنید.")
    for row in db.scalars(select(KnowledgeFolder).where(KnowledgeFolder.kb_id == ident)):
        if descendants(row.path):
            db.delete(row)
    db.commit()
    return {"ok": True}


class MoveBody(BaseModel):
    document_id: str
    folder_path: str


@router.put("/{ident}/move")
def move_document(ident: str, body: MoveBody, user=Depends(editor), db=Depends(get_db)):
    library(db, user, ident)
    doc = db.get(Document, body.document_id)
    if not doc or doc.kb_id != ident:
        raise HTTPException(404, "سند پیدا نشد.")
    if doc.attributes.get("sync_source_id"):
        raise HTTPException(409, "ابتدا اتصال همگام‌سازی این سند را حذف کنید.")
    doc.folder_path = ensure_folders(db, ident, body.folder_path)
    db.commit()
    return {"ok": True}


@router.post("/{ident}/reindex")
def reindex_library(ident: str, user=Depends(editor), db=Depends(get_db)):
    library(db, user, ident)
    count = 0
    for doc in db.scalars(select(Document).where(Document.kb_id == ident)):
        if doc.attributes.get("catalog_only"):
            continue
        if doc.status not in {"queued", "processing"}:
            doc.status = "queued"
            db.add(Job(document_id=doc.id))
            count += 1
    db.commit()
    return {"count": count}


class SyncBody(BaseModel):
    source_path: str = Field(min_length=1, max_length=1000)
    folder_path: str = Field(default="", max_length=1000)
    interval_minutes: int = Field(default=5, ge=1, le=1440)
    enabled: bool = True


def source_directory(value):
    root = (settings.data_dir / "sync").resolve()
    path = Path(value).resolve()
    if not path.is_relative_to(root) or not path.is_dir():
        raise HTTPException(422, "پوشه مبدأ باید داخل مسیر مجاز همگام‌سازی سرور و قابل خواندن باشد.")
    return path


def sync_json(s):
    return {k: getattr(s, k) for k in ("id", "source_path", "folder_path", "interval_minutes", "enabled", "last_run", "result")}


@router.get("/{ident}/syncs")
def syncs(ident: str, user=Depends(admin), db=Depends(get_db)):
    library(db, user, ident)
    return {"root": str(settings.data_dir / "sync"), "sources": [sync_json(s) for s in db.scalars(select(FolderSync).where(FolderSync.kb_id == ident))]}


@router.post("/{ident}/syncs")
def create_sync(ident: str, body: SyncBody, user=Depends(admin), db=Depends(get_db)):
    library(db, user, ident)
    path = source_directory(body.source_path)
    target = ensure_folders(db, ident, body.folder_path)
    existing = list(db.scalars(select(FolderSync).where(FolderSync.kb_id == ident)))
    if any(s.folder_path == target or target.startswith(s.folder_path + "/") or s.folder_path.startswith(target + "/") or not target or not s.folder_path for s in existing):
        raise HTTPException(409, "مقصد این اتصال با یک اتصال همگام‌سازی دیگر تداخل دارد.")
    row = FolderSync(kb_id=ident, **{**body.model_dump(), "source_path": str(path), "folder_path": target})
    db.add(row)
    db.commit()
    return sync_json(row)


@router.post("/{ident}/syncs/{sync_id}/run")
def run_sync(ident: str, sync_id: str, user=Depends(admin), db=Depends(get_db)):
    library(db, user, ident)
    row = db.get(FolderSync, sync_id)
    if not row or row.kb_id != ident:
        raise HTTPException(404, "اتصال پیدا نشد.")
    row.last_run = None
    row.enabled = True
    db.commit()
    return {"ok": True}


class SyncEnabled(BaseModel):
    enabled: bool


@router.patch("/{ident}/syncs/{sync_id}")
def toggle_sync(ident: str, sync_id: str, body: SyncEnabled, user=Depends(admin), db=Depends(get_db)):
    library(db, user, ident)
    row = db.get(FolderSync, sync_id)
    if not row or row.kb_id != ident:
        raise HTTPException(404, "اتصال پیدا نشد.")
    row.enabled = body.enabled
    db.commit()
    return {"ok": True}


@router.delete("/{ident}/syncs/{sync_id}")
def delete_sync(ident: str, sync_id: str, user=Depends(admin), db=Depends(get_db)):
    library(db, user, ident)
    row = db.get(FolderSync, sync_id)
    if not row or row.kb_id != ident:
        raise HTTPException(404, "اتصال پیدا نشد.")
    for doc in db.scalars(select(Document).where(Document.kb_id == ident)):
        if doc.attributes.get("sync_source_id") == sync_id:
            doc.attributes = {k: v for k, v in doc.attributes.items() if k != "sync_source_id"}
    db.delete(row)
    db.commit()
    return {"ok": True}
