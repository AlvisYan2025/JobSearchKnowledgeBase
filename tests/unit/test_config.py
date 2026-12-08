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


def test_unknown_environment_is_rejected(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("JOBKB_ENV", "staging-typo")

    with pytest.raises(ValueError, match="env"):
        Settings(_env_file=None)
