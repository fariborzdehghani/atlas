import asyncio
from pathlib import Path
from unittest.mock import patch
from sqlalchemy import select
from app.config import settings
from app.db import DB, Document, AppSetting, Chunk, User
from app.folder_sync import sync_one
from app.ingestion import process_one, split_text
from tests.retrieval_scenario import search_scoped_passages
from app.providers import config


def kb(client, **options):
    response = client.post("/api/knowledge", json={"name": "دانش مهندسی", **options})
    assert response.status_code == 200, response.text
    return response.json()["id"]


def upload(client, ident, content=b"operating instructions", **fields):
    return client.post("/api/documents", data={"kb_id": ident, **fields},
        files={"file": ("manual.txt", content, "text/plain")})


def test_nested_folders_rename_move_and_empty_deletion(admin_client):
    c = admin_client
    ident = kb(c)
    assert c.post(f"/api/knowledge/{ident}/folders", json={"path": "فنی/پمپ/راهنما"}).status_code == 200
    assert c.get(f"/api/knowledge/{ident}/folders").json() == ["فنی", "فنی/پمپ", "فنی/پمپ/راهنما"]
    doc = upload(c, ident, folder_path="فنی/پمپ/راهنما").json()
    assert c.delete(f"/api/knowledge/{ident}/folders", params={"path": "فنی"}).status_code == 409
    assert c.put(f"/api/knowledge/{ident}/folders", json={"path": "فنی/پمپ", "destination": "فنی/تجهیزات"}).status_code == 200
    assert c.get("/api/documents/" + doc["id"]).json()["folder_path"] == "فنی/تجهیزات/راهنما"
    assert c.put(f"/api/knowledge/{ident}/move", json={"document_id": doc["id"], "folder_path": "بایگانی"}).status_code == 200
    assert c.delete(f"/api/knowledge/{ident}/folders", params={"path": "فنی"}).status_code == 200
    assert c.get(f"/api/knowledge/{ident}/folders").json() == ["بایگانی"]
    other = kb(c)
    assert c.put(f"/api/knowledge/{other}/move", json={"document_id": doc["id"], "folder_path": ""}).status_code == 404


def test_reject_traversal_and_inconsistent_global_settings(admin_client):
    c = admin_client
    ident = kb(c)
    for path in ["a/../b", "a//b", "a/./b", "C:/folder", "a\x00b"]:
        assert c.post(f"/api/knowledge/{ident}/folders", json={"path": path}).status_code == 422
    for config in [{"chunk_size": 100, "chunk_overlap": 100}, {"min_chunk_size": 900}, {"candidate_k": 5, "top_k": 10}, {"chunk_size": 49}, {"top_k": 0}, {"top_k": "invalid"}, {"candidate_k": 201}, {"context_chars": 999}]:
        settings = c.get("/api/admin/settings").json()
        settings.update(config)
        assert c.put("/api/admin/settings", json=settings).status_code == 422
    ident = kb(c)
    for endpoint, method in [("/api/knowledge", c.post), (f"/api/knowledge/{ident}", c.put)]:
        assert method(endpoint, json={"name": "دانش", "retrieval_settings": {"top_k": 2}}).status_code == 422
    assert all("retrieval_settings" not in row for row in c.get("/api/knowledge").json())


def test_existing_application_settings_keep_their_retrieval_values(admin_client):
    with DB() as db:
        db.merge(AppSetting(key="runtime", value={"top_k": 50, "hybrid": False, "rerank": True}))
        db.commit()
    cfg = admin_client.get("/api/admin/settings").json()
    assert cfg["top_k"] == 50 and cfg["candidate_k"] == 200
    assert cfg["hybrid"] is False and cfg["rerank"] is True
    assert cfg["chunk_size"] == 800 and cfg["context_chars"] == 40000
    assert admin_client.put("/api/admin/settings", json=cfg).status_code == 200


def test_browser_folder_sync_hashes_replaces_and_preserves_identity(admin_client):
    c = admin_client
    ident = kb(c)
    first = upload(c, ident, folder_path="engineering/pumps", sync="true", title="Operating manual").json()
    doc_id = first["id"]
    assert first["sync_status"] == "created"
    # An unchanged queued file is still idempotent.
    same = upload(c, ident, folder_path="engineering/pumps", sync="true").json()
    assert same["id"] == doc_id and same["sync_status"] == "unchanged"
    assert upload(c, ident, b"new revision", folder_path="engineering/pumps", sync="true").status_code == 409
    asyncio.run(process_one())
    changed = upload(c, ident, b"new revision", folder_path="engineering/pumps", sync="true").json()
    assert changed["id"] == doc_id and changed["sync_status"] == "updated"
    assert changed["title"] == "Operating manual"
    asyncio.run(process_one())
    assert c.get("/api/documents/" + doc_id).json()["content"] == "new revision"
    assert len(c.get("/api/documents").json()) == 1


