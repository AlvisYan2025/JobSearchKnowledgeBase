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

    # --- API behaviour ------------------------------------------------------
    # How long a stored Idempotency-Key response is replayed before the key can be reused.
    idempotency_ttl_hours: int = 24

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
