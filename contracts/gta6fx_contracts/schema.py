"""Build the committed JSON Schema documents from the pydantic models."""

import json
from typing import Any

from pydantic import BaseModel

from gta6fx_contracts.models import Manifest, ResultsBundle, SeriesFile

JSON_SCHEMA_DIALECT = "https://json-schema.org/draft/2020-12/schema"

#: file name -> root model. Order is the generation order.
SCHEMA_FILES: dict[str, type[BaseModel]] = {
    "results_bundle.schema.json": ResultsBundle,
    "series.schema.json": SeriesFile,
    "manifest.schema.json": Manifest,
}


def build_schema(model: type[BaseModel]) -> dict[str, Any]:
    """JSON Schema for what the pipeline *publishes* (serialization mode)."""
    schema = model.model_json_schema(mode="serialization")
    return {"$schema": JSON_SCHEMA_DIALECT, **schema}


def render_schemas() -> dict[str, str]:
    """Return ``{file name: canonical JSON text}`` for every published document."""
    return {
        name: json.dumps(build_schema(model), indent=2, sort_keys=True, ensure_ascii=False) + "\n"
        for name, model in SCHEMA_FILES.items()
    }
