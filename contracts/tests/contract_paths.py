"""Shared paths and loaders for contract tests (importable via pytest `pythonpath`)."""

import json
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]
FIXTURES = ROOT / "contracts" / "fixtures"
SCHEMA_DIR = ROOT / "contracts" / "schema"

BUNDLE_FIXTURES = sorted(
    p for p in FIXTURES.glob("*.json") if p.name.endswith("bundle.json") or "bundle." in p.name
)
# series/{scope}/... (GTA 6 estimating) plus {collecting,pre_launch,gtav}/series/{scope}/...
SERIES_FIXTURES = sorted([*FIXTURES.glob("series/*/*.json"), *FIXTURES.glob("*/series/*/*.json")])
MANIFEST_FIXTURES = sorted(FIXTURES.glob("manifest.*.json"))


def load(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))