def test_global_chunk_settings_and_shared_retrieval_budget_are_applied(admin_client):
    c = admin_client
    cfg = c.get("/api/admin/settings").json()
    cfg.update(chunk_size=50, chunk_overlap=5, min_chunk_size=10,
               top_k=2, candidate_k=4, context_chars=1000, hybrid=True,
               modules={"router": False, "tables": True, "figures": True})
    response = c.put("/api/admin/settings", json=cfg)
    assert response.status_code == 200, response.text
    assert response.json()["chunk_size"] == 50
    text = " ".join("pump " + str(i) for i in range(1500))
    libraries = [kb(c), kb(c)]
    docs = [upload(c, ident, text.encode()).json()
            for ident in libraries]
    for _ in docs:
        assert asyncio.run(process_one())
    with DB() as db:
        user = db.scalar(select(User))
        cfg = config(db)
        for doc in docs:
            chunks = list(db.scalars(select(Chunk).where(Chunk.document_id == doc["id"]).order_by(Chunk.ordinal)))
            assert len(chunks) > 50 and all(len(ch.text.split()) <= 60 for ch in chunks)
            stored = db.get(Document, doc["id"])
            assert stored.attributes["chunk_settings"] == {"chunk_size": 50, "chunk_overlap": 5, "min_chunk_size": 10}
        for selection in [[libraries[0]], libraries, None]:
            sources, _, _, documents = asyncio.run(search_scoped_passages(db, user, cfg, [{"role": "user", "content": "pump"}], selection))
            assert len(sources) == 2
            assert sum(len(s["text"]) for s in sources) <= 1000
            assert {d.kb_id for d in documents} == set(selection or libraries)
        for chunk in db.scalars(select(Chunk)):
            chunk.text = "pump " + "x" * 1500
        db.commit()
        sources, _, _, _ = asyncio.run(search_scoped_passages(db, user, cfg, [{"role": "user", "content": "pump"}], libraries))
        assert len(sources) == 1 and len(sources[0]["text"]) == 1000
    # A global retrieval change applies to already indexed libraries immediately.
    cfg.update(top_k=1, context_chars=2000)
    assert c.put("/api/admin/settings", json=cfg).status_code == 200
    with DB() as db:
        sources, _, _, _ = asyncio.run(search_scoped_passages(db, db.scalar(select(User)), config(db), [{"role": "user", "content": "pump"}], libraries))
        assert len(sources) == 1 and len(sources[0]["text"]) == 1505
    # New ingestion uses the latest global chunk settings for an existing KB.
    cfg.update(chunk_size=100, chunk_overlap=10)
    assert c.put("/api/admin/settings", json=cfg).status_code == 200
    doc = upload(c, libraries[0], text.encode(), folder_path="revision").json()
    assert asyncio.run(process_one())
    with DB() as db:
        assert db.get(Document, doc["id"]).attributes["chunk_settings"]["chunk_size"] == 100
    pieces = list(split_text(" ".join(map(str, range(105))), 50, 5, 20))
    assert pieces[-1].split()[-1] == "104" and len(pieces[-1].split()) >= 20
    assert list(split_text("tiny document", 50, 5, 20)) == ["tiny document"]


def test_periodic_sync_incremental_retains_removed_files_and_confines_paths(admin_client):
    c = admin_client
    ident = kb(c)
    root = settings.data_dir / "sync" / "engineering"
    (root / "pumps").mkdir(parents=True)
    file = root / "pumps" / "manual.txt"
    file.write_text("original manual")
    assert c.post(f"/api/knowledge/{ident}/syncs", json={"source_path": str(settings.data_dir)}).status_code == 422
    source = c.post(f"/api/knowledge/{ident}/syncs", json={"source_path": str(root), "folder_path": "فنی", "interval_minutes": 1}).json()
    assert source.get("id"), source
    asyncio.run(sync_one())
    docs = c.get("/api/documents").json()
    assert len(docs) == 1 and docs[0]["folder_path"] == "فنی/pumps"
    asyncio.run(process_one())
    file.write_text("revised manual")
    c.post(f"/api/knowledge/{ident}/syncs/{source['id']}/run")
    asyncio.run(sync_one())
    asyncio.run(process_one())
    assert c.get("/api/documents/" + docs[0]["id"]).json()["content"] == "revised manual"
    file.unlink()
    c.post(f"/api/knowledge/{ident}/syncs/{source['id']}/run")
    asyncio.run(sync_one())
    assert len(c.get("/api/documents").json()) == 1
    c.patch(f"/api/knowledge/{ident}/syncs/{source['id']}", json={"enabled": False})
    assert asyncio.run(sync_one()) is False
    assert c.delete(f"/api/knowledge/{ident}/syncs/{source['id']}").status_code == 200
    assert c.put(f"/api/knowledge/{ident}/move", json={"document_id": docs[0]["id"], "folder_path": ""}).status_code == 200


def test_folder_access_revoked_with_library_access(admin_client):
    c = admin_client
    group = c.post("/api/admin/groups", json={"name": "مهندسی"}).json()["id"]
    ident = kb(c, groups=[group])
    c.post(f"/api/knowledge/{ident}/folders", json={"path": "محرمانه"})
    c.post("/api/admin/users", json={"name": "کارشناس", "username": "reader", "password": "Long-reader-password"})
    c.post("/api/auth/logout")
    response = c.post("/api/auth/login", json={"username": "reader", "password": "Long-reader-password"})
    c.headers["X-CSRF-Token"] = response.json()["csrf"]
    assert c.get(f"/api/knowledge/{ident}/folders").status_code == 404
    assert c.get(f"/api/knowledge/{ident}/syncs").status_code == 403
