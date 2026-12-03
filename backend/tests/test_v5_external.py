import asyncio
import hashlib
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import httpx
import pytest

from app.config import settings
from app.external_vectors import binding_for, query_existing, source_passages, verified_chunks
from app.providers import ProviderError
from app.ingestion import index_vectors, process_one
from app.providers import config
from app.db import DB, Document, Chunk, AppSetting
from app.v5_setup import build_manifest
from sqlalchemy import select


def source(text, page=1, source_id="doc_" + "a" * 24):
    return f"Source page {page}; Equipment: P-5010; Document: Manual; Document ID: {source_id}\n\n{text}"


def fixture_doc(tmp_path):
    body = source("Pressure stays 001.20 bar.") + "\n\n" + source("Trip contact opens.", 2)
    path = tmp_path / "manual.md"
    path.write_text(body, encoding="utf-8")
    binding = {"collection": "open-webui_knowledge", "match": {
        "tenant_id": "text-kb", "metadata.file_id": "file-1"}, "text_field": "text",
        "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
        "embedding_model": "Qwen/Qwen3-Embedding-8B", "query_prefix": "prefix:"}
    doc = SimpleNamespace(id="a" * 32, content=body, path=str(path), attributes={"external_qdrant": binding})
    return doc, binding


def point(text, tenant="text-kb"):
    return {"id": "point-1", "payload": {"text": text, "tenant_id": tenant,
            "metadata": {"file_id": "file-1", "page": 999}}, "score": .8}


def test_existing_text_requires_exact_identity_and_current_page(tmp_path):
    doc, binding = fixture_doc(tmp_path)
    result = verified_chunks(doc, binding, point("Pressure stays 001.20 bar."), None)
    assert len(result) == 1 and result[0].page == 1
    assert not verified_chunks(doc, binding, point("Pressure stays 001.20 bar.", "other-kb"), None)
    assert not verified_chunks(doc, binding, point("Pressure stays 1.20 bar."), None)
    assert not verified_chunks(doc, binding, point("Pressure stays 001.20 bar."), [])
    assert not verified_chunks(doc, binding, point("Pressure stays 001.20 bar."), ["other-manual"])


def test_cross_page_points_preserve_proven_fragments_only(tmp_path):
    doc, binding = fixture_doc(tmp_path)
    text = source("Pressure stays 001.20 bar.") + "\n\n" + source("Trip contact opens.", 2)
    result = verified_chunks(doc, binding, point(text), None)
    assert [c.page for c in result] == [1, 2]
    text = source("Stale removed content.") + "\n\n" + source("Trip contact opens.", 2)
    result = verified_chunks(doc, binding, point(text), None)
    assert len(result) == 1 and result[0].page == 2


def test_current_v5_bounded_markers_and_clipped_page_tail(tmp_path):
    doc, binding = fixture_doc(tmp_path)
    ident = "doc_" + "a" * 24
    doc.content = f"Knowledge scope: site=S1.\n\nSource: Manual | page 1 | {ident}\n\nPressure stays 001.20 bar.\n\nSource: Manual | page 2 | {ident}\n\nTrip contact opens."
    text = f"Pressure stays 001.20 bar.\n\nSource: Manual | page 2 | {ident}\n\nTrip contact opens."
    result = verified_chunks(doc, binding, point(text), None)
    assert [c.page for c in result] == [1, 2]
    assert all(c.source_document_id == ident for c in result)


def test_duplicate_numeric_column_headers_require_integer_index():
    from app.modules.asset_actions import _column
    assert _column(["1", "Value"], "1") == 0
    assert _column(["1", "Value"], 1) == 1
    with pytest.raises(ValueError, match="Duplicate header"):
        _column(["Value", "Value"], "Value")


