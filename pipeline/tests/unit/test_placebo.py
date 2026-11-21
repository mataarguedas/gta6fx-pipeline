"""Placebo dates, placebo Model A runs, p-values, histogram, false-positive rate (PRD §5.5)."""

import datetime as dt
import itertools

import pytest
from synthetic.generators import GTA6_LAUNCH, SyntheticSpec, generate_daily, generate_weekly

from gta6fx.models.bsts import BstsConfig
from gta6fx.models.placebo import (
    PlaceboConfig,
    PlaceboDate,
    PlaceboOutcome,
    false_positive_rate,
    histogram,
    placebo_dates,
    placebo_p_value,
    placebo_summary,
    run_placebos,
)
from gta6fx.transform.calendar import make_features, make_weekly_features
from gta6fx_contracts import PlaceboSummary

TRAIN_START = dt.date(2021, 7, 1)
GTAV_LAUNCH = dt.date(2013, 9, 17)

# ------------------------------------------------------------------ dates


@pytest.mark.parametrize("post_days", [28, 56, 84])
@pytest.mark.parametrize("seed", [0, 1, 7])
def test_default_dates_respect_exclusion_and_lead(post_days: int, seed: int) -> None:
    cfg = PlaceboConfig(seed=seed)
    dates = placebo_dates(GTA6_LAUNCH, TRAIN_START, post_days, cfg)
    assert len(dates) == 24  # 4 calendar + 20 random
    assert [d.date for d in dates if d.kind == "calendar"] == [
        dt.date(y, 11, 19) for y in (2022, 2023, 2024, 2025)
    ]
    for d in dates:
        window_end = d.date + dt.timedelta(days=post_days - 1)
        assert (GTA6_LAUNCH - d.date).days > 60  # never within 60 days of the launch
        assert (GTA6_LAUNCH - window_end).days > 60  # nor is its post window
        assert (d.date - TRAIN_START).days >= cfg.min_lead_days  # enough lead
    assert dates == sorted(dates)
    assert len({d.date for d in dates}) == len(dates)


def test_random_dates_keep_min_gap() -> None:
    dates = placebo_dates(GTA6_LAUNCH, TRAIN_START, 84, PlaceboConfig(min_gap_days=14))
    days = sorted(d.date for d in dates)
    assert all((b - a).days >= 14 for a, b in itertools.pairwise(days))


def test_dates_are_deterministic_with_seed() -> None:
    a = placebo_dates(GTA6_LAUNCH, TRAIN_START, 84, PlaceboConfig(seed=3))
    b = placebo_dates(GTA6_LAUNCH, TRAIN_START, 84, PlaceboConfig(seed=3))
    c = placebo_dates(GTA6_LAUNCH, TRAIN_START, 84, PlaceboConfig(seed=4))
    assert a == b
    assert [d for d in a if d.kind == "random"] != [d for d in c if d.kind == "random"]
    assert [d for d in a if d.kind == "calendar"] == [d for d in c if d.kind == "calendar"]


def test_calendar_dates_without_enough_lead_are_skipped() -> None:
    dates = placebo_dates(GTA6_LAUNCH, dt.date(2023, 1, 1), 84, PlaceboConfig(n_random=0))
    # 2022 is before the data, 2023-11-19 has only 322 days of lead
    assert [d.date for d in dates] == [dt.date(2024, 11, 19), dt.date(2025, 11, 19)]


def test_gtav_dates() -> None:
    cfg = PlaceboConfig(calendar_years=(2010, 2011, 2012), n_random=5)
    dates = placebo_dates(GTAV_LAUNCH, dt.date(2011, 1, 1), 84, cfg)
    assert [d.date for d in dates if d.kind == "calendar"] == [dt.date(2012, 9, 17)]
    assert len([d for d in dates if d.kind == "random"]) == 5


def test_leap_day_launch_maps_to_feb_28() -> None:
    cfg = PlaceboConfig(calendar_years=(2021, 2022), n_random=0, min_lead_days=28)
    dates = placebo_dates(dt.date(2024, 2, 29), dt.date(2020, 1, 1), 28, cfg)
    assert [d.date for d in dates] == [dt.date(2021, 2, 28), dt.date(2022, 2, 28)]


def test_no_room_gives_no_dates() -> None:
    assert placebo_dates(GTA6_LAUNCH, dt.date(2026, 1, 1), 84) == []


def test_invalid_post_days() -> None:
    with pytest.raises(ValueError, match="post_days"):
        placebo_dates(GTA6_LAUNCH, TRAIN_START, 0)


# ------------------------------------------------------------------ p-value, FPR, histogram


def test_placebo_p_value() -> None:
    # |placebo| >= |5|: -6 and 7 -> (1 + 2) / (1 + 4)
    assert placebo_p_value(5.0, [1.0, -6.0, 7.0, 2.0]) == pytest.approx(0.6)
    assert placebo_p_value(-5.0, [1.0, -6.0, 7.0, 2.0]) == pytest.approx(0.6)  # symmetric
    assert placebo_p_value(50.0, [1.0] * 24) == pytest.approx(1 / 25)  # never 0
    assert placebo_p_value(3.0, []) == 1.0
    assert placebo_p_value(3.0, [3.0]) == 1.0  # ties count as extreme


def outcome(effect: float | None, lo: float = -1.0, hi: float = 1.0) -> PlaceboOutcome:
    if effect is None:
        return PlaceboOutcome(dt.date(2024, 1, 1), "random", True, reason="failed")
    return PlaceboOutcome(dt.date(2024, 1, 1), "random", False, effect, lo, hi)


