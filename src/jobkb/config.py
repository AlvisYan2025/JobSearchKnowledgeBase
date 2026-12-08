"""Application settings.

Everything is read from environment variables prefixed with ``JOBKB_`` so the same
container image runs unchanged locally and on AWS. A ``.env`` file in the working
directory is honoured for local development.
"""

from functools import lru_cache
from typing import Literal

from pydantic_settings import BaseSettings, SettingsConfigDict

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

    @property
    def is_production(self) -> bool:
        return self.env == "prod"


@lru_cache
def get_settings() -> Settings:
    return Settings()
