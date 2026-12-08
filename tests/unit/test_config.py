import pytest

from jobkb.config import Settings


def test_defaults_are_safe_for_local_use() -> None:
    settings = Settings(_env_file=None)

    assert settings.env == "local"
    assert settings.is_production is False


def test_values_come_from_prefixed_environment_variables(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("JOBKB_ENV", "prod")
    monkeypatch.setenv("JOBKB_LOG_LEVEL", "WARNING")
    monkeypatch.setenv("LOG_LEVEL", "DEBUG")  # unprefixed variables are ignored

    settings = Settings(_env_file=None)

    assert settings.is_production is True
    assert settings.log_level == "WARNING"


def test_database_url_is_built_from_parts_with_credentials_escaped(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("JOBKB_DB_HOST", "db.internal")
    monkeypatch.setenv("JOBKB_DB_USER", "app")
    monkeypatch.setenv("JOBKB_DB_PASSWORD", "p@ss/w:rd#1")
    monkeypatch.setenv("JOBKB_DB_NAME", "kb")

    url = Settings(_env_file=None).sqlalchemy_url

    assert url.drivername == "postgresql+asyncpg"
    assert (url.host, url.port, url.username, url.database) == ("db.internal", 5432, "app", "kb")
    assert url.password == "p@ss/w:rd#1"
    assert "p@ss/w:rd#1" not in str(url)  # masked when rendered, e.g. in logs


def test_full_database_url_takes_precedence_and_gets_the_async_driver(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("JOBKB_DATABASE_URL", "postgresql://u:pw@elsewhere:6543/other")
    monkeypatch.setenv("JOBKB_DB_HOST", "ignored")

    url = Settings(_env_file=None).sqlalchemy_url

    assert url.drivername == "postgresql+asyncpg"
    assert (url.host, url.port, url.database) == ("elsewhere", 6543, "other")


def test_secrets_are_not_exposed_by_repr(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("JOBKB_DB_PASSWORD", "super-secret")

    assert "super-secret" not in repr(Settings(_env_file=None))


def test_unknown_environment_is_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("JOBKB_ENV", "staging-typo")

    with pytest.raises(ValueError, match="env"):
        Settings(_env_file=None)
