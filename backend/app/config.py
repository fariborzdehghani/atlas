import os
from pathlib import Path
import re
from urllib.parse import urlsplit

from pydantic import Field, SecretStr, model_validator

from pydantic_settings import BaseSettings, SettingsConfigDict

PROJECT_ROOT = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="RAG_", env_file=os.environ.get("RAG_CONFIG_FILE", PROJECT_ROOT / ".env"), extra="ignore",
        hide_input_in_errors=True,
    )
    database_url: str = "postgresql+psycopg://atlas@127.0.0.1:5432/atlas"
    data_dir: Path = PROJECT_ROOT / "data"
    public_url: str = "http://localhost:3000"
    base_path: str | None = None
    frontend_base_path: str | None = Field(
        default=None, validation_alias="NEXT_PUBLIC_BASE_PATH"
    )
    secret_key: str = ""
    secure_cookies: bool = False
    serve_frontend: bool = False
    session_days: int = 7
    max_upload_mb: int = 50
    # Optional server-configured Marker endpoint for native scanned PDF uploads.
    marker_api_url: str = ""
    marker_api_key: SecretStr = SecretStr("")
    marker_timeout_seconds: int = Field(default=300, ge=1, le=900)
    bootstrap_username: str = "admin"
    bootstrap_password: str = ""
    bootstrap_name: str = "مدیر سامانه"
    # Model connections are configured independently for each instance.
    llm_base_url: str = ""
    llm_model: str = ""
    llm_api_key: str = ""
    embedding_base_url: str = ""
    embedding_model: str = ""
    embedding_api_key: str = ""
    embedding_query_prefix: str = r"Instruct: Given a web search query, retrieve relevant passages that answer the query\n Query:"
    bundle_path: str = ""
    # Optional existing asset tree, independent of the V5 catalog/Knowledge path.
    assets_path: str = ""
    qdrant_url: str = ""
    qdrant_api_key: str = ""
    qdrant_read_only: bool = True
    # Read-only source metadata access; never used to upload or reindex.
    openwebui_url: str = ""
    openwebui_api_key: str = ""
    # Explicit, hash-bound mapping of existing vectors to V5 catalog files.
    qdrant_manifest: str = ""
    v5_auto_register: bool = True
    v5_library_name: str = "Technical V5"
    # Optional explicit adoption of an existing Atlas library.
    v5_library_id: str = ""
    # Run finite ingestion tasks inside the API when work is queued.
    on_demand_jobs: bool = True
    studio_enabled: bool = False
    erp_sql_enabled: bool = False
    erp_sql_server: str = ""
    erp_sql_database: str = ""
    erp_sql_username: str = ""
    erp_sql_password: SecretStr = SecretStr("")
    erp_sql_trust_server_certificate: bool = False

    @model_validator(mode="after")
    def validate_erp_connection(self):
        if self.erp_sql_enabled and not all((
            self.erp_sql_server.strip(), self.erp_sql_database.strip(),
            self.erp_sql_username.strip(), self.erp_sql_password.get_secret_value(),
        )):
            raise ValueError("ERP SQL requires RAG_ERP_SQL_SERVER, RAG_ERP_SQL_DATABASE, "
                             "RAG_ERP_SQL_USERNAME and RAG_ERP_SQL_PASSWORD")
        return self

    @model_validator(mode="after")
    def validate_public_location(self):
        url = urlsplit(self.public_url)
        if (
            url.scheme not in {"http", "https"} or not url.hostname
            or url.username or url.password or url.query or url.fragment
        ):
            raise ValueError("RAG_PUBLIC_URL must be an HTTP(S) application URL")
        # Accessing port also rejects malformed port values.
        url.port
        path = normalize_base_path(url.path)
        base = path if self.base_path is None else normalize_base_path(self.base_path)
        if path != base:
            raise ValueError("RAG_PUBLIC_URL path must match RAG_BASE_PATH")
        if (
            self.frontend_base_path is not None
            and normalize_base_path(self.frontend_base_path) != base
        ):
            raise ValueError("NEXT_PUBLIC_BASE_PATH must match RAG_BASE_PATH")
        self.base_path = base
        self.public_url = self.public_origin + base
        return self

    @property
    def public_origin(self):
        url = urlsplit(self.public_url)
        return origin(f"{url.scheme}://{url.netloc}")

    @property
    def cookie_path(self):
        return (self.base_path or "") + "/"

    def public_path(self, path):
        return (self.base_path or "") + "/" + path.lstrip("/")


def normalize_base_path(value):
    value = value.rstrip("/")
    if value and (
        not re.fullmatch(r"(?:/[A-Za-z0-9._~-]+)+", value)
        or any(part in {".", ".."} for part in value.split("/"))
    ):
        raise ValueError("Base path must contain URL-safe path segments without empty or dot segments")
    return value


def origin(value):
    url = urlsplit(value)
    if (
        url.scheme not in {"http", "https"} or not url.hostname or url.username
        or url.password or url.path not in {"", "/"} or url.query or url.fragment
    ):
        raise ValueError("Invalid HTTP origin")
    host = url.hostname.lower().encode("idna").decode("ascii")
    if ":" in host:
        host = "[" + host + "]"
    port = url.port
    suffix = f":{port}" if port is not None and port != {"http": 80, "https": 443}[url.scheme] else ""
    return f"{url.scheme}://{host}{suffix}"


settings = Settings()
settings.data_dir.mkdir(parents=True, exist_ok=True)
if not settings.secret_key:
    # Local development only; production install provides an external secret.
    key_file = settings.data_dir / ".encryption-key"
    if not key_file.exists():
        from cryptography.fernet import Fernet

        key_file.write_text(Fernet.generate_key().decode())
        key_file.chmod(0o600)
    settings.secret_key = key_file.read_text().strip()
