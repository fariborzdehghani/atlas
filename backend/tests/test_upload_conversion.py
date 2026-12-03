import asyncio
import io
from pathlib import Path

import httpx
from docx import Document as WordDocument
from pypdf import PdfWriter
from sqlalchemy import select

from app import ingestion
from app.config import settings
from app.db import Chunk, DB


def register(client, filename, contents):
    library = client.post("/api/knowledge", json={"name": "IMS"}).json()
    response = client.post(
        "/api/documents",
        data={"kb_id": library["id"], "folder_path": "دستورالعمل"},
        files={"file": (filename, contents)},
    )
    assert response.status_code == 200, response.text
    assert response.json()["status"] == "queued"
    return "/api/documents/" + response.json()["id"]


def test_legacy_word_uses_the_normal_queue_and_keeps_original(admin_client, monkeypatch):
    original = b"legacy upload"
    calls = []

    def convert(command, *, cwd, **kwargs):
        calls.append(cwd)
        assert Path(command[-1]).read_bytes() == original
        assert "DisableMacrosExecution" in (
            cwd / "profile/user/registrymodifications.xcu"
        ).read_text(encoding="utf-8")
        word = WordDocument()
        word.add_paragraph("دستورالعمل نمونه")
        a, b = word.add_table(rows=1, cols=2).rows[0].cells
        a.text, b.text = "تجهیز", "پمپ"
        word.save(cwd / Path(command[-1]).with_suffix(".docx").name)

    monkeypatch.setattr(ingestion, "soffice", lambda: "soffice")
    monkeypatch.setattr(ingestion.subprocess, "run", convert)
    endpoint = register(admin_client, "راهنما.DOC", original)
    assert not calls
    assert asyncio.run(ingestion.process_one())
    assert len(calls) == 1 and not calls[0].exists()
    row = admin_client.get(endpoint).json()
    assert row["status"] == "ready"
    assert row["filename"] == "راهنما.DOC"
    assert row["content"] == "دستورالعمل نمونه\n\nتجهیز | پمپ"
    assert admin_client.get(endpoint + "/file").content == original


def test_missing_word_converter_allows_retry(admin_client, monkeypatch):
    monkeypatch.setattr(ingestion, "soffice", lambda: None)
    endpoint = register(admin_client, "procedure.doc", b"legacy upload")
    assert asyncio.run(ingestion.process_one())
    row = admin_client.get(endpoint).json()
    assert row["status"] == "failed"
    assert "LibreOffice Writer" in row["error"]
    assert admin_client.post(endpoint + "/reindex").status_code == 200


def test_scanned_pdf_ocr_page_numbers_survive_multiple_batches(admin_client, monkeypatch):
    original = io.BytesIO()
    pdf = PdfWriter()
    for _ in range(5):
        pdf.add_blank_page(100, 100)
    pdf.write(original)
    original = original.getvalue()
    url = "https://marker.example.test/marker/upload"
    monkeypatch.setattr(settings, "marker_api_url", url)
    batches = []

    async def post(self, endpoint, *, files, data):
        assert endpoint == url
        assert files["file"][1] == original
        assert data["force_ocr"] == data["paginate_output"] == "true"
        assert data["output_format"] == "markdown"
        batches.append(data["page_range"])
        indices = range(4) if data["page_range"] == "0-3" else [4]
        text = "\n\n".join(
            f"{{{i}}}{'-' * 48}\n\n" + ("![](_page_2_Picture_0.jpeg)" if i == 2 else f"متن صفحه {i + 1}")
            for i in indices
        )
        return httpx.Response(200, json={"success": True, "output": text},
                              request=httpx.Request("POST", endpoint))

    monkeypatch.setattr(httpx.AsyncClient, "post", post)
    endpoint = register(admin_client, "scan.PDF", original)
    assert batches == []
    assert asyncio.run(ingestion.process_one())
    assert batches == ["0-3", "4"]
    row = admin_client.get(endpoint).json()
    assert row["status"] == "ready"
    assert row["chunk_count"] == 4
    assert admin_client.get(endpoint + "/file").content == original
    with DB() as db:
        chunks = list(db.scalars(
            select(Chunk).where(Chunk.document_id == row["id"]).order_by(Chunk.ordinal)
        ))
        assert [(c.page, c.text) for c in chunks] == [(i, f"متن صفحه {i}") for i in (1, 2, 4, 5)]
