"""Shared helpers for adapter tests (imported by test modules; not collected)."""

import random
from typing import Any
from urllib.parse import parse_qs, urlsplit

from gta6fx.config.registry import CityConfig
from gta6fx.ingest.http import HttpClient, HttpConfig


def http_client(max_retries: int = 2) -> HttpClient:
    return HttpClient(
        HttpConfig(max_retries=max_retries), sleep=lambda _s: None, rng=random.Random(0)
    )


def make_city(**overrides: Any) -> CityConfig:
    base: dict[str, Any] = {
        "slug": "testville",
        "name": "Testville",
        "state": "IL",
        "fips": "17",
        "lat": 41.0,
        "lon": -87.0,
        "timezone": "America/Chicago",
        "adapter": "socrata",
        "status": "verified",
        "dataset_ref": "data.example.gov/abcd-1234",
        "date_field": "occurred",
        "offense_field": "code",
        "id_field": "case_id",
        "history_start": "2020-01-01",
        "offense_map": [{"match": "120", "group": "robbery"}],
    }
    return CityConfig.model_validate({**base, **overrides})


def params_of(call: Any) -> dict[str, str]:
    return {k: v[0] for k, v in parse_qs(urlsplit(str(call.request.url)).query).items()}
