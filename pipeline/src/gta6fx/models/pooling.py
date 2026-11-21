"""National city-pooled estimates: DerSimonian-Laird random-effects meta-analysis (PRD §5.6).

Each city's Model A relative effect (percent, with a 95% interval) is moved to the
log-ratio scale, where the interval is roughly symmetric:

    y_i  = log(1 + effect_i / 100)
    se_i = (log(1 + hi_i / 100) - log(1 + lo_i / 100)) / (2 z)

The DL estimator then gives

    w_i   = 1 / se_i^2,  y_FE = sum(w y) / sum(w),  Q = sum(w (y - y_FE)^2)
    tau^2 = max(0, (Q - (k - 1)) / (sum(w) - sum(w^2) / sum(w)))
    w*_i  = 1 / (se_i^2 + tau^2),  mu = sum(w* y) / sum(w*),  se(mu) = 1 / sqrt(sum(w*))
    I^2   = max(0, (Q - (k - 1)) / Q)

and the pooled effect and interval are back-transformed: ``100 * (exp(.) - 1)``.
Stale cities, insufficient-data cells, and failed fits are excluded (PRD §7.4).

Pure functions: no I/O.
"""

import math
from collections.abc import Hashable, Iterable, Mapping, Sequence
from dataclasses import dataclass

import numpy as np
from scipy import stats

__all__ = [
    "CityEstimate",
    "MetaResult",
    "PooledEffect",
    "dersimonian_laird",
    "pool_city_effects",
    "pool_placebo_effects",
    "to_log_scale",
]


@dataclass(frozen=True)
class CityEstimate:
    """One city's relative effect (%) and its interval, as input to pooling."""

    slug: str
    effect_pct: float | None
    ci_low: float | None
    ci_high: float | None
    stale: bool = False
    insufficient: bool = False


@dataclass(frozen=True)
class MetaResult:
    """DL result on the analysis (log-ratio) scale."""

    estimate: float
    se: float
    ci_low: float
    ci_high: float
    p_value: float
    tau2: float
    i2: float
    q: float
    k: int


@dataclass(frozen=True)
class PooledEffect:
    """Back-transformed pooled effect in percent, with the meta-analysis behind it."""

    effect_pct: float
    ci_low: float
    ci_high: float
    p_value: float
    tau2: float
    i2: float
    k: int
    cities: tuple[str, ...]


def _z(level: float) -> float:
    return float(stats.norm.ppf(0.5 + level / 2))


def _pct(x: float) -> float:
    return 100.0 * math.expm1(x)


def to_log_scale(
    effect_pct: float, ci_low: float, ci_high: float, level: float = 0.95
) -> tuple[float, float]:
    """(log-ratio, standard error) from a percent effect and its interval."""
    if min(effect_pct, ci_low, ci_high) <= -100.0:
        raise ValueError("relative effects must be > -100%")
    if not ci_low <= effect_pct <= ci_high:
        raise ValueError("interval must satisfy ci_low <= effect <= ci_high")
    lo, hi = math.log1p(ci_low / 100.0), math.log1p(ci_high / 100.0)
    return math.log1p(effect_pct / 100.0), (hi - lo) / (2.0 * _z(level))


def dersimonian_laird(y: Sequence[float], se: Sequence[float], level: float = 0.95) -> MetaResult:
    """Random-effects pooling of estimates ``y`` with standard errors ``se``."""
    ya = np.asarray(y, dtype=np.float64)
    sa = np.asarray(se, dtype=np.float64)
    if ya.shape != sa.shape or ya.ndim != 1:
        raise ValueError("y and se must be 1-D and the same length")
    k = int(ya.size)
    if k == 0:
        raise ValueError("need at least one estimate")
    if not (np.isfinite(ya).all() and np.isfinite(sa).all()) or (sa <= 0).any():
        raise ValueError("estimates must be finite with positive standard errors")

    w = 1.0 / sa**2
    y_fe = float((w * ya).sum() / w.sum())
    q = float((w * (ya - y_fe) ** 2).sum())
    df = k - 1
    c = float(w.sum() - (w**2).sum() / w.sum())
    tau2 = max(0.0, (q - df) / c) if k > 1 and c > 0 else 0.0
    i2 = max(0.0, (q - df) / q) if q > 0 else 0.0

    w_re = 1.0 / (sa**2 + tau2)
    mu = float((w_re * ya).sum() / w_re.sum())
    se_mu = float(1.0 / math.sqrt(w_re.sum()))
    z = _z(level)
    p = float(2.0 * stats.norm.sf(abs(mu / se_mu)))
    return MetaResult(mu, se_mu, mu - z * se_mu, mu + z * se_mu, p, tau2, i2, q, k)


def pool_city_effects(
    estimates: Iterable[CityEstimate], level: float = 0.95
) -> PooledEffect | None:
    """Pool usable city effects; ``None`` when no city qualifies."""
    usable = [
        e
        for e in estimates
        if not e.stale
        and not e.insufficient
        and e.effect_pct is not None
        and e.ci_low is not None
        and e.ci_high is not None
        and e.ci_high > e.ci_low  # a zero-width interval has no usable standard error
    ]
    if not usable:
        return None
    pairs = [to_log_scale(e.effect_pct, e.ci_low, e.ci_high, level) for e in usable]  # type: ignore[arg-type]
    meta = dersimonian_laird([p[0] for p in pairs], [p[1] for p in pairs], level)
    return PooledEffect(
        effect_pct=_pct(meta.estimate),
        ci_low=_pct(meta.ci_low),
        ci_high=_pct(meta.ci_high),
        p_value=meta.p_value,
        tau2=meta.tau2,
        i2=meta.i2,
        k=meta.k,
        cities=tuple(e.slug for e in usable),
    )


def pool_placebo_effects[K: Hashable](
    by_date: Mapping[K, Sequence[CityEstimate]],
    *,
    min_cities: int = 2,
    level: float = 0.95,
) -> list[float]:
    """Pooled placebo effects (%), one per placebo date shared by >= ``min_cities`` cities.

    Placebo dates are generated once per game (``placebo.placebo_dates``) so every city
    is evaluated on the same dates; pooling each date's city effects gives the null
    distribution of the national pooled estimate.
    """
    out: list[float] = []
    for key in sorted(by_date, key=str):
        pooled = pool_city_effects(by_date[key], level)
        if pooled is not None and pooled.k >= min_cities:
            out.append(pooled.effect_pct)
    return out
