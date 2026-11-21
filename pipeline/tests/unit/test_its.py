"""Model B (ITS, negative binomial) on synthetic data with known effects (PRD §5.3).

Fast versions use 20-60 simulations with tolerances; ``@pytest.mark.slow`` versions
use 200-400 and the exact PRD thresholds (coverage >= 90%, null FPR <= 8%).
"""

import datetime as dt

import numpy as np
import pandas as pd
import pytest
from synthetic.generators import (
    HOMICIDE_LIKE,
    SyntheticSpec,
    generate_daily,
    generate_weekly,
)

from gta6fx.models.its import (
    ItsConfig,
    ItsResult,
    design,
    fit_its,
    independent_columns,
    infer_granularity,
)
from gta6fx.transform.calendar import make_features, make_weekly_features

SPEC = SyntheticSpec()
FEATURES = make_features(generate_daily(SPEC, 0).index)


def fit(effect: float, seed: int, spec: SyntheticSpec = SPEC) -> ItsResult:
    return fit_its(generate_daily(spec.with_(effect=effect), seed), FEATURES, spec.launch)


def covers(r: ItsResult, effect: float) -> bool:
    assert not r.failed, r.reason
    assert r.level_ci_low is not None
    assert r.level_ci_high is not None
    return r.level_ci_low <= 100 * effect <= r.level_ci_high


def significant(r: ItsResult) -> bool:
    assert r.level_ci_low is not None
    assert r.level_ci_high is not None
    return not r.level_ci_low <= 0 <= r.level_ci_high


# ---------------------------------------------------------------- statistical behaviour


@pytest.mark.parametrize("effect", [-0.10, 0.10])
def test_recovers_injected_effect(effect: float) -> None:
    hits = sum(covers(fit(effect, 1000 + s), effect) for s in range(20))
    assert hits >= 17  # >= 85% of 20 (target 90%, tolerance for few sims)


def test_null_false_positive_rate() -> None:
    fp = sum(significant(fit(0.0, 2000 + s)) for s in range(60))
    assert fp / 60 <= 0.10


@pytest.mark.parametrize("effect", [-0.25, 0.25])
def test_power_for_large_effects(effect: float) -> None:
    rs = [fit(effect, 3000 + s) for s in range(20)]
    detected = sum(
        significant(r) and np.sign(r.level_change_pct or 0) == np.sign(effect) for r in rs
    )
    assert detected >= 14


def test_point_estimate_is_unbiased_on_average() -> None:
    est = [fit(-0.10, 4000 + s).level_change_pct for s in range(20)]
    assert np.mean(est) == pytest.approx(-10.0, abs=3.0)


@pytest.mark.slow
@pytest.mark.parametrize("effect", [-0.10, 0.0, 0.10])
def test_coverage_slow(effect: float) -> None:
    hits = sum(covers(fit(effect, 10_000 + s), effect) for s in range(200))
    assert hits / 200 >= 0.90


@pytest.mark.slow
def test_null_false_positive_rate_slow() -> None:
    fp = sum(significant(fit(0.0, 20_000 + s)) for s in range(400))
    assert fp / 400 <= 0.08


@pytest.mark.slow
def test_null_with_autocorrelated_noise_slow() -> None:
    spec = SPEC.with_(ar_rho=0.5, ar_sd=0.08)
    fp = sum(significant(fit(0.0, 25_000 + s, spec)) for s in range(200))
    assert fp / 200 <= 0.10


# ---------------------------------------------------------------- holidays


HOLIDAY_SPIKE = SyntheticSpec(post_days=28, holidays={"thanksgiving": 1.0, "black_friday": 1.0})
HOLIDAY_FEATURES = make_features(generate_daily(HOLIDAY_SPIKE, 0).index)


def test_holiday_spike_after_launch_is_not_a_level_change() -> None:
    """Thanksgiving/Black Friday (a week after launch) spike x2.7; no real effect."""
    without = HOLIDAY_FEATURES[[c for c in HOLIDAY_FEATURES if not c.startswith("hol_")]]
    with_ok = without_fp = 0
    for s in range(20):
        y = generate_daily(HOLIDAY_SPIKE, 9000 + s)
        r_with = fit_its(y, HOLIDAY_FEATURES, HOLIDAY_SPIKE.launch)
        r_without = fit_its(y, without, HOLIDAY_SPIKE.launch)
        with_ok += covers(r_with, 0.0)
        without_fp += (r_without.level_ci_low or 0) > 0
    assert with_ok >= 18  # holiday features absorb the spike
    assert without_fp >= 14  # and without them it looks like an "increase"


# ---------------------------------------------------------------- weekly mode


def test_weekly_low_count_homicide_like() -> None:
    w = generate_weekly(HOMICIDE_LIKE, 1)
    feats = make_weekly_features(w.index)
    r = fit_its(w, feats, HOMICIDE_LIKE.launch)
    assert not r.failed, r.reason
    assert r.granularity == "weekly"
    assert r.n_excluded == 1  # the week containing launch day (Thu) straddles
    assert r.n_post >= 10
    assert r.level_ci_low is not None
    assert r.level_ci_low < r.level_change_pct < r.level_ci_high  # type: ignore[operator]


def test_weekly_null_fpr_and_no_failures() -> None:
    fp = failed = 0
    for s in range(40):
        w = generate_weekly(HOMICIDE_LIKE, 40_000 + s)
        r = fit_its(w, make_weekly_features(w.index), HOMICIDE_LIKE.launch)
        failed += r.failed
        fp += (not r.failed) and significant(r)
    assert failed == 0
    assert fp / 40 <= 0.125


