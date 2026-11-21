"""Model C: dose-response difference-in-differences and event study (PRD §5.4).

Synthetic panels: 20 cities in 12 states with random state exposure
(``synthetic/panel.py``). Fast tests use 399 bootstrap draws and a few dozen
simulations with tolerances; ``@pytest.mark.slow`` versions use the defaults and the
exact thresholds (coverage >= 90%, null FPR <= 8%).

Measured power of the pre-trend test (8 weekly leads, 12 state clusters): ~0.33 at a
differential trend of 0.005 log/week/SD, ~0.77 at 0.01, ~1.0 at 0.015.
"""

import datetime as dt
import time

import numpy as np
import pandas as pd
import pytest
from synthetic.panel import GTA6_LAUNCH, STATES, PanelSpec, generate_panel, true_pct

from gta6fx.db.memory import memory_repos
from gta6fx.db.records import CityRecord, DailyCount, TrendsRecord
from gta6fx.models.did import DidConfig, DidFit, Panel, build_panel, event_weeks, fit_did
from gta6fx.transform.did_panel import load_did_panel
from gta6fx_contracts import DidResult, Verdict

SPEC = PanelSpec()
FAST = DidConfig(n_boot=399)


def fit(spec: PanelSpec, seed: int, config: DidConfig = FAST) -> DidFit:
    return fit_did(generate_panel(spec, seed), spec.launch, config)


# ------------------------------------------------------------------ event weeks


def test_weekly_event_weeks_around_a_thursday_launch() -> None:
    mondays = pd.date_range("2026-11-02", "2026-12-07", freq="W-MON")
    k = event_weeks(mondays, GTA6_LAUNCH, "weekly")
    # 11-02 -> -2, 11-09 -> -1 (ends 11-15), 11-16 contains the launch, 11-23 -> 0
    assert k.tolist() == [-2, -1, pd.NA, 0, 1, 2]


def test_weekly_event_weeks_for_a_monday_launch() -> None:
    mondays = pd.date_range("2026-11-09", "2026-11-30", freq="W-MON")
    assert event_weeks(mondays, dt.date(2026, 11, 23), "weekly").tolist() == [-2, -1, 0, 1]


def test_daily_event_weeks() -> None:
    days = pd.date_range("2026-11-11", "2026-11-26", freq="D")
    k = event_weeks(days, GTA6_LAUNCH, "daily").tolist()
    assert k[:8] == [-2] + [-1] * 7  # 11-11 is day -8
    assert k[8:15] == [0] * 7  # the launch day starts week 0
    assert k[15] == 1


def test_weekly_event_weeks_require_mondays() -> None:
    with pytest.raises(ValueError, match="Mondays"):
        event_weeks(pd.date_range("2026-11-03", periods=3, freq="7D"), GTA6_LAUNCH, "weekly")


# ------------------------------------------------------------------ panel construction


def _daily_rows(city: str, start: str, days: int, count: int = 3) -> list[DailyCount]:
    return [
        DailyCount(city, d.date(), "robbery", count)
        for d in pd.date_range(start, periods=days, freq="D")
    ]


def test_build_panel_weekly_inherits_exposure_and_excludes_null() -> None:
    rows = [
        *_daily_rows("austin", "2026-10-28", 21),  # Wed start: first partial week dropped
        *_daily_rows("dallas", "2026-11-02", 14, count=2),
        *_daily_rows("boston", "2026-11-02", 14),
        *_daily_rows("nowhere", "2026-11-02", 14),
    ]
    states = {"austin": "TX", "dallas": "TX", "boston": "MA"}  # nowhere: no state
    panel = build_panel(rows, states, {"TX": 0.8, "MA": None}, "weekly")
    f = panel.frame
    assert sorted(f["city"].unique()) == ["austin", "dallas"]  # MA has null exposure
    assert (f["exposure"] == 0.8).all()
    austin = f[f["city"] == "austin"]
    assert austin["period"].tolist() == [pd.Timestamp("2026-11-02"), pd.Timestamp("2026-11-09")]
    assert austin["count"].tolist() == [21.0, 21.0]
    assert panel.data_through == dt.date(2026, 11, 15)


