"""The committed JSON Schema must match the pydantic models (no Node needed)."""

import pytest
from contract_paths import SCHEMA_DIR

from gta6fx_contracts.schema import SCHEMA_FILES, render_schemas


@pytest.mark.parametrize("name", list(SCHEMA_FILES))
def test_committed_schema_is_current(name: str) -> None:
    committed = (SCHEMA_DIR / name).read_text(encoding="utf-8")
    assert committed == render_schemas()[name], (
        f"{name} is stale: run `uv run gta6fx contracts export`"
    )


def test_schema_declares_dialect_and_forbids_extras() -> None:
    rendered = render_schemas()["results_bundle.schema.json"]
    assert '"$schema": "https://json-schema.org/draft/2020-12/schema"' in rendered
    assert '"additionalProperties": false' in rendered
