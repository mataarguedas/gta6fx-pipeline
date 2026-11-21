"""Placebo / backtest framework for Model A (PRD §5.5).

Model A is re-fit at fake launch dates where nothing happened:

- the same calendar date in earlier years (2022-2025 for GTA 6), which keeps the
  holiday season in the window, and
- ``n_random`` seeded random pre-period dates.

Every placebo must have at least ``min_lead_days`` of history before it, and its whole
post window (``post_days``, the real estimate's window) must end at least
``exclusion_days`` before the real launch, so no placebo ever sees post-launch data.
Each placebo fit uses the series truncated at the end of its own window.

Dates are generated once per game from the shared training window, not per city, so
every city is evaluated on the same dates and the national pooled estimate gets a
pooled placebo distribution (``pooling.pool_placebo_effects``).

Placebo p-value (PRD: "share of placebo effects with |effect| >= |real effect|") uses
the standard Monte Carlo form ``(1 + #{|placebo| >= |real|}) / (1 + n)`` so it is never
0 and stays conservative when few placebos are available (with n = 0 it is 1).

Empirical false-positive rate: share of placebo fits whose 95% interval excludes 0.

Fits run in parallel with joblib; each placebo gets its own seed derived from the
config seed and its date, so results do not depend on ``n_jobs`` or ordering.
Pure functions apart from worker processes: no I/O.
"""

import datetime as dt
import math
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal

import numpy as np
import pandas as pd
from joblib import Parallel, delayed
from pydantic import BaseModel, ConfigDict, Field

from gta6fx.models.bsts import BstsConfig, fit_bsts
from gta6fx.models.common import infer_granularity
from gta6fx_contracts import PlaceboBin, PlaceboSummary

PlaceboKind = Literal["calendar", "random"]

__all__ = [
    "PlaceboConfig",
    "PlaceboDate",
    "PlaceboOutcome",
    "false_positive_rate",
    "histogram",
    "placebo_dates",
    "placebo_p_value",
    "placebo_summary",
    "run_placebos",
]


