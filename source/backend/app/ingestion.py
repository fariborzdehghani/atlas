"""Durable, resumable document ingestion outside HTTP request handlers."""

import csv
import hashlib
import io
import os
import re
import subprocess
import tempfile
from contextlib import ExitStack
from pathlib import Path
from zipfile import ZipFile

from pypdf import PdfReader
from sqlalchemy import delete, select

from .config import settings
from .db import DB, Chunk, Document, Job
from .knowledge import RetrievalSettings
from .domain.gateway.knowledge_format import source_segments
from .domain.gateway.metadata import table_metadata_segments
from .marker_ocr import ocr_pdf
from .office import soffice
from .providers import ProviderError, config, embed, pick, qdrant_uses_environment, track_embeddings


def tokenize(text):
    text = text.translate(
        str.maketrans("يك۰۱۲۳۴۵۶۷۸۹٠١٢٣٤٥٦٧٨٩", "یک01234567890123456789")
    ).lower()
    return re.findall(r"[\w-]+", text)


def split_text(text, size=800, overlap=80, minimum=50):
    words = list(re.finditer(r"\S+", text))
    if not words:
        return
    # Keep a short document; merge a short final tail instead of dropping content.
    start = 0
    while start < len(words):
        end = min(start + size, len(words))
        if len(words) - end < minimum:
            end = len(words)
        yield text[words[start].start():words[end - 1].end()]
        if end == len(words):
            break
        start = end - overlap


def extract_word(path):
    from docx import Document as WordDocument
    from docx.table import Table

    with ZipFile(path) as archive:
        members = archive.infolist()
        if len(members) > 3000 or sum(member.file_size for member in members) > 100_000_000:
            raise ValueError("اندازهٔ محتوای سند Word بیش از حد مجاز است.")
    document = WordDocument(path)
    blocks = []
    for item in document.iter_inner_content():
        if isinstance(item, Table):
            blocks.append("\n".join(" | ".join(cell.text for cell in row.cells) for row in item.rows))
        elif item.text.strip():
            heading = re.fullmatch(r"Heading ([1-6])", item.style.name or "", re.I) if item.style else None
            blocks.append(("#" * int(heading[1]) + " " if heading else "") + item.text)
    if not blocks:
        raise ValueError("متن قابل استخراج در سند Word پیدا نشد.")
    return [(None, "\n\n".join(blocks))]