def test_build_panel_daily_and_empty() -> None:
    panel = build_panel(_daily_rows("austin", "2026-11-02", 5), {"austin": "TX"}, {"TX": 1.0},
                        "daily")  # fmt: skip
    assert len(panel.frame) == 5
    assert panel.data_through == dt.date(2026, 11, 6)
    empty = build_panel([], {}, {})
    assert empty.frame.empty
    assert empty.data_through is None


def test_panel_rejects_duplicates_and_missing_columns() -> None:
    f = generate_panel(SPEC, 1).frame
    with pytest.raises(ValueError, match="duplicate"):
        Panel(pd.concat([f, f.head(1)]), "weekly")
    with pytest.raises(ValueError, match="missing"):
        Panel(f.drop(columns="exposure"), "weekly")


def test_load_did_panel_from_repositories() -> None:
    repos = memory_repos()
    fetched = dt.datetime(2026, 11, 30, tzinfo=dt.UTC)
    cities = [("austin", "TX"), ("boston", "MA"), ("denver", "CO"), ("old", "TX")]
    repos.cities.upsert(
        CityRecord(slug, slug.title(), st, "00", 0.0, 0.0, "socrata", included=slug != "old")
        for slug, st in cities
    )
    repos.trends.upsert(
        TrendsRecord("GTA6", "post", st, v, fetched) for st, v in (("TX", 80), ("MA", 40),
                                                                 ("CO", None))
    )  # fmt: skip
    repos.daily_counts.upsert(
        [r for slug, _ in cities for r in _daily_rows(slug, "2026-11-02", 14)]
    )
    panel = load_did_panel(repos, "GTA6", "robbery", dt.date(2026, 11, 1), dt.date(2026, 11, 30))
    f = panel.frame
    assert sorted(f["city"].unique()) == ["austin", "boston"]  # CO null, "old" not included
    z = f.groupby("state")["exposure"].first()
    assert z["TX"] == pytest.approx(1.0)  # (80 - 60) / 20
    assert z["MA"] == pytest.approx(-1.0)
    excluded = load_did_panel(repos, "GTA6", "robbery", dt.date(2026, 11, 1),
                              dt.date(2026, 11, 30), exclude=frozenset({"austin"}))  # fmt: skip
    assert excluded.frame["city"].unique().tolist() == ["boston"]


# ------------------------------------------------------------------ statistical behaviour

EFFECT = 0.05  # log change per SD of exposure (~5.1%)


@pytest.fixture(scope="module")
def effect_fits() -> list[DidFit]:
    return [fit(SPEC.with_(beta=EFFECT), 100 + i) for i in range(40)]


@pytest.fixture(scope="module")
def null_fits() -> list[DidFit]:
    return [fit(SPEC, 300 + i) for i in range(60)]


def _covers(r: DidFit, beta: float) -> bool:
    assert r.ci_low is not None
    assert r.ci_high is not None
    return r.ci_low <= true_pct(beta) <= r.ci_high


def test_recovers_dose_response_effect(effect_fits: list[DidFit]) -> None:
    assert all(r.verdict is not Verdict.insufficient_data for r in effect_fits)
    assert sum(_covers(r, EFFECT) for r in effect_fits) >= 35  # >= 87.5% (target 90%)
    est = [r.beta_pct_per_sd for r in effect_fits]
    assert np.mean(est) == pytest.approx(true_pct(EFFECT), abs=0.3)
    assert sum(r.verdict is Verdict.increase for r in effect_fits) >= 36  # power


def test_recovers_negative_effect() -> None:
    fits = [fit(SPEC.with_(beta=-EFFECT), 500 + i) for i in range(20)]
    assert sum(_covers(r, -EFFECT) for r in fits) >= 17
    assert sum(r.verdict is Verdict.decrease for r in fits) >= 17


