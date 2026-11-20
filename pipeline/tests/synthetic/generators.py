"""Synthetic negative-binomial crime counts with a known effect at a launch date.

Used by every model test (CLAUDE.md §5): the truth is known, so coverage, power, and
false-positive rates can be measured. Everything is seeded.

Log mean = log(base) + trend + day-of-week + annual seasonality + holiday effects
         + optional AR(1) noise + log(1 + effect) on/after launch.
Counts are gamma-Poisson (NB2: var = mu + alpha * mu^2).

Holiday effects are applied through the same calendar columns the models use
(``gta6fx.transform.calendar.make_features``), so "features included" really means
the model can see the true holiday structure.
"""

import datetime as dt
from collections.abc import Mapping
from dataclasses import dataclass, field, replace

import numpy as np
import pandas as pd

from gta6fx.transform.calendar import CalendarConfig, make_features
from gta6fx.transform.granularity import to_weekly

GTA6_LAUNCH = dt.date(2026, 11, 19)

#: Multiplicative day-of-week profile, Monday first (weekends busier, as in most cities).
DEFAULT_DOW = (1.0, 0.97, 0.98, 1.0, 1.08, 1.15, 1.05)

#: Log-scale holiday effects on the calendar columns (spikes and dips).
DEFAULT_HOLIDAYS: Mapping[str, float] = {
    "new_years_day": 0.35,
    "july_4": 0.30,
    "halloween": 0.15,
    "thanksgiving": -0.25,
    "black_friday": 0.20,
    "christmas_eve": -0.15,
    "christmas": -0.30,
    "new_years_eve": 0.20,
}


@dataclass(frozen=True)
class SyntheticSpec:
    start: dt.date = dt.date(2023, 7, 1)
    launch: dt.date = GTA6_LAUNCH
    post_days: int = 84
    base_mean: float = 50.0
    trend_per_year: float = -0.03  # log-scale drift (secular decline)
    dow: tuple[float, ...] = DEFAULT_DOW
    annual_amplitude: float = 0.12  # summer peak
    holidays: Mapping[str, float] = field(default_factory=lambda: dict(DEFAULT_HOLIDAYS))
    effect: float = 0.0  # relative level change at launch, e.g. -0.10
    alpha: float = 0.04  # NB2 overdispersion
    ar_rho: float = 0.0  # AR(1) latent log noise
    ar_sd: float = 0.0

    @property
    def end(self) -> dt.date:
        return self.launch + dt.timedelta(days=self.post_days - 1)

    def with_(self, **kw: object) -> "SyntheticSpec":
        return replace(self, **kw)  # type: ignore[arg-type]


def expected_log_mean(spec: SyntheticSpec) -> pd.Series:
    """Log mean without the effect or noise."""
    idx = pd.date_range(spec.start, spec.end, freq="D")
    feats = make_features(idx, CalendarConfig())
    years = (idx - pd.Timestamp(spec.launch)).days.to_numpy() / 365.25
    dow = np.log(np.asarray(spec.dow))[idx.day_of_week.to_numpy()]
    doy = idx.day_of_year.to_numpy()
    annual = spec.annual_amplitude * np.sin(2 * np.pi * (doy - 105) / 365.25)  # peak ~July
    hol = np.zeros(len(idx))
    for name, eff in spec.holidays.items():
        hol += eff * feats[f"hol_{name}"].to_numpy()
    return pd.Series(
        np.log(spec.base_mean) + spec.trend_per_year * years + dow + annual + hol, index=idx
    )


def generate_daily(spec: SyntheticSpec, seed: int) -> pd.Series:
    rng = np.random.default_rng(seed)
    log_mu = expected_log_mean(spec).to_numpy()
    if spec.ar_sd > 0:
        noise = np.zeros(len(log_mu))
        for t in range(1, len(log_mu)):
            noise[t] = spec.ar_rho * noise[t - 1] + rng.normal(0, spec.ar_sd)
        log_mu = log_mu + noise
    idx = pd.date_range(spec.start, spec.end, freq="D")
    post = np.asarray(idx >= pd.Timestamp(spec.launch))
    mu = np.exp(log_mu) * np.where(post, 1.0 + spec.effect, 1.0)
    lam = mu * rng.gamma(1.0 / spec.alpha, spec.alpha, size=len(mu)) if spec.alpha > 0 else mu
    return pd.Series(rng.poisson(lam).astype(float), index=idx, name="count")


def generate_weekly(spec: SyntheticSpec, seed: int) -> pd.Series:
    """Monday-week sums of a daily series (partial edge weeks dropped)."""
    return to_weekly(generate_daily(spec, seed)).series


#: A low-count homicide-like series (~1/day, weekly modeling).
HOMICIDE_LIKE = SyntheticSpec(base_mean=1.2, alpha=0.1, holidays={}, annual_amplitude=0.15)