def test_false_positive_rate_ignores_failures() -> None:
    outs = [outcome(0.1), outcome(3.0, 1.0, 5.0), outcome(-4.0, -6.0, -2.0), outcome(None)]
    assert false_positive_rate(outs) == pytest.approx(2 / 3)
    assert false_positive_rate([outcome(None)]) is None


def test_histogram_bins() -> None:
    bins = histogram([-2.5, -0.2, 0.3, 0.9, 4.1], bin_width=1.0)
    assert bins[0].bin_low == -3.0
    assert bins[-1].bin_high == 5.0
    assert [b.n for b in bins] == [1, 0, 1, 2, 0, 0, 0, 1]
    assert sum(b.n for b in bins) == 5
    assert histogram([]) == []
    one = histogram([2.0])
    assert [(b.bin_low, b.bin_high, b.n) for b in one] == [(2.0, 3.0, 1)]


def test_histogram_widens_to_max_bins() -> None:
    bins = histogram([-50.0, 49.0], bin_width=1.0, max_bins=40)
    assert len(bins) <= 40
    assert bins[0].bin_high - bins[0].bin_low == 4.0  # 1 -> 2 -> 4


def test_placebo_summary_validates_contract() -> None:
    outs = [outcome(v, v - 2, v + 2) for v in (-3.5, -1.0, 0.0, 0.5, 2.5)] + [outcome(None)]
    s = placebo_summary(outs)
    assert isinstance(s, PlaceboSummary)
    assert s.n_placebos == 5
    assert s.fpr_model_a == pytest.approx(2 / 5)  # -3.5 and 2.5 (+/- 2) exclude 0
    PlaceboSummary.model_validate(s.model_dump())


# ------------------------------------------------------------------ placebo fits

SPEC = SyntheticSpec(start=dt.date(2024, 1, 1))
FAST = BstsConfig(n_sims=200)
POST = 28
CFG = PlaceboConfig(n_random=2, min_lead_days=300, seed=5)


@pytest.fixture(scope="module")
def dates() -> list[PlaceboDate]:
    d = placebo_dates(GTA6_LAUNCH, SPEC.start, POST, CFG)
    assert [p.kind for p in d].count("calendar") == 2  # 2024 and 2025
    return d


@pytest.fixture(scope="module")
def serial(dates: list[PlaceboDate]) -> list[PlaceboOutcome]:
    y = generate_daily(SPEC, seed=11)
    return run_placebos(
        y, make_features(y.index), dates, POST, FAST, launch_date=GTA6_LAUNCH, n_jobs=1
    )


def test_placebo_runs_succeed_and_are_near_null(serial: list[PlaceboOutcome]) -> None:
    assert len(serial) == 4
    assert not any(o.failed for o in serial)
    for o in serial:
        assert o.ci_low is not None
        assert o.ci_high is not None
        assert o.ci_low <= o.effect_pct <= o.ci_high  # type: ignore[operator]
    # no effect at any placebo date: intervals (wide with < 2 years of history) cover 0
    assert sum(o.ci_low <= 0 <= o.ci_high for o in serial) >= 3  # type: ignore[operator]


def test_parallel_matches_serial(dates: list[PlaceboDate], serial: list[PlaceboOutcome]) -> None:
    y = generate_daily(SPEC, seed=11)
    par = run_placebos(
        y, make_features(y.index), dates, POST, FAST, launch_date=GTA6_LAUNCH, n_jobs=2
    )
    assert par == serial


def test_placebos_never_see_post_launch_data(
    dates: list[PlaceboDate], serial: list[PlaceboOutcome]
) -> None:
    """A huge real effect after launch changes nothing in the placebo results."""
    y = generate_daily(SPEC.with_(effect=0.5), seed=11)
    null = generate_daily(SPEC, seed=11)
    pre = y.index < str(GTA6_LAUNCH)
    assert (y[pre] == null[pre]).all()
    assert (y[~pre] != null[~pre]).any()
    out = run_placebos(
        y, make_features(y.index), dates, POST, FAST, launch_date=GTA6_LAUNCH, n_jobs=1
    )
    assert out == serial


def test_window_overlapping_launch_is_rejected() -> None:
    y = generate_daily(SPEC, seed=1)
    bad = [PlaceboDate(GTA6_LAUNCH - dt.timedelta(days=10), "random")]
    with pytest.raises(ValueError, match="overlaps"):
        run_placebos(y, make_features(y.index), bad, POST, FAST, launch_date=GTA6_LAUNCH)


def test_short_history_fails_gracefully() -> None:
    y = generate_daily(SyntheticSpec(start=dt.date(2025, 9, 1)), seed=1)
    p = [PlaceboDate(dt.date(2025, 10, 1), "random")]  # 30 days of history
    out = run_placebos(y, make_features(y.index), p, POST, FAST, launch_date=GTA6_LAUNCH)
    assert out[0].failed
    assert out[0].reason is not None
    assert "insufficient" in out[0].reason
    assert placebo_summary(out).n_placebos == 0


def test_weekly_placebo() -> None:
    spec = SyntheticSpec(start=dt.date(2022, 7, 4), base_mean=3.0)
    y = generate_weekly(spec, seed=2)
    p = [PlaceboDate(dt.date(2025, 6, 2), "random")]  # a Monday
    out = run_placebos(y, make_weekly_features(y.index), p, 56, FAST, launch_date=GTA6_LAUNCH)
    assert not out[0].failed, out[0].reason
    assert out[0].effect_pct is not None
