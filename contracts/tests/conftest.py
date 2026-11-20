from datetime import date
from typing import Any

import pytest
from contract_paths import FIXTURES, load


@pytest.fixture
def effect_kwargs() -> dict[str, Any]:
    """A valid no_detectable_change Effect, as keyword arguments."""
    return {
        "effect_pct": -1.2,
        "ci_low": -3.8,
        "ci_high": 1.5,
        "verdict": "no_detectable_change",
        "placebo_p": 0.41,
        "q_value": 0.62,
        "methods_agree": True,
        "window_days": 56,
        "data_through": date(2027, 1, 13),
    }


@pytest.fixture
def estimating() -> dict[str, Any]:
    data: dict[str, Any] = load(FIXTURES / "bundle.estimating.json")
    return data


@pytest.fixture
def collecting() -> dict[str, Any]:
    data: dict[str, Any] = load(FIXTURES / "bundle.collecting.json")
    return data
