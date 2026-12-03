import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, select

from app.auth import password_hash
from app.config import Settings, settings
from app.db import DB, Session, User
from app.main import app


def test_explicit_admin_bootstrap_and_existing_account_preservation(client, monkeypatch):
    for key in ("RAG_BOOTSTRAP_EMAIL", "RAG_BOOTSTRAP_USERNAME", "RAG_BOOTSTRAP_PASSWORD"):
        monkeypatch.delenv(key, raising=False)
    defaults = Settings(_env_file=None)
    assert defaults.bootstrap_username == "admin"
    assert defaults.bootstrap_password == ""
    for field in ("bootstrap_email", "bootstrap_username", "bootstrap_password"):
        monkeypatch.setattr(settings, field, getattr(defaults, field))
    monkeypatch.setattr(settings, "bootstrap_email", "")
    with DB() as db:
        db.execute(delete(Session))
        db.execute(delete(User))
        db.commit()
    with pytest.raises(RuntimeError, match="RAG_BOOTSTRAP_PASSWORD"):
        with TestClient(app, base_url="http://testserver"):
            pytest.fail("An empty database started without a bootstrap password")
    password = "An-atlas-bootstrap-password"
    monkeypatch.setattr(settings, "bootstrap_password", password)
    with TestClient(app, base_url="http://testserver") as fresh:
        result = fresh.post("/api/auth/login", json={"email": "admin", "password": password})
        assert result.status_code == 200
        assert result.json()["user"]["role"] == "admin"
    changed = password_hash("A-changed-administrator-password")
    with DB() as db:
        user = db.scalar(select(User))
        user.password_hash = changed
        db.commit()
    monkeypatch.setattr(settings, "bootstrap_password", "")
    with TestClient(app, base_url="http://testserver") as restarted:
        result = restarted.post("/api/auth/login", json={"email": "admin", "password": "A-changed-administrator-password"})
        assert result.status_code == 200
    with DB() as db:
        assert len(list(db.scalars(select(User)))) == 1
        assert db.scalar(select(User)).password_hash == changed
