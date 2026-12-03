"""Application-wide retrieval configuration and logical knowledge folder paths."""
from pathlib import PurePosixPath
from fastapi import HTTPException
from pydantic import BaseModel, Field, model_validator
from sqlalchemy import select
from .db import KnowledgeFolder


class RetrievalSettings(BaseModel):
    chunk_size: int = Field(default=800, ge=50, le=8000)
    chunk_overlap: int = Field(default=80, ge=0, le=2000)
    min_chunk_size: int = Field(default=50, ge=1, le=8000)
    top_k: int = Field(default=12, ge=1, le=50)
    candidate_k: int = Field(default=48, ge=1, le=200)
    context_chars: int = Field(default=40000, ge=1000, le=200000)
    hybrid: bool = True
    rerank: bool = False

    @model_validator(mode="after")
    def validate_sizes(self):
        if self.chunk_overlap >= self.chunk_size or self.min_chunk_size > self.chunk_size:
            raise ValueError("هم‌پوشانی باید کمتر از اندازه بخش و حداقل اندازه نباید بیشتر از آن باشد.")
        if self.candidate_k < self.top_k:
            raise ValueError("تعداد نامزدها باید حداقل برابر Top K باشد.")
        return self


def folder_path(value):
    value = value.replace("\\", "/").strip().strip("/")
    parts = value.split("/") if value else []
    if len(value) > 1000 or len(value.encode("utf-8")) > 2400 or len(parts) > 30 or any(
        p in {"", ".", ".."} or len(p) > 200 or ":" in p or any(ord(c) < 32 for c in p)
        for p in parts
    ):
        raise HTTPException(422, "مسیر پوشه معتبر نیست.")
    return str(PurePosixPath(value)) if value else ""


def ensure_folders(db, kb_id, path):
    path = folder_path(path)
    parts = path.split("/") if path else []
    existing = set(db.scalars(select(KnowledgeFolder.path).where(KnowledgeFolder.kb_id == kb_id)))
    for i in range(1, len(parts) + 1):
        parent = "/".join(parts[:i])
        if parent not in existing:
            db.add(KnowledgeFolder(kb_id=kb_id, path=parent))
    db.flush()
    return path
