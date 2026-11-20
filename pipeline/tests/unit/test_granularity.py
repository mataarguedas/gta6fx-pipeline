"""Granularity rule (PRD §4.2) and daily -> weekly aggregation."""

import datetime as dt

import numpy as np
import pandas as pd
import pytest

from gta6fx.transform.granularity import always_weekly, choose_granularity, to_weekly

D = dt.date


def series(start: str, n: int, value: float) -> pd.Series:
    return pd.Series(value, index=pd.date_range(start, periods=n, freq="D"))


@pytest.mark.parametrize(
    ("mean", "expected"), [(4.99, "weekly"), (5.0, "daily"), (20.0, "daily"), (0.0, "weekly")]
)
def test_threshold(mean: float, expected: str) -> None:
    assert choose_granularity(series("2022-01-01", 100, mean)) == expected


def test_homicide_always_weekly() -> None:
    assert "homicide" in always_weekly()
    busy = series("2022-01-01", 100, 50.0)
    assert choose_granularity(busy, offense="homicide") == "weekly"
    assert choose_granularity(busy, offense="robbery") == "daily"


def test_mean_uses_training_window_only() -> None:
    s = pd.concat([series("2021-01-01", 181, 50.0), series("2021-07-01", 365, 2.0)])
    assert choose_granularity(s) == "daily"  # whole-series mean is high
    assert choose_granularity(s, training_start=D(2021, 7, 1)) == "weekly"
    assert choose_granularity(s, training_end=D(2021, 6, 30)) == "daily"
    with pytest.raises(ValueError, match="training window"):
        choose_granularity(s, training_start=D(2030, 1, 1))


def test_custom_threshold() -> None:
    assert choose_granularity(series("2022-01-01", 30, 3.0), threshold=2.0) == "daily"


def test_to_weekly_monday_weeks_and_partial_edges() -> None:
    # Thu 2026-11-19 .. Wed 2026-12-09: partial first and last weeks
    s = pd.Series(1.0, index=pd.date_range("2026-11-19", "2026-12-09", freq="D"))
    r = to_weekly(s)
    assert list(r.series.index) == [pd.Timestamp("2026-11-23"), pd.Timestamp("2026-11-30")]
    assert r.series.tolist() == [7.0, 7.0]
    assert r.dropped_head == D(2026, 11, 16)
    assert r.dropped_tail == D(2026, 12, 7)
    assert r.dropped_inner == []
    assert r.flagged
    assert (r.series.index.day_of_week == 0).all()


def test_to_weekly_exact_weeks_not_flagged_and_sums() -> None:
    idx = pd.date_range("2026-11-02", "2026-11-15", freq="D")  # two full Mon-Sun weeks
    s = pd.Series(np.arange(14, dtype=float), index=idx)
    r = to_weekly(s)
    assert r.series.tolist() == [sum(range(7)), sum(range(7, 14))]
    assert not r.flagged


def test_to_weekly_inner_gap_dropped_and_flagged() -> None:
    idx = pd.date_range("2026-11-02", "2026-11-22", freq="D").delete(9)  # drop Wed 11-11
    r = to_weekly(pd.Series(1.0, index=idx))
    assert list(r.series.index.date) == [D(2026, 11, 2), D(2026, 11, 16)]
    assert r.dropped_inner == [D(2026, 11, 9)]


def test_to_weekly_edge_cases() -> None:
    assert to_weekly(pd.Series(dtype=float)).series.empty
    one = to_weekly(pd.Series(1.0, index=pd.date_range("2026-11-19", periods=3, freq="D")))
    assert one.series.empty
    assert one.dropped_head == D(2026, 11, 16)
    assert one.dropped_tail is None  # same week: reported once
    dup = pd.Series(1.0, index=pd.DatetimeIndex(["2026-11-02", "2026-11-02"]))
    with pytest.raises(ValueError, match="duplicate"):
        to_weekly(dup)
