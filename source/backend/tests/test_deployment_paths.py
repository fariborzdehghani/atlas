"""Deployment defaults remain local to the checkout across working directories."""
from pathlib import Path
from sqlalchemy.engine import make_url

from app.config import PROJECT_ROOT, Settings


def test_defaults_and_dotenv_live_in_project_root(monkeypatch, tmp_path):
    monkeypatch.delenv("RAG_DATA_DIR", raising=False)
    monkeypatch.delenv("RAG_DATABASE_URL", raising=False)
    monkeypatch.chdir(tmp_path)
    cfg = Settings(_env_file=None)
    assert cfg.data_dir == PROJECT_ROOT / "data"
    database = make_url(cfg.database_url)
    assert database.drivername == "postgresql+psycopg"
    assert database.database == "atlas"
    assert Path(Settings.model_config["env_file"]) == PROJECT_ROOT / ".env"