def extract_legacy_word(path):
    executable = soffice()
    if not executable:
        raise ValueError("برای پردازش فایل DOC، LibreOffice Writer را روی سرور نصب کنید.")
    original = Path(path).resolve()
    with tempfile.TemporaryDirectory(prefix="word-upload-", dir=settings.data_dir) as directory:
        work = Path(directory)
        profile = work / "profile"
        (profile / "user").mkdir(parents=True)
        (profile / "user" / "registrymodifications.xcu").write_text(
            '<?xml version="1.0" encoding="UTF-8"?>'
            '<oor:items xmlns:oor="http://openoffice.org/2001/registry">'
            '<item oor:path="/org.openoffice.Office.Common/Security/Scripting">'
            '<prop oor:name="DisableMacrosExecution" oor:op="fuse"><value>true</value></prop>'
            '</item></oor:items>',
            encoding="utf-8",
        )
        converted = work / (original.stem + ".docx")
        try:
            subprocess.run(
                [
                    executable, f"-env:UserInstallation={profile.as_uri()}", "--headless",
                    "--norestore", "--convert-to", "docx", "--outdir", directory, str(original),
                ],
                cwd=work, capture_output=True, timeout=90, check=True,
                **({"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {}),
            )
        except (OSError, subprocess.SubprocessError) as exc:
            raise ValueError("تبدیل سند DOC انجام نشد. فایل و LibreOffice Writer را بررسی کنید.") from exc
        if not converted.is_file() or not converted.stat().st_size:
            raise ValueError("LibreOffice نتوانست سند DOC را باز یا تبدیل کند.")
        return extract_word(converted)


async def extract(path):
    suffix = Path(path).suffix.lower()
    if suffix == ".pdf":
        reader = PdfReader(path)
        if len(reader.pages) > 1500:
            raise ValueError("تعداد صفحات سند بیش از حد مجاز است.")
        pages = [(i + 1, p.extract_text() or "") for i, p in enumerate(reader.pages)]
        if sum(len(t.strip()) for _, t in pages) < 40:
            pages = await ocr_pdf(path, len(pages))
        return pages, {}
    if suffix == ".doc":
        return extract_legacy_word(path), {}
    if suffix == ".docx":
        return extract_word(path), {}
    if suffix in {".md", ".txt", ".csv"}:
        value = Path(path).read_text(encoding="utf-8-sig")
        if "\x00" in value:
            raise ValueError("محتوای متنی معتبر نیست.")
        if suffix == ".csv":
            rows = list(csv.reader(io.StringIO(value)))
            if not rows:
                raise ValueError("جدول خالی است.")
            return [(1, "جدول " + " | ".join(rows[0]))], {
                "table": {"headers": rows[0], "row_count": len(rows) - 1}
            }
        return [(None, value)], {}
    if suffix in {".png", ".jpg", ".jpeg", ".webp"}:
        return [], {"figure": True}
    raise ValueError("قالب پشتیبانی نمی‌شود.")


def vector_collection(provider):
    # Never mix embedding spaces, even when two models have the same dimensions.
    digest = hashlib.sha256(
        (provider["id"] + "|" + provider["base_url"] + "|" + provider["model"]).encode()
    ).hexdigest()[:20]
    return "atlas_" + digest


async def index_vectors(cfg, document, chunks):
    import httpx

    # Imported external vectors are read-only. Never reindex into shared collections.
    if cfg.get("qdrant_read_only", True) or document.attributes.get("external_qdrant"):
        return False
    provider = pick(cfg, "embedding_provider_id")
    if not chunks:
        return False
    if not provider or not cfg.get("qdrant_url"):
        raise ValueError("برای بردارسازی اسناد، اتصال مدل بردارسازی و Qdrant را تنظیم کنید.")
    collection = vector_collection(provider)
    vectors = []
    for i in range(0, len(chunks), 16):
        vectors.extend(await embed(provider, [c.text for c in chunks[i : i + 16]], purpose="document"))
    if not vectors:
        return False
    url = cfg["qdrant_url"] + "/collections/" + collection
    h = {"api-key": cfg["qdrant_api_key"]} if cfg.get("qdrant_api_key") else {}
    async with httpx.AsyncClient(timeout=60, follow_redirects=False,
                                 trust_env=qdrant_uses_environment(cfg["qdrant_url"])) as client:
        r = await client.get(url, headers=h)
        if r.status_code == 404:
            r = await client.put(
                url,
                json={"vectors": {"size": len(vectors[0]), "distance": "Cosine"}},
                headers=h,
            )
        r.raise_for_status()
        # Reindexing replaces this document's derived points; old random chunk
        # IDs must not accumulate and crowd out the current revision.
        r = await client.post(
            url + "/points/delete?wait=true",
            headers=h,
            json={
                "filter": {
                    "must": [{"key": "document_id", "match": {"value": document.id}}]
                }
            },
        )
        r.raise_for_status()
        for i in range(0, len(chunks), 32):
            points = [
                {
                    "id": c.id,
                    "vector": v,
                    "payload": {
                        "document_id": document.id,
                        "kb_id": document.kb_id,
                        "page": c.page,
                        "source_document_id": c.source_document_id,
                    },
                }
                for c, v in zip(chunks[i : i + 32], vectors[i : i + 32])
            ]
            r = await client.put(
                url + "/points?wait=true", json={"points": points}, headers=h
            )
            r.raise_for_status()
    return collection


async def process_one():
    # One worker service owns jobs; queued work survives web/worker restarts.
    with DB() as db, ExitStack() as tracking:
        job = db.scalar(
            select(Job)
            .where(Job.status == "queued")
            .order_by(Job.created_at)
            .limit(1)
            .with_for_update(skip_locked=True)
        )
        if not job:
            return False
        doc = db.get(Document, job.document_id)
        usage = tracking.enter_context(track_embeddings("import", job.id))
        job.status = "processing"
        doc.status = "processing"
        db.commit()
        try:
            if doc.attributes.get("catalog_only"):
                db.execute(delete(Chunk).where(Chunk.document_id == doc.id))
                doc.content = ""
                doc.status = "ready"
                doc.error = ""
                job.status = "complete"
                job.embedding_usage = dict(usage)
                db.commit()
                return True
            pages, attributes = await extract(doc.path)
            db.execute(delete(Chunk).where(Chunk.document_id == doc.id))
            chunks = []
            cfg = config(db, reveal=True)
            options = RetrievalSettings(**cfg)
            for page, text in pages:
                entry = doc.attributes.get("catalog_entry", {})
                segments = list(
                    table_metadata_segments(text) if entry.get("table_catalog_version") == 1
                    else source_segments(text)
                )
                if "figure_catalog_version" in entry or "table_catalog_version" in entry:
                    continue
                if not segments:
                    if doc.attributes.get("catalog_entry", {}).get("document_ids"):
                        raise ValueError("هویت صفحات در بسته استخراج قابل تشخیص نیست.")
                    segments = [
                        {"content": text, "source_page": page, "document_id": ""}
                    ]
                for segment in segments:
                    for value in split_text(segment["content"], options.chunk_size,
                                            options.chunk_overlap, options.min_chunk_size):
                        chunk = Chunk(
                            document_id=doc.id,
                            text=value,
                            search_text=" ".join(tokenize(value)),
                            page=segment["source_page"],
                            source_document_id=segment["document_id"],
                            ordinal=len(chunks),
                        )
                        db.add(chunk)
                        chunks.append(chunk)
            doc.content = "\n\n".join(t for _, t in pages)
            doc.attributes = {**doc.attributes, **attributes}
            db.flush()
            collection = await index_vectors(cfg, doc, chunks)
            doc.attributes = {
                **doc.attributes,
                "vector_collection": collection or "",
                "chunk_count": len(chunks),
                "chunk_settings": {k: getattr(options, k) for k in ("chunk_size", "chunk_overlap", "min_chunk_size")},
            }
            doc.status = "ready"
            doc.error = ""
            job.status = "complete"
            job.embedding_usage = dict(usage)
            db.commit()
        except Exception as e:
            db.rollback()
            job = db.get(Job, job.id)
            doc = db.get(Document, job.document_id)
            job.status = "failed"
            job.embedding_usage = dict(usage)
            doc.status = "failed"
            doc.error = (
                str(e)[:350]
                if isinstance(e, (ValueError, ProviderError))
                else "پردازش یا بردارسازی سند انجام نشد. اتصال سرویس‌ها را بررسی و دوباره تلاش کنید."
            )
            db.commit()
    return True
