"""`gta6fx contracts export`: JSON Schema -> TypeScript types + Zod (PRD §8.1)."""

import filecmp
import shutil
import subprocess
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

from gta6fx_contracts.schema import render_schemas

SCHEMA_DIR = Path("contracts/schema")
WEB_DIR = Path("apps/web")
GENERATED_DIR = WEB_DIR / "lib/generated"
GENERATOR_SCRIPT = Path("scripts/gen-contracts.mjs")  # relative to WEB_DIR
GENERATED_FILES = ("types.ts", "zod.ts")


class ExportError(RuntimeError):
    """Raised when the web generator cannot run."""


@dataclass
class ExportResult:
    changed: list[Path] = field(default_factory=list)


def find_repo_root(start: Path | None = None) -> Path:
    """Walk up from ``start`` to the directory holding ``contracts/`` and ``pipeline/``."""
    here = (start or Path.cwd()).resolve()
    for candidate in (here, *here.parents):
        if (candidate / "contracts").is_dir() and (candidate / "pipeline").is_dir():
            return candidate
    raise ExportError(f"could not find the repository root above {here}")


def export_schemas(root: Path, *, check: bool) -> ExportResult:
    """Write (or, with ``check``, compare) the JSON Schema files."""
    result = ExportResult()
    schema_dir = root / SCHEMA_DIR
    schema_dir.mkdir(parents=True, exist_ok=True)
    for name, text in render_schemas().items():
        path = schema_dir / name
        current = path.read_text(encoding="utf-8") if path.exists() else None
        if current != text:
            result.changed.append(path.relative_to(root))
            if not check:
                path.write_text(text, encoding="utf-8")
    return result


def _run_generator(root: Path, out_dir: Path) -> None:
    web = root / WEB_DIR
    if not (web / "node_modules").is_dir():
        raise ExportError("apps/web/node_modules missing: run `pnpm -C apps/web install` first")
    node = shutil.which("node")
    if node is None:
        raise ExportError("node is not on PATH")
    proc = subprocess.run(  # fixed argv, no shell
        [
            node,
            str(GENERATOR_SCRIPT),
            "--schema-dir",
            str(root / SCHEMA_DIR),
            "--out-dir",
            str(out_dir),
        ],
        cwd=web,
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode != 0:
        raise ExportError(f"web type generator failed:\n{proc.stderr.strip()}")


def export_web_types(root: Path, *, check: bool) -> ExportResult:
    """Generate ``lib/generated/{types,zod}.ts`` from the schema files on disk."""
    result = ExportResult()
    target = root / GENERATED_DIR
    with tempfile.TemporaryDirectory(prefix="gta6fx-contracts-") as tmp:
        tmp_dir = Path(tmp)
        _run_generator(root, tmp_dir)
        for name in GENERATED_FILES:
            fresh, existing = tmp_dir / name, target / name
            if not existing.exists() or not filecmp.cmp(fresh, existing, shallow=False):
                result.changed.append(existing.relative_to(root))
                if not check:
                    target.mkdir(parents=True, exist_ok=True)
                    shutil.copyfile(fresh, existing)
    return result


def export_all(root: Path, *, check: bool, web: bool = True) -> ExportResult:
    result = export_schemas(root, check=check)
    if web:
        if check and result.changed:
            # Web types derive from the on-disk schema, which is already stale.
            return result
        result.changed.extend(export_web_types(root, check=check).changed)
    return result
