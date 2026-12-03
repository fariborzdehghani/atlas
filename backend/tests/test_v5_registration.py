import asyncio
import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import pytest
from sqlalchemy import select

from app.auth import accessible_kb, documents_for
from app.config import settings
from app.db import DB, AppSetting, Chunk, Document, Group, Job, KnowledgeBase, User
from app.ingestion import index_vectors
from app.v5_registration import STATE_KEY, auto_register
from app.v5_setup import build_manifest


@pytest.fixture(params=["hash", "file_hash"])
def automatic_v5(client, tmp_path, monkeypatch, request):
    # Startup checks the bundle queue under the same registration lock.
    # Complete that finite task before exercising auto_register() directly.
    client.portal.call(lambda: client.app.state.job_runner.bundle_task)
    shared = tmp_path / "existing-gateway"
    shared.mkdir()
    entry = dict(catalog_id="source-1", filename="source.md", path="knowledge/source.md",
                 title="Original manual", site="S1", domain="technical", category="pumps",
                 equipment_tags=["P-5010"], source_equipment=["P-5010"], package_id="package",
                 document_ids=["doc_" + "a" * 24], routing_unit_version=1,
                 source_pages=[1], sha256="a" * 64)
    catalog = {"files": [entry], "sites": ["S1"], "categories": ["pumps"]}
    (shared / "catalog.json").write_text(json.dumps(catalog), encoding="utf-8")
    points = [{"payload": {"tenant_id": "text-kb", "metadata": {
        "name": "source.md", "file_id": "indexed-file", request.param: entry["sha256"]}}}]
    manifest = build_manifest(catalog, shared, points, "open-webui_knowledge", "text-kb")
    mapping = tmp_path / "atlas-mapping.json"
    mapping.write_text(json.dumps(manifest), encoding="utf-8")
    monkeypatch.setattr(settings, "bundle_path", str(shared))
    monkeypatch.setattr(settings, "assets_path", "")
    monkeypatch.setattr(settings, "qdrant_manifest", str(mapping))
    monkeypatch.setattr(settings, "v5_auto_register", True)
    monkeypatch.setattr(settings, "v5_library_id", "")
    monkeypatch.setattr(settings, "v5_library_name", "Technical V5")
    return shared, mapping, catalog


def test_automatic_registration_is_restricted_repeatable_and_read_only(automatic_v5):
    shared, _, _ = automatic_v5
    original = {path.name: path.read_bytes() for path in shared.iterdir()}
    with patch("httpx.AsyncClient", side_effect=AssertionError("No Qdrant or provider requests")):
        assert auto_register() is True
        assert auto_register() is False
    assert {path.name: path.read_bytes() for path in shared.iterdir()} == original
    with DB() as db:
        kb = db.scalar(select(KnowledgeBase))
        assert len(list(db.scalars(select(KnowledgeBase)))) == 3
        assert len(list(db.scalars(select(Group)))) == 1
        assert len(kb.groups) == 1
        assert not accessible_kb(SimpleNamespace(role="user", id="ordinary", groups=[]), kb)
        assert accessible_kb(SimpleNamespace(role="user", id="allowed", groups=kb.groups), kb)
        assert not list(db.scalars(select(Chunk))) and not list(db.scalars(select(Job)))
        doc = db.scalar(select(Document))
        assert doc.status == "ready" and doc.path == "" and doc.content == ""
        assert db.get(AppSetting, STATE_KEY).value["status"] == "ready"


def test_changed_catalog_refreshes_same_library_and_preserves_access(automatic_v5):
    shared, _, catalog = automatic_v5
    assert auto_register()
    with DB() as db:
        kb = db.scalar(select(KnowledgeBase))
        ident, groups = kb.id, list(kb.groups)
    catalog["files"][0]["title"] = "Revised routing title"
    (shared / "catalog.json").write_text(json.dumps(catalog), encoding="utf-8")
    assert auto_register()
    with DB() as db:
        assert len(list(db.scalars(select(KnowledgeBase)))) == 3
        assert db.get(KnowledgeBase, ident).groups == groups
        assert db.scalar(select(Document)).title == "Revised routing title"


def test_failure_rolls_back_library_and_recovers_after_mapping_fixed(automatic_v5):
    _, mapping, _ = automatic_v5
    valid = mapping.read_text(encoding="utf-8")
    broken = json.loads(valid)
    broken["files"]["source-1"]["sha256"] = "b" * 64
    mapping.write_text(json.dumps(broken), encoding="utf-8")
    assert auto_register() is False
    with DB() as db:
        assert not list(db.scalars(select(KnowledgeBase)))
        assert not list(db.scalars(select(Group)))
        assert not list(db.scalars(select(Document)))
        assert db.get(AppSetting, STATE_KEY).value["status"] == "error"
        assert "file hash" in db.get(AppSetting, STATE_KEY).value["error"]
    mapping.write_text(valid, encoding="utf-8")
    assert auto_register() is True


