"""Model A (structural time-series counterfactual) on synthetic data (PRD §5.2).

Fast statistical tests use a 2.4-year history, 16 simulations per effect, and run in a
process pool; ``@pytest.mark.slow`` versions use the production-length history
(2021-07 onward), 200 simulations, and the exact thresholds (coverage >= 90%,
null FPR <= 8%) plus the < 3 s runtime target.
"""

import datetime as dt
import time
from collections.abc import Iterator
from concurrent.futures import Executor

import numpy as np
import pandas as pd
import pytest
from synthetic.generators import HOMICIDE_LIKE, SyntheticSpec, generate_daily, generate_weekly
from synthetic.runners import make_pool, run_bsts

from gta6fx.models.bsts import BstsConfig, BstsResult, fit_bsts
from gta6fx.transform.calendar import make_features, make_weekly_features
from gta6fx_contracts import SeriesPoint

FAST_START = dt.date(2024, 7, 1)
SPEC = SyntheticSpec(start=FAST_START)
FAST = BstsConfig(n_sims=400)


def fit(effect: float = 0.0, seed: int = 1, spec: SyntheticSpec = SPEC) -> BstsResult:
    y = generate_daily(spec.with_(effect=effect), seed)
    return fit_bsts(y, make_features(y.index), spec.launch, FAST)


# ---------------------------------------------------------------- statistical behaviour


@pytest.fixture(scope="module")
def pool() -> Iterator[Executor]:
    with make_pool() as p:
        yield p


@pytest.fixture(scope="module")
def fast_sims(pool: Executor) -> dict[float, list]:  # type: ignore[type-arg]
    out = run_bsts([-0.10, 0.0, 0.10], range(100, 116), start=FAST_START, n_sims=400, pool=pool)
    assert not any(o.failed for o in out)
    return {e: [o for o in out if o.effect == e] for e in (-0.10, 0.0, 0.10)}


@pytest.mark.parametrize("effect", [-0.10, 0.0, 0.10])
def test_coverage_of_injected_effects(fast_sims: dict, effect: float) -> None:  # type: ignore[type-arg]
    hits = sum(o.covers() for o in fast_sims[effect])
    assert hits >= 14  # >= 87.5% of 16 (target 90%, tolerance for few sims)


def test_null_false_positive_rate(fast_sims: dict) -> None:  # type: ignore[type-arg]
    assert sum(o.significant() for o in fast_sims[0.0]) <= 2


def test_estimates_are_unbiased_and_effects_detected(fast_sims: dict) -> None:  # type: ignore[type-arg]
    for effect in (-0.10, 0.10):
        est = [o.estimate for o in fast_sims[effect]]
        assert np.mean(est) == pytest.approx(100 * effect, abs=2.5)
        detected = sum(
            o.significant() and np.sign(o.estimate) == np.sign(effect) for o in fast_sims[effect]
        )
        assert detected >= 8  # power ~0.8 at 10% with full history; lower with 2.4 years


@pytest.mark.slow
def test_coverage_and_fpr_slow() -> None:
    out = run_bsts([-0.10, 0.0, 0.10], range(70_000, 70_200), start=dt.date(2021, 7, 1))
    assert not any(o.failed for o in out)
    for effect in (-0.10, 0.0, 0.10):
        group = [o for o in out if o.effect == effect]
        assert sum(o.covers() for o in group) / len(group) >= 0.90, effect
    null = [o for o in out if o.effect == 0.0]
    assert sum(o.significant() for o in null) / len(null) <= 0.08


def test_interval_shrinks_as_post_period_lengthens(pool: Executor) -> None:
    kw = {"start": FAST_START, "n_sims": 400, "pool": pool}
    w28 = run_bsts([0.0], range(200, 208), post_days=28, **kw)  # type: ignore[arg-type]
    w84 = run_bsts([0.0], range(200, 208), post_days=84, **kw)  # type: ignore[arg-type]
    widths28 = [o.high - o.low for o in w28]  # type: ignore[operator]
    widths84 = [o.high - o.low for o in w84]  # type: ignore[operator]
    assert np.median(widths84) < np.median(widths28)
    assert sum(b < a for a, b in zip(widths28, widths84, strict=True)) >= 7


# ---------------------------------------------------------------- outputs


