"""Calendar features shared by every model (PRD §5.1), plus pre/post splitting and the
app-status rule (PRD §3, §5.7).

Daily feature matrix (one row per date, no intercept column):

- ``dow_tue`` .. ``dow_sun``: day-of-week dummies, Monday is the reference level
- ``sin_k`` / ``cos_k`` for k = 1..K: annual Fourier terms on a 365.25-day period
- ``hol_<name>``: one indicator per holiday, set on the holiday's *actual* date and on
  the ±w days around it when the holiday's window is w (configurable)
- ``hol_observed``: federal holidays observed on a different weekday (the day off)
- ``pandemic``: 2020-03-01 → 2021-06-30 (only non-zero in long-history runs, GTA V)

Holidays: US federal holidays from the ``holidays`` package, plus Halloween, Black
Friday, Christmas Eve, and New Year's Eve. July 4 is the federal Independence Day.

The weekly matrix (Monday-start weeks) drops the day-of-week dummies, evaluates the
Fourier terms at the week's midpoint (Thursday), counts holiday days in the week, and
gives the pandemic share of the week.

Build features once over the whole pre + post range so both periods share columns;
``drop_constant_columns`` removes columns that never vary (e.g. ``pandemic`` in a
2021-07+ window) before fitting.
"""

import datetime as dt
import math
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from typing import Literal

import holidays as holidays_lib
import numpy as np
import pandas as pd
from pydantic import BaseModel, ConfigDict, Field

from gta6fx_contracts import AppStatus

PANDEMIC_START = dt.date(2020, 3, 1)
PANDEMIC_END = dt.date(2021, 6, 30)
YEAR_DAYS = 365.25
_EPOCH = dt.date(2000, 1, 1)

#: ``holidays`` package names -> our column slugs (federal holidays).
FEDERAL: dict[str, str] = {
    "New Year's Day": "new_years_day",
    "Martin Luther King Jr. Day": "mlk_day",
    "Washington's Birthday": "presidents_day",
    "Memorial Day": "memorial_day",
    "Juneteenth National Independence Day": "juneteenth",
    "Independence Day": "july_4",
    "Labor Day": "labor_day",
    "Columbus Day": "columbus_day",
    "Veterans Day": "veterans_day",
    "Thanksgiving Day": "thanksgiving",
    "Christmas Day": "christmas",
}
EXTRA = ("halloween", "black_friday", "christmas_eve", "new_years_eve")
HOLIDAYS: tuple[str, ...] = (*FEDERAL.values(), *EXTRA)

#: Default ±day windows "where relevant" (PRD §5.1): multi-day celebrations.
DEFAULT_WINDOWS: dict[str, int] = {
    "new_years_day": 1,
    "july_4": 1,
    "thanksgiving": 1,
    "christmas": 1,
}

DAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")


