"""Calendar features, pre/post split, and app status (PRD §3, §5.1, §5.7)."""

import datetime as dt

import numpy as np
import pandas as pd
import pytest

from gta6fx.transform.calendar import (
    HOLIDAYS,
    PANDEMIC_END,
    PANDEMIC_START,
    CalendarConfig,
    app_status,
    drop_constant_columns,
    holiday_dates,
    make_features,
    make_weekly_features,
    split_pre_post,
)
from gta6fx_contracts import AppStatus

D = dt.date
LAUNCH = D(2026, 11, 19)


def days(start: dt.date, end: dt.date) -> pd.DatetimeIndex:
    return pd.date_range(start, end, freq="D")


# ---------------------------------------------------------------- holidays


def test_thanksgiving_and_black_friday_2026() -> None:
    actual, _ = holiday_dates([2026])
    assert D(2026, 11, 26) in actual["thanksgiving"]
    assert D(2026, 11, 27) in actual["black_friday"]
    f = make_features(days(D(2026, 11, 20), D(2026, 11, 30)), CalendarConfig(holiday_windows={}))
    assert f.loc["2026-11-26", "hol_thanksgiving"] == 1
    assert f.loc["2026-11-27", "hol_black_friday"] == 1
    assert f["hol_black_friday"].sum() == 1


def test_gtav_era_2013_holidays() -> None:
    actual, observed = holiday_dates([2013])
    expected = {
        "new_years_day": D(2013, 1, 1),
        "mlk_day": D(2013, 1, 21),
        "presidents_day": D(2013, 2, 18),
        "memorial_day": D(2013, 5, 27),
        "july_4": D(2013, 7, 4),
        "labor_day": D(2013, 9, 2),
        "columbus_day": D(2013, 10, 14),
        "veterans_day": D(2013, 11, 11),
        "thanksgiving": D(2013, 11, 28),
        "black_friday": D(2013, 11, 29),
        "christmas_eve": D(2013, 12, 24),
        "christmas": D(2013, 12, 25),
        "new_years_eve": D(2013, 12, 31),
        "halloween": D(2013, 10, 31),
    }
    for name, day in expected.items():
        assert day in actual[name], name
    assert not any(d.year == 2013 for d in actual["juneteenth"])  # federal since 2021
    assert not any(d.year == 2013 for d in observed)  # no observed shifts in 2013


def test_observed_days_are_separate_from_actual() -> None:
    f = make_features(days(D(2026, 7, 1), D(2026, 7, 6)), CalendarConfig(holiday_windows={}))
    assert f.loc["2026-07-03", "hol_observed"] == 1  # Friday off
    assert f.loc["2026-07-03", "hol_july_4"] == 0
    assert f.loc["2026-07-04", "hol_july_4"] == 1


def test_holiday_windows_are_configurable() -> None:
    idx = days(D(2026, 12, 20), D(2026, 12, 31))
    default = make_features(idx)
    assert default.loc["2026-12-24":"2026-12-26", "hol_christmas"].tolist() == [1, 1, 1]
    assert default.loc["2026-12-27", "hol_christmas"] == 0
    narrow = make_features(idx, CalendarConfig(holiday_windows={"christmas": 0}))
    assert narrow["hol_christmas"].sum() == 1
    with pytest.raises(ValueError, match="unknown holidays"):
        CalendarConfig(holiday_windows={"festivus": 1})
    with pytest.raises(ValueError, match="between 0 and 3"):
        CalendarConfig(holiday_windows={"christmas": 5})


def test_window_crossing_new_year() -> None:
    f = make_features(days(D(2026, 12, 30), D(2027, 1, 3)))
    assert f.loc["2026-12-31", "hol_new_years_day"] == 1  # ±1 around 2027-01-01
    assert f.loc["2027-01-02", "hol_new_years_day"] == 1
    assert f.loc["2026-12-31", "hol_new_years_eve"] == 1


# ---------------------------------------------------------------- matrix shape


def test_columns_and_no_nans() -> None:
    f = make_features(days(D(2021, 7, 1), D(2026, 12, 31)))
    assert [c for c in f.columns if c.startswith("dow_")] == [
        "dow_tue", "dow_wed", "dow_thu", "dow_fri", "dow_sat", "dow_sun"
    ]  # fmt: skip
    assert {f"sin_{k}" for k in range(1, 5)} | {f"cos_{k}" for k in range(1, 5)} <= set(f)
    assert {f"hol_{h}" for h in HOLIDAYS} | {"hol_observed", "pandemic"} <= set(f)
    assert not f.isna().any().any()
    assert f.index.name == "date"