def test_query_filters_before_search_and_rechecks_results(tmp_path, monkeypatch):
    doc, binding = fixture_doc(tmp_path)
    original = httpx.AsyncClient
    requests = []
    def handle(request):
        requests.append(request)
        assert request.method == "POST" and request.url.path.endswith("/points/query")
        body = json.loads(request.content)
        assert body["filter"] == {"should": [{"must": [
            {"key": "tenant_id", "match": {"value": "text-kb"}},
            {"key": "metadata.file_id", "match": {"value": "file-1"}}]}]}
        assert not body["with_vector"]
        return httpx.Response(200, json={"result": {"points": [
            point("Pressure stays 001.20 bar."), point("Trip contact opens.", "forbidden")]}})
    monkeypatch.setattr("app.external_vectors.httpx.AsyncClient",
                        lambda **kwargs: original(transport=httpx.MockTransport(handle), **kwargs))
    embedding = AsyncMock(return_value=[[.1, .2]])
    monkeypatch.setattr("app.external_vectors.embed", embedding)
    cfg = {"qdrant_url": "http://qdrant", "candidate_k": 48}
    results = asyncio.run(query_existing(cfg, {"model": binding["embedding_model"]}, "pressure", [doc], {}))
    assert len(results) == 1 and len(requests) == 1
    assert embedding.await_args_list[0].args[1] == ["prefix:pressure"]
    with pytest.raises(ValueError, match="original embedding"):
        asyncio.run(query_existing(cfg, {"model": "different"}, "q", [doc], {}))
    Path(doc.path).write_text("Changed", encoding="utf-8")
    with pytest.raises(ValueError, match="source changed"):
        asyncio.run(query_existing(cfg, {"model": binding["embedding_model"]}, "q", [doc], {}))


def test_multi_page_hit_ranks_matching_fragment_before_candidate_cutoff(tmp_path, monkeypatch):
    doc, binding = fixture_doc(tmp_path)
    original = httpx.AsyncClient
    monkeypatch.setattr("app.external_vectors.httpx.AsyncClient", lambda **kwargs: original(
        transport=httpx.MockTransport(lambda request: httpx.Response(200, json={
            "result": {"points": [point(doc.content)]}
        })), **kwargs))
    async def embeddings(provider, texts):
        return [[1., 0.] if "trip" in t.lower() else [0., 1.] for t in texts]
    monkeypatch.setattr("app.external_vectors.embed", embeddings)
    result = asyncio.run(query_existing(
        {"qdrant_url": "http://qdrant", "candidate_k": 1, "hybrid": True},
        {"model": binding["embedding_model"]}, "trip", [doc], {},
    ))
    assert len(result) == 1 and result[0].page == 2
    assert result[0].text.strip() == "Trip contact opens."


def test_no_writes_to_existing_vectors(tmp_path):
    doc, _ = fixture_doc(tmp_path)
    assert asyncio.run(index_vectors({}, doc, [object()])) is False


def test_source_passages_preserve_exact_verified_text_and_page():
    text = "Introductory source text.\n" + "**Installation**\n" + "Foundation guidance. " * 80
    text += "\n**Nozzle positions**\nAxial inlet.\n## Bearings\nBearing guidance."
    original = Chunk(id="chunk", document_id="file", source_document_id="manual",
                     source_title="Original maintenance manual", page=6, ordinal=0, text=text)
    passages = source_passages(original)
    assert "".join(c.text for c in passages) == text
    assert any(c.text == "**Nozzle positions**\nAxial inlet.\n" for c in passages)
    assert len({c.id for c in passages}) == len(passages)
    assert all((c.document_id, c.source_document_id, c.page) == ("file", "manual", 6)
               for c in passages)
    assert all(c.source_title == "Original maintenance manual" for c in passages)