def test_null_false_positive_rate(null_fits: list[DidFit]) -> None:
    false_pos = sum(r.verdict is not Verdict.no_detectable_change for r in null_fits)
    assert false_pos <= 5  # <= 8.3% of 60 (target 8%)
    assert sum(_covers(r, 0.0) for r in null_fits) >= 55


def test_pretrend_test_is_calibrated_under_the_null(null_fits: list[DidFit]) -> None:
    assert all(r.pretrend_p is not None for r in null_fits)
    assert sum(r.pretrend_p < 0.05 for r in null_fits) <= 6  # type: ignore[operator]


def test_injected_pretrend_is_detected() -> None:
    fits = [fit(SPEC.with_(gamma=0.015), 700 + i) for i in range(20)]
    detected = sum(r.pretrend_p is not None and r.pretrend_p < 0.05 for r in fits)
    assert detected >= 16  # "most sims"


def test_national_thanksgiving_shock_is_absorbed_exactly() -> None:
    """An additive (log1p-scale) shock hitting every city in the Thanksgiving week right
    after launch leaves beta unchanged: the date fixed effects absorb it."""
    panel = generate_panel(SPEC.with_(beta=EFFECT), 11)
    f = panel.frame.copy()
    week = f["period"] == pd.Timestamp("2026-11-23")
    f.loc[week, "count"] = (f.loc[week, "count"] + 1) * np.exp(0.5) - 1
    base = fit_did(panel, SPEC.launch, FAST)
    shocked = fit_did(Panel(f, "weekly"), SPEC.launch, FAST)
    assert shocked.beta == pytest.approx(base.beta, abs=1e-9)
    assert shocked.ci_low == base.ci_low
    assert shocked.ci_high == base.ci_high


def test_national_shock_in_the_generator_does_not_bias_beta() -> None:
    """A structural +50% national shock in the launch-adjacent week (multiplicative on the
    count mean, every city): estimates stay centred on the truth."""
    shocked = [fit(SPEC.with_(beta=EFFECT, national_shock=0.4), 900 + i) for i in range(20)]
    est = [r.beta_pct_per_sd for r in shocked]
    assert np.mean(est) == pytest.approx(true_pct(EFFECT), abs=0.3)
    assert sum(_covers(r, EFFECT) for r in shocked) >= 17


# ------------------------------------------------------------------ guards and contract


def test_fewer_than_8_states_is_insufficient() -> None:
    r = fit(SPEC.with_(n_states=7, n_cities=14), 1)
    assert r.verdict is Verdict.insufficient_data
    assert r.reason is not None
    assert "7 states" in r.reason
    out = r.to_contract()
    assert (out.beta_pct_per_sd, out.ci_low, out.ci_high) == (None, None, None)
    assert fit(SPEC.with_(n_states=8, n_cities=16), 1).verdict is not Verdict.insufficient_data


def test_null_exposure_cities_reduce_the_state_count() -> None:
    f = generate_panel(SPEC, 2).frame.copy()
    f.loc[f["state"].isin(STATES[:5]), "exposure"] = np.nan  # 7 states left
    r = fit_did(Panel(f, "weekly"), SPEC.launch, FAST)
    assert r.verdict is Verdict.insufficient_data
    assert r.n_states == 7


def test_no_post_period_or_constant_exposure_is_insufficient() -> None:
    f = generate_panel(SPEC, 3).frame
    pre_only = Panel(f[f["period"] < pd.Timestamp("2026-11-16")].copy(), "weekly")
    assert fit_did(pre_only, SPEC.launch, FAST).verdict is Verdict.insufficient_data
    flat = f.assign(exposure=1.0)
    r = fit_did(Panel(flat, "weekly"), SPEC.launch, FAST)
    assert r.verdict is Verdict.insufficient_data
    assert r.reason is not None
    assert "exposure" in r.reason