def test_day_of_week_dummies() -> None:
    f = make_features(days(D(2026, 11, 16), D(2026, 11, 22)))  # Mon..Sun
    dow = f[[c for c in f.columns if c.startswith("dow_")]]
    assert dow.iloc[0].sum() == 0  # Monday is the reference level
    assert (dow.iloc[1:].sum(axis=1) == 1).all()
    assert f.loc["2026-11-19", "dow_thu"] == 1


def test_fourier_bounded_and_periodic() -> None:
    idx = days(D(2020, 1, 1), D(2026, 12, 31))
    f = make_features(idx, CalendarConfig(fourier_k=4))
    four = f[[c for c in f.columns if c[:4] in ("sin_", "cos_")]]
    assert len(four.columns) == 8
    assert (four.abs() <= 1.0 + 1e-12).all().all()
    # one 365.25-day period: rows 4 years (1461 days) apart are identical
    a, b = four.iloc[: len(four) - 1461].to_numpy(), four.iloc[1461:].to_numpy()
    np.testing.assert_allclose(a, b, atol=1e-9)
    no_fourier = make_features(idx[:10], CalendarConfig(fourier_k=0))
    assert not any(c.startswith(("sin_", "cos_")) for c in no_fourier.columns)


def test_full_rank_three_year_window() -> None:
    f = drop_constant_columns(make_features(days(D(2022, 1, 1), D(2024, 12, 31))))
    assert "pandemic" not in f.columns  # all zero in this window: dropped
    x = np.column_stack([np.ones(len(f)), f.to_numpy()])
    assert np.linalg.matrix_rank(x) == x.shape[1]


def test_pandemic_indicator() -> None:
    f = make_features(days(D(2020, 2, 28), D(2021, 7, 2)))
    assert f.loc["2020-02-29", "pandemic"] == 0
    assert f.loc[str(PANDEMIC_START), "pandemic"] == 1
    assert f.loc[str(PANDEMIC_END), "pandemic"] == 1
    assert f.loc["2021-07-01", "pandemic"] == 0
    assert "pandemic" not in make_features(
        days(D(2020, 3, 1), D(2020, 3, 2)), CalendarConfig(include_pandemic=False)
    )


def test_input_validation_and_date_inputs() -> None:
    with pytest.raises(ValueError, match="unique"):
        make_features([D(2026, 1, 1), D(2026, 1, 1)])
    a = make_features([D(2026, 1, 1), D(2026, 1, 2)])
    b = make_features(days(D(2026, 1, 1), D(2026, 1, 2)))
    pd.testing.assert_frame_equal(a, b)
    assert make_features([]).empty


# ---------------------------------------------------------------- weekly features


def test_weekly_features() -> None:
    weeks = pd.date_range("2026-11-16", "2027-01-04", freq="W-MON")
    w = make_weekly_features(weeks)
    assert not any(c.startswith("dow_") for c in w.columns)
    assert w.loc["2026-11-23", "hol_thanksgiving"] == 3  # Wed-Fri with the ±1 window
    assert w.loc["2026-11-23", "hol_black_friday"] == 1
    assert w.loc["2026-12-21", "hol_christmas_eve"] == 1
    assert w.loc["2026-11-16", "hol_thanksgiving"] == 0
    # Fourier evaluated at the week's Thursday
    daily = make_features(days(D(2026, 11, 19), D(2026, 11, 19)))
    assert w.loc["2026-11-16", "sin_1"] == pytest.approx(daily["sin_1"].iloc[0])
    assert not w.isna().any().any()


def test_weekly_pandemic_share_and_validation() -> None:
    w = make_weekly_features([D(2020, 2, 24), D(2020, 3, 2)])
    assert w["pandemic"].tolist() == [pytest.approx(1 / 7), 1.0]  # Sun 2020-03-01 only
    with pytest.raises(ValueError, match="Monday"):
        make_weekly_features([D(2026, 11, 19)])
    with pytest.raises(ValueError, match="unique"):
        make_weekly_features([D(2026, 11, 16), D(2026, 11, 16)])


# ---------------------------------------------------------------- split + status


def daily_series(start: dt.date, end: dt.date) -> pd.Series:
    idx = days(start, end)
    return pd.Series(np.arange(len(idx), dtype=float), index=idx)


