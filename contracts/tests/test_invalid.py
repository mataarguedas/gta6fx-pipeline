"""Invalid documents must be rejected by the contract."""

import copy
from typing import Any

import pytest
from pydantic import ValidationError

from gta6fx_contracts import (
    DidResult,
    Effect,
    ItsEffect,
    PlaceboSummary,
    ResultsBundle,
    RtciBlock,
    SeriesFile,
)


def test_valid_effect_baseline(effect_kwargs: dict[str, Any]) -> None:
    Effect(**effect_kwargs)


@pytest.mark.parametrize(
    "override",
    [
        pytest.param({"ci_low": 2.0, "ci_high": -2.0}, id="interval-inverted"),
        pytest.param({"effect_pct": 5.0}, id="point-above-interval"),
        pytest.param({"effect_pct": -9.0}, id="point-below-interval"),
    ],
)
def test_interval_inversion_rejected(
    effect_kwargs: dict[str, Any], override: dict[str, Any]
) -> None:
    with pytest.raises(ValidationError, match="interval"):
        Effect(**{**effect_kwargs, **override})


@pytest.mark.parametrize(
    "override",
    [
        pytest.param(
            {"verdict": "increase", "placebo_p": 0.01, "q_value": 0.01}, id="increase-ci-spans-0"
        ),
        pytest.param(
            {"verdict": "decrease", "placebo_p": 0.01, "q_value": 0.01}, id="decrease-ci-spans-0"
        ),
        pytest.param(
            {"verdict": "increase", "effect_pct": -5.0, "ci_low": -8.0, "ci_high": -2.0,
             "placebo_p": 0.01, "q_value": 0.01},
            id="increase-with-negative-interval",
        ),
        pytest.param(
            {"verdict": "increase", "effect_pct": 5.0, "ci_low": 2.0, "ci_high": 8.0,
             "placebo_p": 0.01, "q_value": 0.2},
            id="increase-q-not-significant",
        ),
        pytest.param(
            {"verdict": "decrease", "effect_pct": -5.0, "ci_low": -8.0, "ci_high": -2.0,
             "placebo_p": 0.3, "q_value": 0.01},
            id="decrease-placebo-not-significant",
        ),
    ],
)  # fmt: skip
def test_verdict_interval_mismatch_rejected(
    effect_kwargs: dict[str, Any], override: dict[str, Any]
) -> None:
    with pytest.raises(ValidationError, match="verdict"):
        Effect(**{**effect_kwargs, **override})


def test_estimate_requires_numbers(effect_kwargs: dict[str, Any]) -> None:
    with pytest.raises(ValidationError, match="requires effect_pct"):
        Effect(**{**effect_kwargs, "effect_pct": None})
    with pytest.raises(ValidationError, match="placebo_p and q_value"):
        Effect(**{**effect_kwargs, "q_value": None})


def test_insufficient_data_allows_nulls_but_not_partial(effect_kwargs: dict[str, Any]) -> None:
    nulls = {"effect_pct": None, "ci_low": None, "ci_high": None, "placebo_p": None,
             "q_value": None, "methods_agree": None}  # fmt: skip
    Effect(**{**effect_kwargs, **nulls, "verdict": "insufficient_data"})
    with pytest.raises(ValidationError, match="all set or all null"):
        Effect(**{**effect_kwargs, **nulls, "verdict": "insufficient_data", "ci_low": -1.0})


@pytest.mark.parametrize("bad", [1.5, -0.1])
def test_probabilities_bounded(effect_kwargs: dict[str, Any], bad: float) -> None:
    with pytest.raises(ValidationError):
        Effect(**{**effect_kwargs, "placebo_p": bad})