def test_bad_input_never_raises() -> None:
    f = generate_panel(SPEC, 4).frame.assign(count=-1.0)
    r = fit_did(Panel(f, "weekly"), SPEC.launch, FAST)
    assert r.verdict is Verdict.insufficient_data
    assert r.reason is not None


def test_contract_output_and_event_study_shape() -> None:
    r = fit(SPEC.with_(beta=EFFECT), 21)
    out = r.to_contract()
    assert isinstance(out, DidResult)
    DidResult.model_validate(out.model_dump())
    weeks = [p.week for p in out.event_study]
    assert weeks == list(range(-8, 13))  # leads -8..-1 (with the reference) and lags 0..12
    ref = next(p for p in out.event_study if p.week == -1)
    assert (ref.coef, ref.low, ref.high) == (0.0, 0.0, 0.0)
    assert out.n_cities == 20
    assert out.n_states == 12
    assert out.data_through == dt.date(2027, 2, 21)  # last Monday week + 6 days
    assert out.ci_low is not None
    assert out.beta_pct_per_sd is not None
    assert out.ci_low <= out.beta_pct_per_sd <= out.ci_high  # type: ignore[operator]
    assert r.n_obs == 20 * (len(pd.date_range(SPEC.start, "2027-02-15", freq="W-MON")) - 1)


def test_post_window_is_capped_at_the_last_lag() -> None:
    long = fit(SPEC.with_(post_weeks=30), 5)
    short = fit(SPEC.with_(post_weeks=13), 5)
    assert long.n_obs == short.n_obs  # rows after week 12 are dropped


def test_deterministic_with_seed() -> None:
    a, b = fit(SPEC.with_(beta=EFFECT), 8), fit(SPEC.with_(beta=EFFECT), 8)
    assert a == b
    c = fit_did(generate_panel(SPEC.with_(beta=EFFECT), 8), SPEC.launch, FAST.model_copy(
        update={"seed": 1}))  # fmt: skip
    assert c.beta == a.beta  # the estimate does not depend on the bootstrap seed


def test_daily_panel() -> None:
    rng = np.random.default_rng(0)
    days = pd.date_range("2024-07-01", "2027-02-10", freq="D")
    states = STATES[:10]
    z = dict(zip(states, np.linspace(-1.5, 1.5, 10), strict=True))
    rows = [
        DailyCount(f"c{i}", d.date(), "robbery", int(n))
        for i, st in enumerate(states)
        for d, n in zip(days, rng.poisson(30, len(days)), strict=True)
    ]
    panel = build_panel(rows, {f"c{i}": st for i, st in enumerate(states)}, z, "daily")
    r = fit_did(panel, GTA6_LAUNCH, FAST)
    assert r.verdict is not Verdict.insufficient_data, r.reason
    assert r.pretrend_p is not None
    r.to_contract()


def test_runtime_20_city_weekly_panel() -> None:
    panel = generate_panel(SPEC.with_(beta=EFFECT), 31)
    t0 = time.perf_counter()
    r = fit_did(panel, SPEC.launch)  # production defaults (999 bootstrap draws)
    assert time.perf_counter() - t0 < 10
    assert r.verdict is not Verdict.insufficient_data


# ------------------------------------------------------------------ full-size (slow)


@pytest.mark.slow
def test_coverage_and_fpr_slow() -> None:
    for beta in (-EFFECT, 0.0, EFFECT):
        fits = [fit(SPEC.with_(beta=beta), 20_000 + i, DidConfig()) for i in range(200)]
        assert sum(_covers(r, beta) for r in fits) / 200 >= 0.90, beta
        if beta == 0.0:
            fp = sum(r.verdict is not Verdict.no_detectable_change for r in fits)
            assert fp / 200 <= 0.08
            assert sum(r.pretrend_p < 0.05 for r in fits) / 200 <= 0.08  # type: ignore[operator]