@pytest.mark.parametrize("hybrid", [False, True])
def test_vector_modes_only_embed_search_query(
    tmp_path, monkeypatch, hybrid
):
    doc, binding = fixture_doc(tmp_path)
    unrelated = "**Maintenance**\n" + "Foundation inspection. " * 80
    relevant = "**Nozzle positions**\nAxial inlet; upward tangential discharge.\n"
    page_two = unrelated + "\n" + relevant
    doc.content = source(unrelated) + "\n\n" + source(page_two, 2)
    Path(doc.path).write_text(doc.content, encoding="utf-8")
    binding["sha256"] = hashlib.sha256(Path(doc.path).read_bytes()).hexdigest()
    original = httpx.AsyncClient

    def handle(request):
        assert request.method == "POST" and request.url.path.endswith("/points/query")
        high = point(source(unrelated))
        high["score"] = .99
        target = point(source(page_two, 2))
        target.update(id="point-2", score=.7)
        forbidden = point(source(relevant, 2), tenant="forbidden")
        return httpx.Response(200, json={"result": {"points": [high, target, forbidden]}})

    monkeypatch.setattr("app.external_vectors.httpx.AsyncClient", lambda **kwargs: original(
        transport=httpx.MockTransport(handle), **kwargs))
    calls = []

    async def embeddings(provider, texts):
        calls.append(texts)
        assert texts == ["prefix:nozzle positions"]
        return [[1., 0.]]

    monkeypatch.setattr("app.external_vectors.embed", embeddings)
    if not hybrid:
        def no_lexical_scoring(*args):
            raise AssertionError("Dense retrieval must not use lexical scoring")
        monkeypatch.setattr("app.external_vectors.tokenize", no_lexical_scoring)
    results = asyncio.run(query_existing(
        {"qdrant_url": "http://qdrant", "candidate_k": 2, "hybrid": hybrid},
        {"model": binding["embedding_model"]}, "nozzle positions", [doc], {},
    ))
    assert calls == [["prefix:nozzle positions"]]
    assert len(results) == 2
    assert all(c.source_document_id == "doc_" + "a" * 24 for c in results)
    assert all(c.retrieval_score_kind == "indexed_point_similarity" for c in results)
    if hybrid:
        assert results[0].text == relevant
        assert results[0].page == 2
        assert results[0].retrieval_score == .7
    else:
        assert [c.retrieval_score for c in results] == [.99, .7]


@pytest.mark.parametrize("hash_field", ["file_hash", "hash"])
def test_manifest_exact_names_hashes_and_ambiguous_identity(tmp_path, monkeypatch, hash_field):
    doc, binding = fixture_doc(tmp_path)
    entry = {"catalog_id": "catalog-1", "filename": "manual.md", "path": "manual.md",
             "sha256": binding["sha256"], "package_id": "package", "source_equipment": ["P-5010"],
             "document_ids": ["doc_" + "a" * 24], "routing_unit_version": 1, "source_pages": [1, 2]}
    payload = point("")
    payload["payload"]["metadata"]["name"] = "manual.md"
    payload["payload"]["metadata"][hash_field] = binding["sha256"]
    manifest = build_manifest({"files": [entry]}, tmp_path, [payload], binding["collection"], "text-kb")
    assert manifest["version"] == 2
    assert manifest["files"]["catalog-1"]["match"] == {**binding["match"], "metadata." + hash_field: binding["sha256"]}
    Path(doc.path).unlink()  # Neither mapping nor binding requires a local source.
    path = tmp_path / "mapping.json"
    path.write_text(json.dumps(manifest), encoding="utf-8")
    monkeypatch.setattr(settings, "qdrant_manifest", str(path))
    assert binding_for(entry, tmp_path / "manual.md")["sha256"] == binding["sha256"]
    other = json.loads(json.dumps(payload))
    other["payload"]["metadata"]["file_id"] = "duplicate"
    with pytest.raises(ValueError, match="ambiguous"):
        build_manifest({"files": [entry]}, tmp_path, [payload, other], binding["collection"], "text-kb")
    assert binding_for({**entry, "table_catalog_version": 1}, tmp_path / "manual.md") is None


def test_manifest_rejects_stale_or_missing_indexed_hash(tmp_path):
    entry = {"catalog_id": "one", "filename": "source.md", "sha256": "a" * 64}
    sample = point("")
    sample["payload"]["metadata"]["name"] = "source.md"
    for digest in (None, "b" * 64):
        sample["payload"]["metadata"]["file_hash"] = digest
        with pytest.raises(ValueError, match="Cannot verify Qdrant file revision"):
            build_manifest({"files": [entry]}, tmp_path, [sample], "open-webui_knowledge", "text-kb")