def test_result_fields_and_published_series() -> None:
    r = fit(-0.10, 7)
    assert not r.failed, r.reason
    assert r.granularity == "daily"
    assert r.converged
    assert r.n_post == SPEC.post_days
    assert r.n_pre == (SPEC.launch - SPEC.start).days
    assert {"sigma2.irregular", "sigma2.level", "sigma2.trend", "sigma2.seasonal"} == set(r.params)
    for lo, mid, hi in [
        (r.rel_ci_low, r.relative_effect_pct, r.rel_ci_high),
        (r.avg_ci_low, r.average_effect, r.avg_ci_high),
        (r.cum_ci_low, r.cumulative_effect, r.cum_ci_high),
    ]:
        assert lo is not None
        assert hi is not None
        assert lo <= mid <= hi  # type: ignore[operator]
    assert r.cumulative_effect == pytest.approx(r.average_effect * r.n_post)  # type: ignore[operator]
    assert r.observed_total == pytest.approx(r.cf_total + r.cumulative_effect)  # type: ignore[operator]
    assert 0 <= (r.tail_probability or -1) <= 0.5
    assert r.p_value == pytest.approx(min(1.0, 2 * r.tail_probability))  # type: ignore[operator]

    dates = [p.date for p in r.series]
    assert dates == [SPEC.start + dt.timedelta(days=i) for i in range(len(dates))]  # no gaps
    assert len(dates) == r.n_pre + r.n_post
    assert all(p.is_post == (p.date >= SPEC.launch) for p in r.series)
    assert not any(p.is_lag_buffer for p in r.series)
    banded = [p for p in r.series if p.cf_mean is not None]
    assert all(p.cf_low >= 0 for p in banded)  # type: ignore[operator]
    assert all(p.is_post or p.cf_mean is not None for p in r.series[60:])  # burn-in only
    post = [p for p in r.series if p.is_post]
    assert all(p.cf_mean is not None for p in post)
    # each point is a valid contract object
    assert all(SeriesPoint.model_validate(p.model_dump()) == p for p in r.series[-5:])


def test_counterfactual_is_non_negative_for_low_counts() -> None:
    spec = SPEC.with_(base_mean=0.6, holidays={}, alpha=0.2)
    r = fit(0.0, 3, spec)
    assert not r.failed, r.reason
    assert all((p.cf_low or 0) >= 0 for p in r.series)
    assert all((p.cf_mean or 0) >= 0 for p in r.series)


def test_deterministic_with_seed() -> None:
    assert fit(0.05, 11) == fit(0.05, 11)
    y = generate_daily(SPEC, 11)
    other = fit_bsts(y, make_features(y.index), SPEC.launch, BstsConfig(n_sims=400, seed=99))
    assert other.rel_ci_low != fit(0.0, 11).rel_ci_low


def test_weekly_mode() -> None:
    w = generate_weekly(HOMICIDE_LIKE.with_(start=dt.date(2022, 1, 3)), 4)
    r = fit_bsts(w, make_weekly_features(w.index), HOMICIDE_LIKE.launch, FAST)
    assert not r.failed, r.reason
    assert r.granularity == "weekly"
    assert "sigma2.seasonal" not in r.params
    assert r.n_excluded == 1  # launch week straddles
    assert all(p.date.weekday() == 0 for p in r.series)
    assert r.rel_ci_low < r.relative_effect_pct < r.rel_ci_high  # type: ignore[operator]


def test_collecting_mode_with_few_post_days() -> None:
    spec = SPEC.with_(post_days=5)
    r = fit(0.0, 5, spec)
    assert not r.failed
    assert r.n_post == 5


def test_local_level_option() -> None:
    y = generate_daily(SPEC, 6)
    r = fit_bsts(
        y, make_features(y.index), SPEC.launch, BstsConfig(n_sims=400, trend="local level")
    )
    assert not r.failed
    assert "sigma2.trend" not in r.params


# ---------------------------------------------------------------- failures never raise


def test_insufficient_data_and_bad_counts() -> None:
    y = generate_daily(SPEC, 1)
    feats = make_features(y.index)
    pre_only = y[y.index < pd.Timestamp(SPEC.launch)]
    assert "insufficient" in (fit_bsts(pre_only, feats, SPEC.launch, FAST).reason or "")
    assert "insufficient" in (fit_bsts(y[-120:], feats, SPEC.launch, FAST).reason or "")
    assert fit_bsts(y * 0, feats, SPEC.launch, FAST).reason == "all-zero pre-period"
    assert "integers" in (fit_bsts(y + 0.5, feats, SPEC.launch, FAST).reason or "")
    assert fit_bsts(y.drop(y.index[50]), feats, SPEC.launch, FAST).failed
    assert fit_bsts(y, "nope", SPEC.launch, FAST).failed  # type: ignore[arg-type]


def test_non_convergence_is_a_flag(monkeypatch: pytest.MonkeyPatch) -> None:
    import gta6fx.models.bsts as bsts

    real = bsts._fit_uc
    monkeypatch.setattr(bsts, "_fit_uc", lambda *a, **k: (real(*a, **k)[0], False))
    r = fit(0.0, 2)
    assert r.failed
    assert r.reason == "MLE did not converge"
    assert r.params


@pytest.mark.slow
def test_runtime_under_three_seconds_for_five_years() -> None:
    spec = SyntheticSpec(start=dt.date(2021, 7, 1))
    y = generate_daily(spec, 8)
    feats = make_features(y.index)
    t0 = time.perf_counter()
    r = fit_bsts(y, feats, spec.launch)
    elapsed = time.perf_counter() - t0
    assert not r.failed
    assert elapsed < 3.0, f"{elapsed:.2f}s"