class PlaceboConfig(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    calendar_years: tuple[int, ...] = (2022, 2023, 2024, 2025)
    n_random: int = Field(default=20, ge=0, le=500)
    min_lead_days: int = Field(default=365, ge=28)
    exclusion_days: int = Field(default=60, ge=0)
    min_gap_days: int = Field(default=7, ge=0)  # random dates keep this far from each other
    seed: int = 0
    bin_width: float = Field(default=1.0, gt=0)  # histogram width, percentage points
    max_bins: int = Field(default=40, ge=1)


@dataclass(frozen=True, order=True)
class PlaceboDate:
    date: dt.date
    kind: PlaceboKind


@dataclass(frozen=True)
class PlaceboOutcome:
    date: dt.date
    kind: PlaceboKind
    failed: bool
    effect_pct: float | None = None
    ci_low: float | None = None
    ci_high: float | None = None
    reason: str | None = None

    @property
    def significant(self) -> bool:
        return (
            not self.failed
            and self.ci_low is not None
            and self.ci_high is not None
            and (self.ci_low > 0 or self.ci_high < 0)
        )


# --------------------------------------------------------------------------------------
# dates
# --------------------------------------------------------------------------------------


def _same_day(year: int, like: dt.date) -> dt.date:
    try:
        return like.replace(year=year)
    except ValueError:  # Feb 29 in a non-leap year
        return dt.date(year, 2, 28)


def placebo_dates(
    launch_date: dt.date,
    earliest: dt.date,
    post_days: int,
    config: PlaceboConfig | None = None,
) -> list[PlaceboDate]:
    """Calendar-matched and random placebo dates, sorted, deterministic for a seed.

    ``earliest`` is the first day of data (the training start). A date ``p`` is valid
    when ``p - earliest >= min_lead_days`` and
    ``p + post_days - 1 < launch_date - exclusion_days``.
    """
    config = config or PlaceboConfig()
    if post_days < 1:
        raise ValueError("post_days must be >= 1")
    first = earliest + dt.timedelta(days=config.min_lead_days)
    last = launch_date - dt.timedelta(days=config.exclusion_days + post_days)

    def valid(p: dt.date) -> bool:
        return first <= p <= last

    calendar = sorted(
        {_same_day(y, launch_date) for y in config.calendar_years if y < launch_date.year}
    )
    out = [PlaceboDate(p, "calendar") for p in calendar if valid(p)]

    if config.n_random and first <= last:
        rng = np.random.default_rng(config.seed)
        span = (last - first).days + 1
        taken = [p.date for p in out]
        picked: list[dt.date] = []
        for offset in rng.permutation(span):
            p = first + dt.timedelta(days=int(offset))
            if all(abs((p - q).days) >= config.min_gap_days for q in (*taken, *picked)):
                picked.append(p)
                if len(picked) == config.n_random:
                    break
        out.extend(PlaceboDate(p, "random") for p in picked)
    return sorted(out)


# --------------------------------------------------------------------------------------
# fits
# --------------------------------------------------------------------------------------


def _seed_for(base: int, day: dt.date) -> int:
    return (base * 1_000_003 + day.toordinal()) % (2**32)


def _truncate(series: pd.Series, end: dt.date) -> pd.Series:
    """Rows whose whole period ends on or before ``end``."""
    idx = pd.DatetimeIndex(series.index)
    period = 1 if infer_granularity(idx) == "daily" else 7
    row_end = idx + pd.Timedelta(days=period - 1)
    return series[np.asarray(row_end <= pd.Timestamp(end))]


def _one(
    series: pd.Series, features: pd.DataFrame, p: PlaceboDate, post_days: int, bsts: BstsConfig
) -> PlaceboOutcome:
    try:
        end = p.date + dt.timedelta(days=post_days - 1)
        cfg = bsts.model_copy(update={"seed": _seed_for(bsts.seed, p.date)})
        r = fit_bsts(_truncate(series, end), features, p.date, cfg)
    except Exception as exc:  # fit_bsts never raises; this guards truncation
        return PlaceboOutcome(p.date, p.kind, True, reason=f"{type(exc).__name__}: {exc}"[:300])
    if r.failed or r.relative_effect_pct is None:
        return PlaceboOutcome(p.date, p.kind, True, reason=r.reason)
    return PlaceboOutcome(p.date, p.kind, False, r.relative_effect_pct, r.rel_ci_low, r.rel_ci_high)


def run_placebos(
    series: pd.Series,
    features: pd.DataFrame,
    dates: Sequence[PlaceboDate],
    post_days: int,
    bsts_config: BstsConfig | None = None,
    *,
    launch_date: dt.date,
    n_jobs: int = 1,
) -> list[PlaceboOutcome]:
    """Fit Model A at every placebo date (window ``post_days``); outcomes in date order.

    ``launch_date`` is the real launch: dates whose window reaches it are rejected, which
    guards against reusing a date list built for a longer window.
    """
    bsts_config = bsts_config or BstsConfig()
    for p in dates:
        if p.date + dt.timedelta(days=post_days - 1) >= launch_date:
            raise ValueError(f"placebo {p.date} window overlaps the real launch")
    ordered = sorted(dates)
    if not ordered:
        return []
    if n_jobs == 1 or len(ordered) == 1:
        return [_one(series, features, p, post_days, bsts_config) for p in ordered]
    jobs = (delayed(_one)(series, features, p, post_days, bsts_config) for p in ordered)
    return list(Parallel(n_jobs=n_jobs, backend="loky")(jobs))


# --------------------------------------------------------------------------------------
# summaries
# --------------------------------------------------------------------------------------


def placebo_p_value(real_effect: float, placebo_effects: Sequence[float]) -> float:
    """``(1 + #{|placebo| >= |real|}) / (1 + n)``; 1.0 with no placebos."""
    vals = [v for v in placebo_effects if math.isfinite(v)]
    hits = sum(abs(v) >= abs(real_effect) for v in vals)
    return (1 + hits) / (1 + len(vals))


def false_positive_rate(outcomes: Sequence[PlaceboOutcome]) -> float | None:
    """Share of successful placebo fits whose interval excludes 0; ``None`` if none."""
    ok = [o for o in outcomes if not o.failed]
    return sum(o.significant for o in ok) / len(ok) if ok else None


def histogram(
    values: Sequence[float], bin_width: float = 1.0, max_bins: int = 40
) -> list[PlaceboBin]:
    """Fixed-width bins aligned to multiples of the width; the width doubles until the
    bins fit in ``max_bins``. Empty interior bins are kept so the shape is honest."""
    vals = np.asarray([v for v in values if math.isfinite(v)], dtype=np.float64)
    if vals.size == 0:
        return []
    width = float(bin_width)
    while True:
        lo = math.floor(vals.min() / width) * width
        hi = (math.floor(vals.max() / width) + 1) * width  # max falls inside the last bin
        n_bins = round((hi - lo) / width)
        if n_bins <= max_bins:
            break
        width *= 2
    idx = np.clip(np.floor((vals - lo) / width).astype(int), 0, n_bins - 1)
    counts = np.bincount(idx, minlength=n_bins)
    return [
        PlaceboBin(
            bin_low=round(lo + i * width, 6), bin_high=round(lo + (i + 1) * width, 6), n=int(c)
        )
        for i, c in enumerate(counts)
    ]


def placebo_summary(
    outcomes: Sequence[PlaceboOutcome], config: PlaceboConfig | None = None
) -> PlaceboSummary:
    """Contract block: Model A false-positive rate and the histogram of placebo effects."""
    config = config or PlaceboConfig()
    ok = [o for o in outcomes if not o.failed and o.effect_pct is not None]
    effects = [o.effect_pct for o in ok if o.effect_pct is not None]
    return PlaceboSummary(
        fpr_model_a=false_positive_rate(ok) or 0.0,
        n_placebos=len(effects),
        histogram=histogram(effects, config.bin_width, config.max_bins),
    )