class CalendarConfig(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    fourier_k: int = Field(default=4, ge=0, le=10)
    holiday_windows: dict[str, int] = Field(default_factory=lambda: dict(DEFAULT_WINDOWS))
    include_pandemic: bool = True

    def window(self, name: str) -> int:
        return self.holiday_windows.get(name, 0)

    def model_post_init(self, __context: object) -> None:
        unknown = set(self.holiday_windows) - set(HOLIDAYS)
        if unknown:
            raise ValueError(f"unknown holidays in holiday_windows: {sorted(unknown)}")
        if any(not 0 <= w <= 3 for w in self.holiday_windows.values()):
            raise ValueError("holiday windows must be between 0 and 3 days")


# --------------------------------------------------------------------------------------
# holidays
# --------------------------------------------------------------------------------------


def holiday_dates(years: Iterable[int]) -> tuple[dict[str, set[dt.date]], set[dt.date]]:
    """({slug: actual dates}, observed-only dates) for the given years."""
    years = sorted(set(years))
    actual: dict[str, set[dt.date]] = {h: set() for h in HOLIDAYS}
    observed: set[dt.date] = set()
    # one extra year each side so windows and observed days crossing New Year are caught
    span = range(years[0] - 1, years[-1] + 2)
    for day, name in holidays_lib.country_holidays("US", years=span, observed=True).items():
        for part in str(name).split("; "):  # same-day holidays are joined with "; "
            if part.endswith(" (observed)"):
                observed.add(day)
                continue
            slug = FEDERAL.get(part)
            if slug is None:
                raise ValueError(f"unmapped US federal holiday {part!r}")
            actual[slug].add(day)
    for y in span:
        actual["halloween"].add(dt.date(y, 10, 31))
        actual["christmas_eve"].add(dt.date(y, 12, 24))
        actual["new_years_eve"].add(dt.date(y, 12, 31))
    actual["black_friday"] = {d + dt.timedelta(days=1) for d in actual["thanksgiving"]}
    return actual, observed


def _expand(days: Iterable[dt.date], window: int) -> set[dt.date]:
    return {d + dt.timedelta(days=k) for d in days for k in range(-window, window + 1)}


# --------------------------------------------------------------------------------------
# feature matrices
# --------------------------------------------------------------------------------------


def _as_dates(dates: Sequence[dt.date] | pd.DatetimeIndex) -> list[dt.date]:
    if isinstance(dates, pd.DatetimeIndex):
        return [ts.date() for ts in dates]
    return [d if type(d) is dt.date else pd.Timestamp(d).date() for d in dates]


def _fourier(t: np.ndarray, k_max: int) -> dict[str, np.ndarray]:
    out: dict[str, np.ndarray] = {}
    for k in range(1, k_max + 1):
        angle = 2.0 * math.pi * k * t / YEAR_DAYS
        out[f"sin_{k}"] = np.sin(angle)
        out[f"cos_{k}"] = np.cos(angle)
    return out


def _day_number(days: Sequence[dt.date]) -> np.ndarray:
    return np.array([(d - _EPOCH).days for d in days], dtype=float)


def _daily_holiday_columns(
    days: Sequence[dt.date], config: CalendarConfig
) -> dict[str, np.ndarray]:
    if not days:
        return {f"hol_{h}": np.zeros(0) for h in (*HOLIDAYS, "observed")}
    actual, observed = holiday_dates(d.year for d in days)
    cols: dict[str, np.ndarray] = {}
    for h in HOLIDAYS:
        hit = _expand(actual[h], config.window(h))
        cols[f"hol_{h}"] = np.array([d in hit for d in days], dtype=float)
    cols["hol_observed"] = np.array([d in observed for d in days], dtype=float)
    return cols


def _pandemic(days: Sequence[dt.date]) -> np.ndarray:
    return np.array([PANDEMIC_START <= d <= PANDEMIC_END for d in days], dtype=float)


def make_features(
    dates: Sequence[dt.date] | pd.DatetimeIndex, config: CalendarConfig | None = None
) -> pd.DataFrame:
    """Daily feature matrix indexed by ``DatetimeIndex`` (see module docstring)."""
    config = config or CalendarConfig()
    days = _as_dates(dates)
    if len(set(days)) != len(days):
        raise ValueError("dates must be unique")
    weekday = np.array([d.weekday() for d in days], dtype=int)
    cols: dict[str, np.ndarray] = {
        f"dow_{name}": (weekday == i).astype(float) for i, name in enumerate(DAYS) if i > 0
    }
    cols.update(_fourier(_day_number(days), config.fourier_k))
    cols.update(_daily_holiday_columns(days, config))
    if config.include_pandemic:
        cols["pandemic"] = _pandemic(days)
    return pd.DataFrame(cols, index=pd.DatetimeIndex(pd.to_datetime(days), name="date"))


def make_weekly_features(
    week_starts: Sequence[dt.date] | pd.DatetimeIndex, config: CalendarConfig | None = None
) -> pd.DataFrame:
    """Weekly feature matrix for Monday-start weeks (see module docstring)."""
    config = config or CalendarConfig()
    starts = _as_dates(week_starts)
    bad = [s for s in starts if s.weekday() != 0]
    if bad:
        raise ValueError(f"weekly rows must start on Monday, got {bad[0]}")
    if len(set(starts)) != len(starts):
        raise ValueError("week starts must be unique")
    week_days = [[s + dt.timedelta(days=i) for i in range(7)] for s in starts]
    flat = [d for wk in week_days for d in wk]
    cols: dict[str, np.ndarray] = _fourier(
        _day_number([s + dt.timedelta(days=3) for s in starts]), config.fourier_k
    )
    daily_hol = _daily_holiday_columns(flat, config)
    for name, values in daily_hol.items():
        cols[name] = values.reshape(-1, 7).sum(axis=1) if len(starts) else np.zeros(0)
    if config.include_pandemic:
        p = _pandemic(flat)
        cols["pandemic"] = p.reshape(-1, 7).mean(axis=1) if len(starts) else np.zeros(0)
    return pd.DataFrame(cols, index=pd.DatetimeIndex(pd.to_datetime(starts), name="week"))


def drop_constant_columns(features: pd.DataFrame) -> pd.DataFrame:
    """Drop columns with a single value (they would be collinear with an intercept)."""
    keep = [c for c in features.columns if features[c].nunique(dropna=False) > 1]
    return features[keep]


# --------------------------------------------------------------------------------------
# pre / post split and app status
# --------------------------------------------------------------------------------------


@dataclass(frozen=True)
class SplitResult:
    pre: pd.Series
    post: pd.Series
    lag_buffer: pd.Series  # trailing rows excluded as possibly incomplete (PRD §3)
    straddling: pd.Series  # weekly rows that contain the launch date (in neither period)
    data_through: dt.date | None  # last day covered by pre or post

    @property
    def complete_post_days(self) -> int:
        return 0 if self.post.empty else int(len(self.post) * _period_days(self.post))


def _period_days(series: pd.Series) -> int:
    return int(series.attrs.get("period_days", 1))


def split_pre_post(
    series: pd.Series,
    launch_date: dt.date,
    lag_buffer_days: int,
    training_start: dt.date,
    *,
    period_days: Literal[1, 7] = 1,
) -> SplitResult:
    """Split a daily (``period_days=1``) or Monday-weekly (``7``) series.

    - rows before ``training_start`` are dropped
    - the lag buffer is every row touching the last ``lag_buffer_days`` covered days
    - ``pre``: rows that end before launch; ``post``: rows that start on/after launch
      (launch day itself is post); a week containing the launch day is ``straddling``
    """
    if lag_buffer_days < 0:
        raise ValueError("lag_buffer_days must be >= 0")
    idx = pd.DatetimeIndex(series.index)
    if not idx.is_monotonic_increasing or idx.has_duplicates:
        raise ValueError("series index must be sorted and unique")
    series = series.copy()
    series.index = idx
    series.attrs["period_days"] = period_days
    span = pd.Timedelta(days=period_days - 1)
    starts = idx
    ends = idx + span
    launch = pd.Timestamp(launch_date)

    in_training = starts >= pd.Timestamp(training_start)
    if len(idx):
        last_covered = ends.max()
        buffer_start = last_covered - pd.Timedelta(days=lag_buffer_days - 1)
        in_buffer = (ends >= buffer_start) if lag_buffer_days > 0 else np.zeros(len(idx), bool)
    else:
        in_buffer = np.zeros(0, bool)
    usable = in_training & ~in_buffer
    pre_mask = usable & (ends < launch)
    post_mask = usable & (starts >= launch)
    straddle_mask = usable & (starts < launch) & (ends >= launch)

    def part(mask: np.ndarray) -> pd.Series:
        out = series[mask]
        out.attrs["period_days"] = period_days
        return out

    pre, post = part(pre_mask), part(post_mask)
    covered = [s for s in (pre, post) if not s.empty]
    through = max((s.index[-1] + span).date() for s in covered) if covered else None
    return SplitResult(pre, post, part(in_training & in_buffer), part(straddle_mask), through)


def app_status(
    today: dt.date, launch_date: dt.date, complete_post_days: int, min_days: int = 28
) -> AppStatus:
    """PRD §5.7: pre_launch before launch; collecting until ``min_days`` complete days."""
    if complete_post_days < 0:
        raise ValueError("complete_post_days must be >= 0")
    if today < launch_date:
        return AppStatus.pre_launch
    if complete_post_days < min_days:
        return AppStatus.collecting
    return AppStatus.estimating