def test_manifest_uses_only_catalog_matching_hashes(tmp_path):
    entry = {"catalog_id": "one", "filename": "source.md", "sha256": "a" * 64}
    sample = point("")
    sample["payload"]["metadata"].update(name="source.md", hash=entry["sha256"], file_hash=entry["sha256"])
    manifest = build_manifest({"files": [entry]}, tmp_path, [sample], "open-webui_knowledge", "text-kb")
    binding = manifest["files"]["one"]
    assert binding["hash_fields"] == ["metadata.hash"]
    assert binding["match"]["metadata.hash"] == entry["sha256"]
    assert "metadata.file_hash" not in binding["match"]
    sample["payload"]["metadata"]["file_hash"] = "b" * 64
    result = build_manifest({"files": [entry]}, tmp_path, [sample], "open-webui_knowledge", "text-kb")
    assert result["files"]["one"]["hash_fields"] == ["metadata.hash"]
    sample["payload"]["metadata"].update(hash="b" * 64, file_hash=entry["sha256"])
    result = build_manifest({"files": [entry]}, tmp_path, [sample], "open-webui_knowledge", "text-kb")
    assert result["files"]["one"]["hash_fields"] == ["metadata.file_hash"]
    sample["payload"]["metadata"]["file_hash"] = "c" * 64
    with pytest.raises(ValueError, match="Cannot verify"):
        build_manifest({"files": [entry]}, tmp_path, [sample], "open-webui_knowledge", "text-kb")


def indexed_doc(hash_field="file_hash"):
    source_id = "doc_" + "a" * 24
    entry = {"catalog_id": "one", "sha256": "a" * 64, "package_id": "package",
             "source_equipment": ["P-5010"], "document_ids": [source_id],
             "routing_unit_version": 1, "source_pages": [1, 2]}
    binding = {"collection": "open-webui_knowledge", "source_mode": "qdrant",
               "sha256": entry["sha256"], "embedding_model": "Qwen/Qwen3-Embedding-8B",
               "query_prefix": "", "text_field": "text", "match": {
                   "tenant_id": "text-kb", "metadata.file_id": "file-1", "metadata." + hash_field: entry["sha256"]}}
    doc = SimpleNamespace(id="a" * 32, path="", attributes={"catalog_entry": entry, "external_qdrant": binding})
    return doc, binding


def test_qdrant_only_provenance_without_local_content():
    doc, binding = indexed_doc()
    sample = point(source("Trip contact opens.", 2))
    sample["payload"]["metadata"]["file_hash"] = binding["sha256"]
    result = verified_chunks(doc, binding, sample, None)
    assert len(result) == 1 and result[0].page == 2
    assert not verified_chunks(doc, binding, sample, [])
    sample["payload"]["text"] = source("Other page.", 3)
    assert not verified_chunks(doc, binding, sample, None)
    sample["payload"]["text"] = source("Other manual.", 1, "doc_" + "b" * 24)
    assert not verified_chunks(doc, binding, sample, None)
    sample["payload"]["text"] = source("Trip contact opens.", 2)
    sample["payload"]["metadata"]["file_hash"] = "b" * 64
    assert not verified_chunks(doc, binding, sample, None)


def test_unmarked_qdrant_text_never_invents_a_page_or_crosses_narrow_scope():
    doc, binding = indexed_doc()
    sample = point("Clipped page tail.")
    sample["payload"]["metadata"]["file_hash"] = binding["sha256"]
    result = verified_chunks(doc, binding, sample, None)
    assert len(result) == 1 and result[0].page is None
    doc.attributes["catalog_entry"]["document_ids"].append("doc_" + "b" * 24)
    assert not verified_chunks(doc, binding, sample, ["doc_" + "a" * 24])


