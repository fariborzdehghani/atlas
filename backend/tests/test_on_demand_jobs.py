import asyncio
import time
from threading import Event
from types import SimpleNamespace
from unittest.mock import AsyncMock

from sqlalchemy import select

from app.config import settings
from app.bundle_jobs import KEY, enqueue
from app.db import AppSetting, DB, Document, Job, KnowledgeBase, User
from app.jobs import JobRunner, recover_jobs


def test_bundle_import_acknowledges_before_validation_and_reports_failure(admin_client, monkeypatch):
    client = admin_client
    release = Event()
    entered = Event()

    def slow_validation(_cfg):
        entered.set()
        assert release.wait(5)
        raise ValueError("Bundle source hash does not match the catalog")

    monkeypatch.setattr("app.main.store_for", slow_validation)
    cfg = client.get("/api/admin/settings").json()
    cfg["bundle_path"] = "/test-bundle"
    assert client.put("/api/admin/settings", json=cfg).status_code == 200
    first = client.post("/api/knowledge", json={"name": "Bundle destination"}).json()["id"]
    other = client.post("/api/knowledge", json={"name": "Other destination"}).json()["id"]
    path = "/api/admin/bundle/import"
    try:
        response = client.post(path, json={"kb_id": first})
        assert response.status_code == 202
        ident = response.json()["id"]
        assert entered.wait(5)
        assert client.get(path).json()["status"] == "running"
        assert client.post(path, json={"kb_id": first}).json()["id"] == ident
        assert client.post(path, json={"kb_id": other}).status_code == 409
        assert client.get("/api/health").status_code == 200
    finally:
        release.set()

    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        job = client.get(path).json()
        if job["status"] == "error":
            break
        time.sleep(.02)
    assert job["id"] == ident and job["status"] == "error"
    assert "hash does not match" in job["error"]
    with DB() as db:
        assert db.scalar(select(Document).where(Document.kb_id == first)) is None


def test_api_start_resumes_an_interrupted_bundle_import(admin_client, monkeypatch):
    client = admin_client
    monkeypatch.setattr("app.main.store_for", lambda cfg: SimpleNamespace(catalog={"files": []}))
    cfg = client.get("/api/admin/settings").json()
    cfg["bundle_path"] = "/test-bundle"
    assert client.put("/api/admin/settings", json=cfg).status_code == 200
    kb_id = client.post("/api/knowledge", json={"name": "Recoverable import"}).json()["id"]
    with DB() as db:
        user = db.scalar(select(User).where(User.role == "admin"))
        job = enqueue(db, SimpleNamespace(kb_id=kb_id, refresh=False), user)
        row = db.get(AppSetting, KEY)
        row.value = {**row.value, "status": "running"}
        db.commit()

    async def restart():
        runner = JobRunner()
        await runner.start()
        await runner.close()

    asyncio.run(restart())
    assert client.get("/api/admin/bundle/import").json() == {
        "id": job["id"], "kb_id": kb_id, "status": "complete", "count": 0,
    }


def test_api_processes_upload_without_a_worker_service(admin_client, monkeypatch):
    monkeypatch.setattr(settings, "on_demand_jobs", True)
    kb = admin_client.post("/api/knowledge", json={"name": "Native uploads"}).json()["id"]
    result = admin_client.post("/api/documents", data={"kb_id": kb},
                               files={"file": ("manual.txt", b"Pump maintenance instructions.", "text/plain")})
    assert result.status_code == 200, result.text
    ident = result.json()["id"]
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        result = admin_client.get("/api/documents/" + ident).json()
        if result["status"] == "ready":
            break
        time.sleep(.02)
    assert result["status"] == "ready" and result["chunk_count"] > 0


def test_tasks_finish_when_idle_and_registration_runs_once(monkeypatch):
    monkeypatch.setattr(settings, "on_demand_jobs", True)
    monkeypatch.setattr(settings, "v5_auto_register", True)
    monkeypatch.setattr(settings, "bundle_path", "configured-catalog")
    monkeypatch.setattr(settings, "qdrant_manifest", "configured-mapping")
    registrations = []
    monkeypatch.setattr("app.jobs.auto_register", lambda: registrations.append("once"))
    monkeypatch.setattr("app.jobs.recover_jobs", lambda: None)
    step = AsyncMock(side_effect=[True, False, False])
    scan = AsyncMock(return_value=False)
    monkeypatch.setattr("app.jobs.process_one", step)
    monkeypatch.setattr("app.jobs.sync_one", scan)
    async def run():
        runner = JobRunner()
        await runner.start()
        await runner.close()
        assert runner.task.done() and runner.registration.done()
        assert step.await_count == 2
        await asyncio.sleep(.05)
        assert step.await_count == 2
        runner.request()
        await runner.close()
        assert step.await_count == 3
    asyncio.run(run())
    assert registrations == ["once"]


def test_interrupted_jobs_are_recovered_for_next_on_demand_run(client, tmp_path):
    with DB() as db:
        kb = KnowledgeBase(name="Recoverable uploads", groups=[])
        db.add(kb)
        db.flush()
        doc = Document(kb_id=kb.id, title="Pending", filename="pending.txt", path=str(tmp_path / "pending.txt"),
                       status="processing", attributes={}, equipment=[])
        db.add(doc)
        db.flush()
        ident = doc.id
        db.add(Job(document_id=ident, status="processing"))
        db.commit()
    recover_jobs()
    with DB() as db:
        assert db.get(Document, ident).status == "queued"
        assert db.scalar(select(Job)).status == "queued"