def test_nan_rejected(effect_kwargs: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        Effect(**{**effect_kwargs, "effect_pct": float("nan")})


def test_its_interval_checked() -> None:
    with pytest.raises(ValidationError, match="interval"):
        ItsEffect(level_pct=3.0, ci_low=4.0, ci_high=5.0)


def test_unknown_offense_rejected(estimating: dict[str, Any]) -> None:
    bad = copy.deepcopy(estimating)
    bad["offenses"][0]["offense"] = "carjacking"
    with pytest.raises(ValidationError, match="offense"):
        ResultsBundle.model_validate(bad)


def test_unknown_field_rejected(estimating: dict[str, Any]) -> None:
    """extra='forbid' keeps incident-level fields from leaking into the bundle."""
    bad = copy.deepcopy(estimating)
    bad["cities"][0]["incident_address"] = "123 Main St"
    with pytest.raises(ValidationError, match="Extra inputs"):
        ResultsBundle.model_validate(bad)


def test_wrong_schema_version_rejected(estimating: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        ResultsBundle.model_validate({**estimating, "schema_version": "2.0.0"})


def test_estimating_requires_headline(estimating: dict[str, Any]) -> None:
    with pytest.raises(ValidationError, match="requires a headline"):
        ResultsBundle.model_validate({**estimating, "headline": None})


def test_estimating_requires_min_days(estimating: dict[str, Any]) -> None:
    with pytest.raises(ValidationError, match="min_days_required"):
        ResultsBundle.model_validate({**estimating, "days_post_launch": 20})


def test_collecting_must_not_carry_verdicts(
    collecting: dict[str, Any], estimating: dict[str, Any]
) -> None:
    with pytest.raises(ValidationError, match="must not have a headline"):
        ResultsBundle.model_validate({**collecting, "headline": estimating["headline"]})
    with pytest.raises(ValidationError, match="must not carry estimates"):
        ResultsBundle.model_validate({**collecting, "offenses": estimating["offenses"]})
    bad = copy.deepcopy(collecting)
    bad["cities"][0]["overall"] = estimating["cities"][0]["overall"]
    with pytest.raises(ValidationError, match="carries estimates"):
        ResultsBundle.model_validate(bad)


def test_collecting_day_count_below_minimum(collecting: dict[str, Any]) -> None:
    with pytest.raises(ValidationError, match="collecting requires"):
        ResultsBundle.model_validate({**collecting, "days_post_launch": 28})


def test_gtav_always_estimating(collecting: dict[str, Any]) -> None:
    with pytest.raises(ValidationError, match="GTA V"):
        ResultsBundle.model_validate({**collecting, "game": "GTAV"})


def test_duplicate_city_slugs_rejected(estimating: dict[str, Any]) -> None:
    bad = copy.deepcopy(estimating)
    bad["cities"].append(bad["cities"][0])
    with pytest.raises(ValidationError, match="unique"):
        ResultsBundle.model_validate(bad)


def test_rtci_available_requires_effect() -> None:
    with pytest.raises(ValidationError, match="rtci"):
        RtciBlock(available=True, effect=None)


def test_placebo_histogram_must_sum() -> None:
    with pytest.raises(ValidationError, match="sum"):
        PlaceboSummary.model_validate(
            {"fpr_model_a": 0.05, "n_placebos": 5,
             "histogram": [{"bin_low": 0, "bin_high": 1, "n": 2}]}
        )  # fmt: skip


def test_did_insufficient_must_not_carry_estimate(estimating: dict[str, Any]) -> None:
    did = {**estimating["did"], "verdict": "insufficient_data"}
    with pytest.raises(ValidationError, match="must not carry an estimate"):
        DidResult.model_validate(did)


def test_series_dates_strictly_increasing() -> None:
    pt = {"date": "2026-11-19", "observed": 10, "cf_mean": 10, "cf_low": 8, "cf_high": 12,
          "is_post": True, "is_lag_buffer": False}  # fmt: skip
    with pytest.raises(ValidationError, match="strictly increasing"):
        SeriesFile.model_validate([pt, pt])


def test_series_band_ordered() -> None:
    pt = {"date": "2026-11-19", "observed": 10, "cf_mean": 13, "cf_low": 8, "cf_high": 12,
          "is_post": True, "is_lag_buffer": False}  # fmt: skip
    with pytest.raises(ValidationError, match="interval"):
        SeriesFile.model_validate([pt])
