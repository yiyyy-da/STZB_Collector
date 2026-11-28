"""配置边界与凭据保护。"""

from pathlib import Path

import pytest
from pydantic import ValidationError

from stzb.core.config import Settings


def test_reads_prefixed_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("STZB_PORT", "8123")
    monkeypatch.setenv("STZB_DATABASE_URL", "")
    settings = Settings(_env_file=None)
    assert settings.port == 8123
    assert settings.database_url is None
    assert settings.migration_database_url is None


def test_dotenv_values_and_environment_precedence(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    env_file = tmp_path / ".env"
    env_file.write_text("STZB_PORT=8123\nSTZB_LOG_LEVEL=WARNING\n", encoding="utf-8")
    monkeypatch.setenv("STZB_PORT", "8124")
    settings = Settings(_env_file=env_file)
    assert settings.port == 8124
    assert settings.log_level == "WARNING"


@pytest.mark.parametrize(
    "url", ["sqlite:///test.db", "postgresql://user:password@host/db", "mysql+pymysql://host"]
)
def test_rejects_other_databases_and_missing_database(url: str) -> None:
    with pytest.raises(ValidationError):
        Settings(_env_file=None, database_url=url)


def test_secrets_not_in_repr_or_validation_error() -> None:
    url = "mysql+pymysql://app:unique-private-password@localhost/stzb_battle"
    settings = Settings(_env_file=None, database_url=url)
    assert "unique-private-password" not in repr(settings)
    assert "unique-private-password" not in settings.model_dump_json()
    with pytest.raises(ValidationError) as error:
        Settings(_env_file=None, database_url="invalid-unique-private-password")
    assert "unique-private-password" not in str(error.value)


@pytest.mark.parametrize("port", [0, 1023, 65536])
def test_rejects_invalid_listening_port(port: int) -> None:
    with pytest.raises(ValidationError):
        Settings(_env_file=None, port=port)
