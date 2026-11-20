import pytest
from typer.testing import CliRunner

from gta6fx.cli import app
from gta6fx.config.settings import LOCAL_DATABASE_URL, Settings, normalize_database_url

ENV_KEYS = [
    "DATABASE_URL",
    "SOCRATA_APP_TOKEN",
    "FBI_API_KEY",
    "OPENAI_API_KEY",
    "OPENAI_MODEL",
    "OPENAI_MONTHLY_BUDGET_USD",
    "PUBLISH_DIR",
    "REVALIDATE_URL",
    "REVALIDATE_SECRET",
    "HEALTHCHECK_URL",
]


@pytest.fixture(autouse=True)
def clean_env(monkeypatch: pytest.MonkeyPatch, tmp_path: object) -> None:
    for key in ENV_KEYS:
        monkeypatch.delenv(key, raising=False)
    monkeypatch.chdir(tmp_path)  # type: ignore[arg-type]  # no stray .env


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("postgres://u:p@h:5432/d", "postgresql+psycopg://u:p@h:5432/d"),
        ("postgresql://u@h/d", "postgresql+psycopg://u@h/d"),
        ("postgresql+psycopg://u@h/d", "postgresql+psycopg://u@h/d"),
    ],
)
def test_normalize_database_url(raw: str, expected: str) -> None:
    assert normalize_database_url(raw) == expected


def test_defaults() -> None:
    s = Settings()
    assert s.database_url == LOCAL_DATABASE_URL
    assert s.openai_monthly_budget_usd == 0.50
    assert s.openai_api_key is None


def test_env_example_style_empty_values_become_none(monkeypatch: pytest.MonkeyPatch) -> None:
    for key in ENV_KEYS:
        monkeypatch.setenv(key, "")
    monkeypatch.setenv("OPENAI_MONTHLY_BUDGET_USD", "0.5")
    s = Settings()
    assert s.database_url == LOCAL_DATABASE_URL
    assert s.openai_api_key is None
    assert s.publish_dir is None
    assert s.revalidate_url is None


def test_secrets_never_render(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test-not-a-real-key")
    monkeypatch.setenv("REVALIDATE_SECRET", "shh-test-secret")
    s = Settings()
    assert s.openai_api_key is not None
    assert s.openai_api_key.get_secret_value() == "sk-test-not-a-real-key"
    for rendered in (repr(s), str(s), s.model_dump_json()):
        assert "sk-test-not-a-real-key" not in rendered
        assert "shh-test-secret" not in rendered


def test_db_cli_failure_does_not_leak_dsn() -> None:
    # Port 1 refuses connections immediately; the password must not be echoed.
    url = "postgresql+psycopg://user:hunter2-test-pw@127.0.0.1:1/nodb?connect_timeout=2"
    result = CliRunner().invoke(app, ["db", "current", "--database-url", url])
    assert result.exit_code == 1
    assert "hunter2-test-pw" not in result.output
    assert "database operation failed" in result.output


def test_db_help_lists_commands() -> None:
    result = CliRunner().invoke(app, ["db", "--help"])
    assert result.exit_code == 0
    for cmd in ("upgrade", "downgrade", "current"):
        assert cmd in result.output


def test_raw_dir_default_and_override(monkeypatch: pytest.MonkeyPatch) -> None:
    from pathlib import Path

    monkeypatch.setenv("RAW_DIR", "")
    assert Settings().raw_dir == Path("raw")
    monkeypatch.setenv("RAW_DIR", "/srv/raw")
    assert Settings().raw_dir == Path("/srv/raw")