def test_explicit_existing_library_retains_permissions(automatic_v5, monkeypatch):
    with DB() as db:
        kb = KnowledgeBase(name="Existing chosen library", groups=["chosen-group"])
        db.add(kb)
        db.commit()
        ident = kb.id
    monkeypatch.setattr(settings, "v5_library_id", ident)
    assert auto_register()
    with DB() as db:
        assert len(list(db.scalars(select(KnowledgeBase)))) == 3
        assert not list(db.scalars(select(Group)))
        assert db.get(KnowledgeBase, ident).groups == ["chosen-group"]


def test_shared_qdrant_default_blocks_native_upload_vector_writes():
    document = SimpleNamespace(attributes={})
    with patch("app.ingestion.embed", new=AsyncMock(side_effect=AssertionError("No embedding writes"))), \
         patch("httpx.AsyncClient", side_effect=AssertionError("No Qdrant writes")):
        assert asyncio.run(index_vectors({"qdrant_url": "http://shared-qdrant",
                                          "embedding_provider_id": "embedding"}, document, [object()])) is False


def test_archived_companion_is_omitted_from_browsing_but_explicit_links_resolve(admin_client):
    with DB() as db:
        kb = KnowledgeBase(name="Archived figure library", groups=["restricted"])
        db.add(kb)
        db.flush()
        doc = Document(kb_id=kb.id, title="Figure", filename="figure.md", path="", status="ready")
        db.add_all([doc, AppSetting(key="v5-archived-companions", value={"library_ids": [kb.id]})])
        db.commit()
        user = db.scalar(select(User))
        assert documents_for(db, user) == []
        assert documents_for(db, user, document_ids={doc.id}) == [doc]
        assert documents_for(db, user, kb_ids=[kb.id]) == [doc]
        kb_id, doc_id = kb.id, doc.id
    assert admin_client.get("/api/knowledge").json() == []
    assert admin_client.get("/api/documents").json() == []
    assert [d["id"] for d in admin_client.get("/api/documents", params={"kb_id": kb_id}).json()] == [doc_id]


def test_saved_ui_settings_cannot_disable_qdrant_read_only(admin_client, monkeypatch):
    monkeypatch.setattr(settings, "qdrant_read_only", True)
    cfg = admin_client.get("/api/admin/settings").json()
    cfg["qdrant_read_only"] = False
    result = admin_client.put("/api/admin/settings", json=cfg)
    assert result.status_code == 200 and result.json()["qdrant_read_only"] is True


def test_unrelated_database_is_rejected_before_app_writes():
    from sqlalchemy import create_engine, inspect, text
    from app.database_guard import require_dedicated_database
    isolated = create_engine("sqlite:///:memory:")
    with isolated.begin() as connection:
        connection.execute(text("CREATE TABLE chat (id TEXT PRIMARY KEY)"))
        with pytest.raises(RuntimeError, match="dedicated Atlas database"):
            require_dedicated_database(connection)
        assert inspect(connection).get_table_names() == ["chat"]
    isolated.dispose()


def test_api_start_automatically_registers_metadata_without_worker(automatic_v5):
    from fastapi.testclient import TestClient
    from app.main import app
    import time
    with TestClient(app, base_url="http://testserver") as client:
        result = client.post("/api/auth/login", json={
            "email": "admin@atlas.test", "password": "An-integration-passphrase-2026"})
        assert result.status_code == 200
        deadline = time.monotonic() + 5
        status = {}
        while time.monotonic() < deadline:
            status = client.get("/api/admin/overview").json().get("v5_registration") or {}
            if status.get("status") == "ready":
                break
            time.sleep(.02)
        assert status.get("status") == "ready"
        assert any(kb["id"] == status["library_id"] for kb in client.get("/api/knowledge").json())
        assert client.get("/api/admin/overview").json()["queued"] == 0


def test_split_moves_existing_sources_without_duplicates(automatic_v5):
    shared, _, catalog = automatic_v5
    assert auto_register()
    with DB() as db:
        original = db.scalar(select(Document))
        original_id = original.id
        state = db.get(AppSetting, STATE_KEY).value
        text_id = state['library_id']
        # Simulate the previous combined library, preserving source identities.
        for kind in ('table', 'figure'):
            entry = {**catalog['files'][0], 'catalog_id': kind,
                     'filename': kind + '.md', 'path': 'knowledge/' + kind + '.md',
                     kind + '_catalog_version': 1}
            catalog['files'].append(entry)
            db.add(Document(kb_id=text_id, title=kind, filename=kind + '.md', path='',
                            status='ready', attributes={'legacy_catalog_id': kind}))
        db.commit()
        identities = {d.id for d in db.scalars(select(Document))}
    (shared / 'catalog.json').write_text(json.dumps(catalog), encoding='utf-8')
    with patch('app.main.validate_catalog_metadata'):
        assert auto_register()
        assert auto_register() is False
    with DB() as db:
        state = db.get(AppSetting, STATE_KEY).value
        docs = list(db.scalars(select(Document)))
        assert {d.id for d in docs} == identities
        assert db.get(Document, original_id).kb_id == text_id
        for doc in docs:
            kind = doc.attributes['legacy_catalog_id']
            assert doc.kb_id == state['libraries'].get(kind, text_id)
        assert len(list(db.scalars(select(KnowledgeBase)))) == 3
