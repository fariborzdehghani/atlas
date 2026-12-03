import os, tempfile
from pathlib import Path

root = Path(tempfile.mkdtemp(prefix="atlas-tests-"))
os.environ["RAG_DATA_DIR"] = str(root)
integration_url = os.environ.get("RAG_TEST_POSTGRES_URL", "")
if integration_url:
    from sqlalchemy.engine import make_url

    assert make_url(integration_url).database.endswith("_integration"), (
        "Integration tests require a disposable database."
    )
os.environ["RAG_DATABASE_URL"] = integration_url or "sqlite:///" + str(root / "test.db")
os.environ["RAG_BASE_PATH"] = ""
os.environ["NEXT_PUBLIC_BASE_PATH"] = ""
os.environ["RAG_PUBLIC_URL"] = "http://testserver"
os.environ["RAG_SECURE_COOKIES"] = "false"
# Individual tests explicitly enable automatic processing when exercising it.
os.environ["RAG_ON_DEMAND_JOBS"] = "false"
os.environ.pop("RAG_SECRET_KEY", None)
os.environ["RAG_BOOTSTRAP_EMAIL"] = "admin@atlas.test"
os.environ["RAG_BOOTSTRAP_PASSWORD"] = "An-integration-passphrase-2026"
import pytest
from fastapi.testclient import TestClient
from app.db import Base, engine
from app.main import app


@pytest.fixture
def client():
    from unittest.mock import patch, AsyncMock
    from app.auth import _attempts

    _attempts.clear()
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    with patch("app.answer_evidence.complete", AsyncMock(return_value='{"supported":true,"issues":[]}')), \
            TestClient(app, base_url="http://testserver") as client:
        # Tests opt into provider fixtures explicitly; never call deployment APIs.
        from app.db import DB, AppSetting
        from app.providers import DEFAULTS
        import copy
        with DB() as db:
            db.add(AppSetting(key="runtime", value=copy.deepcopy(DEFAULTS)))
            db.commit()
        yield client


@pytest.fixture
def admin_client(client):
    r = client.post(
        "/api/auth/login",
        json={
            "email": "admin@atlas.test",
            "password": "An-integration-passphrase-2026",
        },
    )
    assert r.status_code == 200, r.text
    client.headers["X-CSRF-Token"] = r.json()["csrf"]
    return client


@pytest.fixture
def studio_enabled(monkeypatch):
    from app.config import settings

    monkeypatch.setattr(settings, "studio_enabled", True)
