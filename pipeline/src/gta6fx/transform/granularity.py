"""Daily vs weekly modeling granularity and daily -> weekly aggregation (PRD §4.2).

Rule: a city x offense series is modeled weekly when it averages fewer than 5
incidents per day over the training window. Homicide (and any group marked
``granularity: weekly`` in offenses.yaml) is always weekly.

Weeks start on Monday. Only complete weeks (7 days present) are kept; incomplete
weeks at the edges, and any gappy week inside, are dropped and reported.
"""

import datetime as dt
from dataclasses import dataclass, field
from typing import Literal

import pandas as pd

from gta6fx.config.registry import OffensesConfig, default_offenses

Granularity = Literal["daily", "weekly"]
DEFAULT_THRESHOLD = 5.0


def always_weekly(offenses: OffensesConfig | None = None) -> frozenset[str]:
    cfg = offenses or default_offenses()
    return frozenset(name for name, g in cfg.groups.items() if g.granularity == "weekly")


def choose_granularity(
    series: pd.Series,
    threshold: float = DEFAULT_THRESHOLD,
    *,
    offense: str | None = None,
    training_start: dt.date | None = None,
    training_end: dt.date | None = None,
    offenses: OffensesConfig | None = None,
) -> Granularity:
    """``weekly`` for always-weekly groups or a training-window mean below ``threshold``."""
    if offense is not None and offense in always_weekly(offenses):
        return "weekly"
    idx = pd.DatetimeIndex(series.index)
    mask = pd.Series(True, index=idx)
    if training_start is not None:
        mask &= idx >= pd.Timestamp(training_start)
    if training_end is not None:
        mask &= idx <= pd.Timestamp(training_end)
    window = series.to_numpy()[mask.to_numpy()]
    if len(window) == 0:
        raise ValueError("no observations in the training window")
    return "daily" if float(window.mean()) >= threshold else "weekly"


@dataclass(frozen=True)
class WeeklyResult:
    series: pd.Series  # indexed by Monday week starts
    dropped_head: dt.date | None = None  # start of a partial first week, if dropped
    dropped_tail: dt.date | None = None  # start of a partial last week, if dropped
    dropped_inner: list[dt.date] = field(default_factory=list)  # gappy weeks inside

    @property
    def flagged(self) -> bool:
        return bool(self.dropped_head or self.dropped_tail or self.dropped_inner)


def to_weekly(series: pd.Series) -> WeeklyResult:
    """Sum a daily series into Monday-start weeks, keeping only complete weeks."""
    if series.empty:
        return WeeklyResult(pd.Series(dtype=float, index=pd.DatetimeIndex([], name="week")))
    idx = pd.DatetimeIndex(series.index).normalize()
    if idx.has_duplicates:
        raise ValueError("daily series has duplicate dates")
    daily = pd.Series(series.to_numpy(), index=idx).sort_index()
    day_index = pd.DatetimeIndex(daily.index)
    week = day_index - pd.to_timedelta(day_index.day_of_week.to_numpy(), unit="D")
    grouped = daily.groupby(week)
    sums, sizes = grouped.sum(), grouped.size()
    complete = sizes == 7
    weeks = list(sizes.index)
    first, last = weeks[0], weeks[-1]
    dropped = [w for w in weeks if not complete[w]]
    out = sums[complete]
    out.index = pd.DatetimeIndex(out.index, name="week")
    out.name = series.name
    return WeeklyResult(
        out,
        dropped_head=first.date() if first in dropped else None,
        dropped_tail=last.date() if last in dropped and last != first else None,
        dropped_inner=[w.date() for w in dropped if w not in (first, last)],
    )
