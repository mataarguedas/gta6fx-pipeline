from pathlib import Path

import pytest
from typer.testing import CliRunner

from gta6fx.cli import app
from gta6fx.contracts_export import (
    SCHEMA_DIR,
    ExportError,
    export_all,
    export_schemas,
    find_repo_root,
)
from gta6fx_contracts.schema import SCHEMA_FILES

runner = CliRunner()


@pytest.fixture
def fake_root(tmp_path: Path) -> Path:
    (tmp_path / "contracts").mkdir()
    (tmp_path / "pipeline").mkdir()
    return tmp_path


def test_find_repo_root_walks_up(fake_root: Path) -> None:
    nested = fake_root / "pipeline" / "src"
    nested.mkdir()
    assert find_repo_root(nested) == fake_root.resolve()


def test_find_repo_root_fails_outside_repo(tmp_path: Path) -> None:
    with pytest.raises(ExportError):
        find_repo_root(tmp_path)


def test_export_writes_then_is_idempotent(fake_root: Path) -> None:
    first = export_schemas(fake_root, check=False)
    assert {p.name for p in first.changed} == set(SCHEMA_FILES)
    for name in SCHEMA_FILES:
        assert (fake_root / SCHEMA_DIR / name).is_file()
    assert export_schemas(fake_root, check=False).changed == []


def test_check_mode_reports_without_writing(fake_root: Path) -> None:
    result = export_schemas(fake_root, check=True)
    assert len(result.changed) == len(SCHEMA_FILES)
    assert not (fake_root / SCHEMA_DIR / "results_bundle.schema.json").exists()


def test_check_mode_detects_drift(fake_root: Path) -> None:
    export_schemas(fake_root, check=False)
    target = fake_root / SCHEMA_DIR / "series.schema.json"
    target.write_text("{}\n")
    result = export_all(fake_root, check=True, web=False)
    assert [p.name for p in result.changed] == ["series.schema.json"]
    assert target.read_text() == "{}\n"


def test_cli_check_exit_codes(fake_root: Path) -> None:
    args = ["contracts", "export", "--no-web", "--root", str(fake_root)]
    stale = runner.invoke(app, [*args, "--check"])
    assert stale.exit_code == 1
    assert "out of date" in stale.output

    wrote = runner.invoke(app, args)
    assert wrote.exit_code == 0
    assert "wrote" in wrote.output

    fresh = runner.invoke(app, [*args, "--check"])
    assert fresh.exit_code == 0
    assert "up to date" in fresh.output


def test_cli_reports_missing_web_install(fake_root: Path) -> None:
    result = runner.invoke(app, ["contracts", "export", "--root", str(fake_root)])
    assert result.exit_code == 2
    assert "node_modules missing" in result.output