def test_split_launch_day_is_post_and_lag_buffer_excluded() -> None:
    s = daily_series(D(2021, 6, 1), D(2026, 12, 31))
    r = split_pre_post(s, LAUNCH, lag_buffer_days=7, training_start=D(2021, 7, 1))
    assert r.pre.index[0] == pd.Timestamp("2021-07-01")
    assert r.pre.index[-1] == pd.Timestamp("2026-11-18")
    assert r.post.index[0] == pd.Timestamp(LAUNCH)
    assert r.post.index[-1] == pd.Timestamp("2026-12-24")
    assert list(r.lag_buffer.index.date) == [D(2026, 12, d) for d in range(25, 32)]
    assert r.straddling.empty
    assert r.data_through == D(2026, 12, 24)
    assert r.complete_post_days == 36  # Nov 19..Dec 24
    assert len(r.pre) + len(r.post) + len(r.lag_buffer) == len(s) - 30  # June 2021 dropped


def test_split_zero_buffer_and_buffer_before_launch() -> None:
    s = daily_series(D(2026, 11, 1), D(2026, 11, 21))
    r0 = split_pre_post(s, LAUNCH, 0, D(2021, 7, 1))
    assert r0.lag_buffer.empty
    assert r0.complete_post_days == 3
    r = split_pre_post(s, LAUNCH, 7, D(2021, 7, 1))  # buffer = Nov 15..21, eats launch
    assert r.post.empty
    assert r.complete_post_days == 0
    assert r.pre.index[-1] == pd.Timestamp("2026-11-14")
    assert r.data_through == D(2026, 11, 14)


def test_split_weekly_launch_week_straddles() -> None:
    weeks = pd.date_range("2026-10-05", "2027-01-04", freq="W-MON")
    s = pd.Series(1.0, index=weeks)
    r = split_pre_post(s, LAUNCH, 7, D(2021, 7, 1), period_days=7)
    assert list(r.straddling.index) == [pd.Timestamp("2026-11-16")]  # contains Thu 11-19
    assert r.pre.index[-1] == pd.Timestamp("2026-11-09")
    assert r.post.index[0] == pd.Timestamp("2026-11-23")
    assert list(r.lag_buffer.index) == [pd.Timestamp("2027-01-04")]
    assert r.complete_post_days == 7 * len(r.post)


def test_split_validates_input() -> None:
    s = daily_series(D(2026, 1, 1), D(2026, 1, 3))
    with pytest.raises(ValueError, match="sorted"):
        split_pre_post(s.iloc[::-1], LAUNCH, 0, D(2021, 7, 1))
    with pytest.raises(ValueError, match="lag_buffer_days"):
        split_pre_post(s, LAUNCH, -1, D(2021, 7, 1))
    empty = split_pre_post(s.iloc[:0], LAUNCH, 7, D(2021, 7, 1))
    assert empty.data_through is None


@pytest.mark.parametrize(
    ("today", "post_days", "expected"),
    [
        (D(2026, 11, 18), 0, AppStatus.pre_launch),
        (D(2026, 11, 19), 0, AppStatus.collecting),  # launch day
        (D(2026, 12, 20), 27, AppStatus.collecting),
        (D(2026, 12, 20), 28, AppStatus.estimating),  # exactly 28 days
        (D(2027, 3, 1), 90, AppStatus.estimating),
    ],
)
def test_app_status_boundaries(today: dt.date, post_days: int, expected: AppStatus) -> None:
    assert app_status(today, LAUNCH, post_days) == expected


def test_app_status_from_split() -> None:
    """End to end: 28 complete post days after the 7-day buffer -> estimating."""
    last = LAUNCH + dt.timedelta(days=28 + 7 - 1)
    r = split_pre_post(daily_series(D(2026, 1, 1), last), LAUNCH, 7, D(2021, 7, 1))
    assert r.complete_post_days == 28
    assert app_status(last, LAUNCH, r.complete_post_days) == AppStatus.estimating
    r27 = split_pre_post(
        daily_series(D(2026, 1, 1), last - dt.timedelta(days=1)), LAUNCH, 7, D(2021, 7, 1)
    )
    assert app_status(last, LAUNCH, r27.complete_post_days) == AppStatus.collecting
    with pytest.raises(ValueError, match="complete_post_days"):
        app_status(last, LAUNCH, -1)