@pytest.mark.parametrize("hash_field", ["file_hash", "hash"])
def test_qdrant_only_query_never_reads_local_files(monkeypatch, hash_field):
    doc, binding = indexed_doc(hash_field)
    original = httpx.AsyncClient
    def handle(request):
        body = json.loads(request.content)
        assert {"key": "metadata." + hash_field, "match": {"value": binding["sha256"]}} in body["filter"]["should"][0]["must"]
        sample = point(source("Trip contact opens.", 2))
        sample["payload"]["metadata"][hash_field] = binding["sha256"]
        return httpx.Response(200, json={"result": {"points": [sample]}})
    monkeypatch.setattr("app.external_vectors.httpx.AsyncClient", lambda **kwargs: original(transport=httpx.MockTransport(handle), **kwargs))
    monkeypatch.setattr("app.external_vectors.embed", AsyncMock(return_value=[[.1, .2]]))
    with patch.object(Path, "read_bytes", side_effect=AssertionError("No local corpus reads")):
        result = asyncio.run(query_existing({"qdrant_url": "http://qdrant"}, {"model": binding["embedding_model"]}, "trip", [doc], {}))
    assert len(result) == 1 and result[0].page == 2


def test_catalog_changes_require_registration_refresh(monkeypatch):
    doc, binding = indexed_doc()
    changed = {**doc.attributes["catalog_entry"], "source_pages": [1]}
    monkeypatch.setattr("app.modules.registry.store_for", lambda cfg: SimpleNamespace(catalog={"files": [changed]}))
    with pytest.raises(ValueError, match="Catalog source changed"):
        asyncio.run(query_existing({"bundle_path": "existing-catalog", "qdrant_url": "http://qdrant"},
                                   {"model": binding["embedding_model"]}, "q", [doc], {}))


def test_mixed_hash_aliases_keep_complete_scope_and_reject_foreign_points(tmp_path, monkeypatch):
    doc, _ = indexed_doc()
    entry = {**doc.attributes["catalog_entry"], "filename": "source.md"}
    samples = []
    for index, field in enumerate(("hash", "file_hash")):
        sample = point(source("Page content.", index + 1))
        sample["id"] = "point-" + str(index)
        sample["payload"]["metadata"].update(name="source.md", **{field: entry["sha256"]})
        samples.append(sample)
    manifest = build_manifest({"files": [entry]}, tmp_path, samples, "open-webui_knowledge", "text-kb")
    mapping = tmp_path / "mapping.json"
    mapping.write_text(json.dumps(manifest), encoding="utf-8")
    monkeypatch.setattr(settings, "qdrant_manifest", str(mapping))
    binding = binding_for(entry, tmp_path / "no-source-file")
    assert binding["hash_fields"] == ["metadata.hash", "metadata.file_hash"]
    assert set(binding["match"]) == {"tenant_id", "metadata.file_id"}
    doc.attributes = {"catalog_entry": entry, "external_qdrant": binding}
    original = httpx.AsyncClient
    def handle(request):
        assert request.method == "POST" and request.url.path.endswith("/points/query")
        body = json.loads(request.content)
        must = body["filter"]["should"][0]["must"]
        assert {"should": [{"key": field, "match": {"value": entry["sha256"]}}
                           for field in binding["hash_fields"]]} in must
        foreign = json.loads(json.dumps(samples[0]))
        foreign["payload"]["tenant_id"] = "foreign-tenant"
        stale = json.loads(json.dumps(samples[0]))
        stale["payload"]["metadata"]["hash"] = "b" * 64
        return httpx.Response(200, json={"result": {"points": samples + [foreign, stale]}})
    monkeypatch.setattr("app.external_vectors.httpx.AsyncClient", lambda **kwargs: original(transport=httpx.MockTransport(handle), **kwargs))
    monkeypatch.setattr("app.external_vectors.embed", AsyncMock(return_value=[[.1, .2]]))
    result = asyncio.run(query_existing({"qdrant_url": "http://qdrant"}, {"model": binding["embedding_model"]}, "q", [doc], {}))
    assert [chunk.page for chunk in result] == [1, 2]


