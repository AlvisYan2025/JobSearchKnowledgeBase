"""Application settings.

Everything is read from environment variables prefixed with ``JOBKB_`` so the same
container image runs unchanged locally and on AWS. A ``.env`` file in the working
directory is honoured for local development.
"""

from functools import lru_cache
from typing import Literal

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy.engine import URL, make_url

Environment = Literal["local", "test", "dev", "prod"]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="JOBKB_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    env: Environment = "local"
    log_level: str = "INFO"
    log_format: Literal["json", "console"] = "json"

    # Interactive API docs are useful locally and on dev, and are switched off in prod.
    docs_enabled: bool = True

    # --- Database -----------------------------------------------------------
    # Either give a full URL, or the individual parts. The parts form exists because
    # AWS Secrets Manager hands out RDS credentials as separate fields.
    database_url: SecretStr | None = None
    db_host: str = "127.0.0.1"
    db_port: int = 5432
    db_name: str = "jobkb"
    db_user: str = "jobkb"
    db_password: SecretStr = SecretStr("jobkb-local")
    db_pool_size: int = 5
    db_max_overflow: int = 10
    db_echo: bool = False

    # --- Blob storage (document files) --------------------------------------
    # "filesystem" needs no other service; "s3" is Amazon S3 or anything compatible.
    blob_backend: Literal["filesystem", "s3"] = "filesystem"
    blob_fs_root: str = "./var/blobs"

    s3_bucket: str = "jobkb-documents"
    s3_region: str = "us-east-1"
    # Set for S3-compatible servers; leave unset for Amazon S3.
    s3_endpoint_url: str | None = None
    # The address clients should use in presigned URLs, when it differs from the above.
    s3_public_endpoint_url: str | None = None
    # Leave unset on AWS so the task's IAM role is used instead of static keys.
    s3_access_key_id: SecretStr | None = None
    s3_secret_access_key: SecretStr | None = None
    s3_force_path_style: bool = False
    # Local convenience only. On AWS the bucket is managed by Terraform.
    s3_auto_create_bucket: bool = False

    max_upload_bytes: int = 20 * 1024 * 1024
    presigned_url_ttl_seconds: int = 300

    # --- API behaviour ------------------------------------------------------
    # How long a stored Idempotency-Key response is replayed before the key can be reused.
    idempotency_ttl_hours: int = 24

    # --- Agent access (Model Context Protocol) -------------------------------
    # Serves the MCP endpoint at /mcp, next to the REST API and behind the same API keys.
    mcp_enabled: bool = True
    # Optional allow-lists for the Host and Origin headers of MCP requests, e.g.
    # ["kb.example.com"]. Empty means no check: every request needs an API key anyway.
    mcp_allowed_hosts: list[str] = []
    mcp_allowed_origins: list[str] = []
    # Only read by `jobkb mcp`, which serves a single user over stdio.
    api_key: SecretStr | None = None

    @property
    def is_production(self) -> bool:
        return self.env == "prod"

    @property
    def sqlalchemy_url(self) -> URL:
        """Connection URL for the async driver, with credentials safely escaped."""
        if self.database_url is not None:
            url = make_url(self.database_url.get_secret_value())
            if url.drivername in {"postgresql", "postgres"}:
                url = url.set(drivername="postgresql+asyncpg")
            return url
        return URL.create(
            "postgresql+asyncpg",
            username=self.db_user,
            password=self.db_password.get_secret_value(),
            host=self.db_host,
            port=self.db_port,
            database=self.db_name,
        )


@lru_cache
def get_settings() -> Settings:
    return Settings()