@pytest.mark.slow
def test_weekly_null_fpr_slow() -> None:
    fp = 0
    for s in range(400):
        w = generate_weekly(HOMICIDE_LIKE, 40_000 + s)
        fp += significant(fit_its(w, make_weekly_features(w.index), HOMICIDE_LIKE.launch))
    assert fp / 400 <= 0.08


def test_weekly_collinear_holiday_columns_are_pruned() -> None:
    w = generate_weekly(HOMICIDE_LIKE, 5002)  # seed that was rank-deficient before pruning
    _y, x, _ = design(w, make_weekly_features(w.index), HOMICIDE_LIKE.launch, "weekly")
    assert np.linalg.matrix_rank(x.to_numpy()) == x.shape[1]
    assert {"const", "trend", "post", "slope"} <= set(x.columns)
    assert not fit_its(w, make_weekly_features(w.index), HOMICIDE_LIKE.launch).failed


# ---------------------------------------------------------------- outputs + diagnostics


def test_result_fields_and_diagnostics() -> None:
    r = fit(0.10, 7)
    assert not r.failed
    assert r.granularity == "daily"
    assert r.n_post == SPEC.post_days
    assert r.n_pre == (SPEC.launch - SPEC.start).days
    assert r.converged
    assert r.alpha_method == "mle"
    assert r.alpha == pytest.approx(SPEC.alpha, abs=0.02)
    assert r.pearson_dispersion == pytest.approx(1.0, abs=0.15)
    for lo, mid, hi in [
        (r.level_ci_low, r.level_change_pct, r.level_ci_high),
        (r.slope_ci_low, r.slope_change_pct_per_week, r.slope_ci_high),
    ]:
        assert lo is not None
        assert hi is not None
        assert lo < mid < hi  # type: ignore[operator]
    assert 0 <= (r.level_p_value or -1) <= 1
    assert r.model_dump(mode="json")["level_change_pct"] == r.level_change_pct


def test_deterministic() -> None:
    assert fit(0.05, 11) == fit(0.05, 11)


def test_hac_option_still_works() -> None:
    y = generate_daily(SPEC, 12)
    r = fit_its(y, FEATURES, SPEC.launch, ItsConfig(cov_type="HAC"))
    assert not r.failed
    assert r.cov_type == "HAC"


def test_profile_likelihood_fallback(monkeypatch: pytest.MonkeyPatch) -> None:
    import gta6fx.models.its as its

    monkeypatch.setattr(its, "_alpha_mle", lambda *a, **k: None)
    r = fit(0.0, 13)
    assert not r.failed
    assert r.alpha_method == "profile"
    assert r.alpha in ItsConfig().alpha_grid


# ---------------------------------------------------------------- failure handling (never raises)


def test_insufficient_data() -> None:
    y = generate_daily(SPEC, 1)
    short_post = y[: (SPEC.launch - SPEC.start).days + 3]
    r = fit_its(short_post, FEATURES, SPEC.launch)
    assert r.failed
    assert "insufficient" in (r.reason or "")
    short_pre = y[-120:]
    assert fit_its(short_pre, FEATURES, SPEC.launch).failed


def test_all_zero_and_bad_counts() -> None:
    y = generate_daily(SPEC, 1)
    assert fit_its(y * 0, FEATURES, SPEC.launch).reason == "all-zero series"
    assert "integers" in (fit_its(y + 0.5, FEATURES, SPEC.launch).reason or "")
    assert "integers" in (fit_its(-y, FEATURES, SPEC.launch).reason or "")


def test_bad_inputs_return_failed_results() -> None:
    y = generate_daily(SPEC, 1)
    gappy = y.drop(y.index[100])
    assert fit_its(gappy, FEATURES, SPEC.launch).failed  # not consecutive days
    assert fit_its(y.iloc[:1], FEATURES, SPEC.launch).failed
    assert fit_its(y, "not a frame", SPEC.launch).failed  # type: ignore[arg-type]


def test_non_convergence_is_a_flag_not_an_exception(monkeypatch: pytest.MonkeyPatch) -> None:
    import statsmodels.api as sm

    real = sm.GLM.fit

    def no_converge(self, *a, **k):  # type: ignore[no-untyped-def]
        res = real(self, *a, **k)
        res.converged = False
        return res

    monkeypatch.setattr(sm.GLM, "fit", no_converge)
    r = fit(0.0, 14)
    assert r.failed
    assert r.reason == "GLM did not converge"
    assert r.converged is False


def test_features_with_missing_rows_are_excluded() -> None:
    y = generate_daily(SPEC, 2)
    feats = FEATURES.copy()
    feats.iloc[10, 0] = np.nan
    r = fit_its(y, feats, SPEC.launch)
    assert not r.failed
    assert r.n_excluded == 1


def test_infer_granularity() -> None:
    assert infer_granularity(pd.date_range("2026-01-01", periods=5, freq="D")) == "daily"
    assert infer_granularity(pd.date_range("2026-01-05", periods=5, freq="W-MON")) == "weekly"
    with pytest.raises(ValueError, match="Monday"):
        infer_granularity(pd.date_range("2026-01-01", periods=5, freq="W-THU"))
    with pytest.raises(ValueError, match="two"):
        infer_granularity(pd.DatetimeIndex([dt.datetime(2026, 1, 1)]))


def test_independent_columns_keeps_protected_terms() -> None:
    x = pd.DataFrame(
        {"const": 1.0, "a": [1.0, 2, 3, 4], "b": [2.0, 4, 6, 8], "post": [0.0, 0, 1, 1]}
    )
    assert list(independent_columns(x, ("const", "post")).columns) == ["const", "a", "post"]
    with pytest.raises(ValueError, match="collinear"):
        independent_columns(x.assign(slope=x["post"] * 2), ("const", "post", "slope"))