def test_returned_hashes_are_checked_against_the_selected_field():
    doc, binding = indexed_doc("hash")
    sample = point(source("Indexed content.", 1))
    sample["payload"]["metadata"].update(hash=binding["sha256"], file_hash="b" * 64)
    assert verified_chunks(doc, binding, sample, None)
    sample["payload"]["metadata"].update(hash="b" * 64, file_hash=binding["sha256"])
    assert not verified_chunks(doc, binding, sample, None)


def test_defaults_and_environment_secrets_not_exposed(client, monkeypatch):
    monkeypatch.setattr(settings, "llm_base_url", "https://provider.example/v1")
    monkeypatch.setattr(settings, "llm_model", "chat-model")
    monkeypatch.setattr(settings, "llm_api_key", "secret-llm-fixture")
    monkeypatch.setattr(settings, "embedding_base_url", "https://provider.example/v1")
    monkeypatch.setattr(settings, "embedding_model", "embedding-model")
    monkeypatch.setattr(settings, "embedding_api_key", "secret-embedding-fixture")
    with DB() as db:
        row = db.get(AppSetting, "runtime")
        if row:
            db.delete(row)
            db.commit()
        public = config(db)
        assert public["default_chat_id"] == "configured-chat"
        assert public["embedding_provider_id"] == "configured-embedding"
        assert "secret-" not in json.dumps(public)
        private = config(db, True)
        assert private["providers"][0]["api_key"] == "secret-llm-fixture"


def test_first_model_save_with_stale_blank_defaults(admin_client, monkeypatch):
    for kind in ("llm", "embedding"):
        monkeypatch.setattr(settings, f"{kind}_base_url", "")
        monkeypatch.setattr(settings, f"{kind}_model", "")
    with DB() as db:
        db.delete(db.get(AppSetting, "runtime"))
        db.commit()
    cfg = admin_client.get("/api/admin/settings").json()
    assert cfg["providers"] == []
    assert cfg["default_chat_id"] == cfg["embedding_provider_id"] == ""

    embedding = {
        "id": "embedding-fixture", "name": "Embedding", "kind": "embedding",
        "base_url": "https://api.avalai.ir/v1", "model": "gemini-embedding-2",
        "enabled": True, "api_key": "test-key",
    }
    cfg["default_chat_id"] = "configured-chat"
    cfg["embedding_provider_id"] = embedding["id"]
    cfg["providers"] = [
        {"id": "configured-chat", "kind": "chat", "base_url": "", "model": ""},
        {"id": "configured-embedding", "kind": "embedding", "base_url": "", "model": ""},
        embedding,
    ]
    invalid = {**cfg, "providers": [*cfg["providers"][:2], {**embedding, "base_url": ""}]}
    assert admin_client.put("/api/admin/settings", json=invalid).status_code == 422
    response = admin_client.put("/api/admin/settings", json=cfg)
    assert response.status_code == 200
    saved = response.json()
    assert saved["default_chat_id"] == ""
    assert saved["embedding_provider_id"] == embedding["id"]
    assert [p["id"] for p in saved["providers"]] == [embedding["id"]]
    assert saved["providers"][0]["base_url"] == embedding["base_url"]
    assert saved["providers"][0]["has_key"]
    assert "test-key" not in response.text


@pytest.mark.parametrize("kind", ["figure", "table"])
def test_permission_metadata_never_creates_prose_chunks(client, tmp_path, kind):
    from app.db import KnowledgeBase, Job
    path = tmp_path / "permission.md"
    path.write_text(source("Permission metadata must not answer questions."), encoding="utf-8")
    with DB() as db:
        kb = KnowledgeBase(name="V5 assets", groups=[])
        db.add(kb)
        db.flush()
        doc = Document(kb_id=kb.id, title="permission", filename="permission.md", path=str(path),
                       attributes={"catalog_entry": {kind + "_catalog_version": 1}}, equipment=[])
        db.add(doc)
        db.flush()
        ident = doc.id
        db.add(Job(document_id=ident))
        db.commit()
    assert asyncio.run(process_one())
    with DB() as db:
        assert db.get(Document, ident).status == "ready"
        assert list(db.scalars(select(Chunk).where(Chunk.document_id == ident))) == []
