"""Model C: dose-response difference-in-differences and event study (PRD §5.4).

Panel: city x period (weekly by default), ``y = log1p(count)``.

    y_ct = a_c + d_t + beta * (Post_t x Exposure_s(c)) + e_ct

- ``a_c`` city fixed effects absorb level differences; ``d_t`` period fixed effects
  absorb national shocks (Thanksgiving, Christmas, secular trends).
- ``Exposure`` is the state's post-launch Google Trends interest, z-scored across states
  (PRD §4.5); a city inherits its state's value; cities with null exposure are excluded.
- Both fixed effects are absorbed by alternating projections (exact for balanced panels,
  iterated to convergence otherwise), so daily panels need no dummy matrix.
- Inference is clustered by state. Exposure varies only between states and there are
  only ~12 of them, where analytic cluster-robust (CR1) standard errors are ~20% too
  small (measured on synthetic panels: null false-positive rate ~10%, and ~45% for the
  8-lead pre-trend Wald test). So p-values come from the **wild cluster restricted
  bootstrap** (Cameron, Gelbach & Miller 2008) with Webb six-point weights (Webb 2023),
  studentized with CR1 (``G/(G-1) * (N-1)/(N-K)``, ``K`` = regressors + period
  effects; city effects are nested in states). The 95% interval inverts the bootstrap
  test; the analytic CR1 standard error is kept for reference.
- ``beta_pct_per_sd = 100 * (exp(beta) - 1)``: change in crime associated with one
  standard deviation higher state-level interest.

Event study: exposure x event-week indicators for leads ``-leads..-2`` and lags
``0..lags`` on the window ``[-event_pre_weeks, lags]``. Week ``-1`` and the earlier
pre-weeks in the window (``< -leads``) form the reference; week ``-1`` is published
as the zero reference point. Per-week intervals are analytic (CR1, ``t(G - 1)``) for
display; the pre-trend p-value is a bootstrap joint Wald test that all lead
coefficients are 0 (restricted model: lags only).

Event weeks: daily rows use ``floor((date - launch) / 7)``. Weekly (Monday) rows:
the week containing the launch is dropped (it is in neither period); week 0 is the
first week starting on/after launch and week -1 the last week ending before it.
Rows after week ``lags`` are dropped from both regressions (PRD §3 caps the evaluation
window at 12 weeks).

Fewer than ``min_states`` states with exposure and cities -> ``insufficient_data``.
Pure functions: no I/O. ``fit_did`` never raises.
"""

import datetime as dt
import math
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from typing import Literal

import numpy as np
import pandas as pd
from pydantic import BaseModel, ConfigDict, Field
from scipy import sparse, stats

from gta6fx.db.records import DailyCount
from gta6fx.transform.granularity import to_weekly
from gta6fx_contracts import DidResult, EventStudyPoint, Verdict

__all__ = [
    "DidConfig",
    "DidFit",
    "Panel",
    "PanelGranularity",
    "build_panel",
    "event_weeks",
    "fit_did",
]

PanelGranularity = Literal["daily", "weekly"]
_REF_WEEK = -1


class DidConfig(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    leads: int = Field(default=8, ge=2, le=52)
    lags: int = Field(default=12, ge=0, le=52)
    event_pre_weeks: int = Field(default=26, ge=2, le=260)
    min_states: int = Field(default=8, ge=2)
    ci_level: float = Field(default=0.95, gt=0.5, lt=1.0)
    max_iter: int = Field(default=1000, ge=10)
    tol: float = Field(default=1e-10, gt=0)
    n_boot: int = Field(default=999, ge=99, le=20_000)
    seed: int = 0


@dataclass(frozen=True)
class Panel:
    """Long panel: one row per city x period with ``city``, ``state``, ``period``
    (Timestamp: the day, or the Monday of the week), ``count``, ``exposure``."""

    frame: pd.DataFrame
    granularity: PanelGranularity

    def __post_init__(self) -> None:
        need = {"city", "state", "period", "count", "exposure"}
        missing = need - set(self.frame.columns)
        if missing:
            raise ValueError(f"panel is missing columns {sorted(missing)}")
        if self.frame.duplicated(["city", "period"]).any():
            raise ValueError("panel has duplicate city x period rows")

    @property
    def data_through(self) -> dt.date | None:
        if self.frame.empty:
            return None
        last = pd.Timestamp(self.frame["period"].max())
        return (last + pd.Timedelta(days=6 if self.granularity == "weekly" else 0)).date()


@dataclass(frozen=True)
class DidFit:
    """Model C outcome on the analysis scale plus its contract form."""

    verdict: Verdict
    reason: str | None = None
    beta: float | None = None  # log scale, per SD of exposure
    se: float | None = None
    p_value: float | None = None
    pretrend_p: float | None = None
    n_obs: int = 0
    n_cities: int = 0
    n_states: int = 0
    data_through: dt.date | None = None
    event_study: list[EventStudyPoint] = field(default_factory=list)
    beta_pct_per_sd: float | None = None
    ci_low: float | None = None
    ci_high: float | None = None

    def to_contract(self, data_through: dt.date | None = None) -> DidResult:
        through = data_through or self.data_through
        if through is None:
            raise ValueError("data_through is required for an empty panel")
        return DidResult(
            beta_pct_per_sd=self.beta_pct_per_sd,
            ci_low=self.ci_low,
            ci_high=self.ci_high,
            pretrend_p=self.pretrend_p,
            verdict=self.verdict,
            data_through=through,
            n_cities=self.n_cities,
            n_states=self.n_states,
            event_study=self.event_study,
        )


# --------------------------------------------------------------------------------------
# panel construction
# --------------------------------------------------------------------------------------


def build_panel(
    rows: Iterable[DailyCount],
    city_states: Mapping[str, str],
    exposure: Mapping[str, float | None],
    granularity: PanelGranularity = "weekly",
) -> Panel:
    """Panel from daily-count rows (one offense group), each city's state, and the state
    exposure z-scores. Cities without a state or with null exposure are left out; weekly
    panels keep only complete Monday weeks per city."""
    by_city: dict[str, dict[dt.date, float]] = {}
    for r in rows:
        by_city.setdefault(r.city_slug, {})[r.date] = float(r.count)
    frames: list[pd.DataFrame] = []
    for city in sorted(by_city):
        state = city_states.get(city)
        z = exposure.get(state) if state is not None else None
        if state is None or z is None or not math.isfinite(z):
            continue
        s = pd.Series(by_city[city]).sort_index()
        s.index = pd.DatetimeIndex(s.index)
        if granularity == "weekly":
            s = to_weekly(s).series
        if s.empty:
            continue
        frames.append(
            pd.DataFrame(
                {
                    "city": city,
                    "state": state,
                    "period": pd.DatetimeIndex(s.index),
                    "count": s.to_numpy(dtype=float),
                    "exposure": float(z),
                }
            )
        )
    cols = ["city", "state", "period", "count", "exposure"]
    frame = pd.concat(frames, ignore_index=True) if frames else pd.DataFrame(columns=cols)
    return Panel(frame[cols], granularity)


def event_weeks(
    periods: pd.Series | pd.DatetimeIndex, launch_date: dt.date, granularity: PanelGranularity
) -> pd.Series:
    """Event week per period; ``NA`` for the weekly row that contains the launch day."""
    p = pd.DatetimeIndex(periods)
    launch = pd.Timestamp(launch_date)
    if granularity == "daily":
        return pd.Series(np.floor_divide((p - launch).days.to_numpy(), 7), dtype="Int64")
    if not (p.day_of_week == 0).all():
        raise ValueError("weekly periods must be Mondays")
    first_post = launch + pd.Timedelta(days=(7 - launch.day_of_week) % 7)
    last_pre = first_post - pd.Timedelta(days=7 if launch.day_of_week == 0 else 14)
    post = p >= first_post
    pre = p <= last_pre
    out = pd.Series(pd.NA, index=range(len(p)), dtype="Int64")
    out[post] = ((p[post] - first_post).days // 7).to_numpy()
    out[pre] = ((p[pre] - last_pre).days // 7 - 1).to_numpy()
    return out


# --------------------------------------------------------------------------------------
# estimation
# --------------------------------------------------------------------------------------

#: Webb (2023) six-point weights: mean 0, variance 1; recommended for ~12 clusters.
_WEBB = np.array([-math.sqrt(1.5), -1.0, -math.sqrt(0.5), math.sqrt(0.5), 1.0, math.sqrt(1.5)])


def _indicator(codes: np.ndarray) -> sparse.csr_matrix:
    n = codes.size
    return sparse.csr_matrix((np.ones(n), (np.arange(n), codes)), shape=(n, int(codes.max()) + 1))


@dataclass(frozen=True)
class _Design:
    """FE-demeaned outcome and regressors, plus what inference needs."""

    y: np.ndarray  # (n,)
    x: np.ndarray  # (n, k)
    cluster: sparse.csr_matrix  # (n, G) state indicators
    fe: tuple[sparse.csr_matrix, ...]  # city and period indicators
    fe_sizes: tuple[np.ndarray, ...]
    n_periods: int
    max_iter: int
    tol: float

    @property
    def n_g(self) -> int:
        return int(self.cluster.shape[1])

    @property
    def cr1(self) -> float:
        """CR1 factor ``G/(G-1) * (N-1)/(N-K)``; K counts regressors and period effects
        (city effects are nested in the state clusters)."""
        n, k = self.x.shape[0], self.x.shape[1] + self.n_periods
        if n - k <= 0 or self.n_g < 2:
            raise ValueError("not enough observations or clusters")
        return float(self.n_g / (self.n_g - 1) * (n - 1) / (n - k))

    def demean(self, m: np.ndarray) -> np.ndarray:
        """Sweep out both sets of fixed effects by alternating projections."""
        out = np.array(m, dtype=np.float64, copy=True)
        flat = out.ndim == 1
        if flat:
            out = out[:, None]
        for _ in range(self.max_iter):
            change = 0.0
            for d, size in zip(self.fe, self.fe_sizes, strict=True):
                means = (d.T @ out) / size[:, None]
                change = max(change, float(np.max(np.abs(means))))
                out -= d @ means
            if change < self.tol:
                break
        return out[:, 0] if flat else out

    def cluster_sum(self, m: np.ndarray) -> np.ndarray:
        """Per-cluster column sums, (G, ...)."""
        return np.asarray(self.cluster.T @ m)


def _design(frame: pd.DataFrame, regressors: np.ndarray, config: DidConfig) -> _Design:
    codes = [pd.factorize(frame[c], sort=True)[0].astype(np.intp) for c in ("city", "period")]
    fe = tuple(_indicator(c) for c in codes)
    sizes = tuple(np.bincount(c).astype(np.float64) for c in codes)
    cluster = _indicator(pd.factorize(frame["state"], sort=True)[0].astype(np.intp))
    raw = _Design(
        y=np.log1p(frame["count"].to_numpy(dtype=float)),
        x=np.asarray(regressors, dtype=np.float64).reshape(len(frame), -1),
        cluster=cluster,
        fe=fe,
        fe_sizes=sizes,
        n_periods=int(codes[1].max()) + 1,
        max_iter=config.max_iter,
        tol=config.tol,
    )
    both = raw.demean(np.column_stack([raw.y, raw.x]))
    return _Design(both[:, 0], both[:, 1:], cluster, fe, sizes, raw.n_periods, config.max_iter,
                   config.tol)  # fmt: skip


def _ols(d: _Design) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """(beta, CR1 vcov, (X'X)^-1)."""
    xtx_inv = np.linalg.pinv(d.x.T @ d.x)
    beta = xtx_inv @ (d.x.T @ d.y)
    scores = d.cluster_sum(d.x * (d.y - d.x @ beta)[:, None])  # (G, k)
    return beta, d.cr1 * xtx_inv @ (scores.T @ scores) @ xtx_inv, xtx_inv


def _weights(n_g: int, n_boot: int, seed: int) -> np.ndarray:
    return np.random.default_rng(seed).choice(_WEBB, size=(n_g, n_boot))


def _chunks(n_boot: int, size: int = 128) -> list[slice]:
    return [slice(i, min(i + size, n_boot)) for i in range(0, n_boot, size)]


@dataclass(frozen=True)
class _ScalarBoot:
    """Wild cluster restricted bootstrap for one regressor (Cameron, Gelbach & Miller 2008).

    Under ``H0: beta = b0`` the bootstrap outcome is ``x b0 + (y - x b0) * w_g``,
    re-demeaned. Everything the bootstrap t-statistics need reduces to per-cluster sums
    that are linear in ``b0``, so one pass over the data serves every ``b0`` (the CI is
    found by test inversion)."""

    sxx: float
    q_g: np.ndarray  # (G,)  sum x^2 per cluster
    pa: np.ndarray  # (G, B) sum x * M[y * w]
    pb: np.ndarray  # (G, B) sum x * M[x * w]
    cr1: float
    beta: float
    se: float

    @classmethod
    def build(cls, d: _Design, beta: float, se: float, config: DidConfig) -> "_ScalarBoot":
        x = d.x[:, 0]
        w = _weights(d.n_g, config.n_boot, config.seed)
        cl = d.cluster.indices  # row -> cluster code (one nonzero per row)
        pa = np.empty((d.n_g, config.n_boot))
        pb = np.empty_like(pa)
        for sl in _chunks(config.n_boot):
            wr = w[cl, sl]
            pa[:, sl] = d.cluster_sum(x[:, None] * d.demean(d.y[:, None] * wr))
            pb[:, sl] = d.cluster_sum(x[:, None] * d.demean(x[:, None] * wr))
        return cls(float(x @ x), d.cluster_sum(x * x), pa, pb, d.cr1, beta, se)

    def p_value(self, b0: float) -> float:
        dev = (self.pa.sum(axis=0) - b0 * self.pb.sum(axis=0)) / self.sxx  # beta* - b0
        scores = b0 * self.q_g[:, None] + self.pa - b0 * self.pb - (b0 + dev) * self.q_g[:, None]
        se_star = np.sqrt(self.cr1 * (scores**2).sum(axis=0)) / self.sxx
        t_star = np.divide(dev, se_star, out=np.zeros_like(dev), where=se_star > 0)
        t_obs = (self.beta - b0) / self.se if self.se > 0 else 0.0
        return float((1 + np.sum(np.abs(t_star) >= abs(t_obs))) / (1 + t_star.size))

    def interval(self, alpha: float, t_crit: float) -> tuple[float, float]:
        return self._bound(alpha, t_crit, -1.0), self._bound(alpha, t_crit, 1.0)

    def _bound(self, alpha: float, t_crit: float, side: float) -> float:
        inside, step = self.beta, max(self.se, 1e-12) * t_crit
        outside = self.beta + side * step
        for _ in range(40):  # expand until the bootstrap rejects
            if self.p_value(outside) <= alpha:
                break
            inside, outside = outside, outside + side * step
            step *= 2
        for _ in range(50):  # bisect the acceptance boundary
            mid = (inside + outside) / 2
            if self.p_value(mid) > alpha:
                inside = mid
            else:
                outside = mid
        return (inside + outside) / 2


def _wald_boot(
    d: _Design, beta: np.ndarray, vcov: np.ndarray, xtx_inv: np.ndarray, test: list[int],
    config: DidConfig,
) -> float | None:  # fmt: skip
    """Bootstrap Wald test of ``beta[test] = 0`` (restricted wild cluster bootstrap)."""
    q = len(test)
    v_t = vcov[np.ix_(test, test)]
    if q == 0 or np.linalg.matrix_rank(v_t) < q:
        return None
    wald = float(beta[test] @ np.linalg.solve(v_t, beta[test]))
    keep = [i for i in range(d.x.shape[1]) if i not in test]
    xr = d.x[:, keep]
    beta_r = np.linalg.lstsq(xr, d.y, rcond=None)[0] if keep else np.zeros(0)
    u_r = d.y - xr @ beta_r
    w = _weights(d.n_g, config.n_boot, config.seed + 1)
    cl = d.cluster.indices
    rows = xtx_inv[test, :]  # (q, k)
    stats_star = np.empty(config.n_boot)
    for sl in _chunks(config.n_boot):
        e = d.demean(u_r[:, None] * w[cl, sl])  # (n, b)
        dev = xtx_inv @ (d.x.T @ e)  # (k, b): beta* minus the restricted estimate
        u = e - d.x @ dev
        n_b = u.shape[1]
        scores = np.stack([d.cluster_sum(d.x * u[:, [j]]) for j in range(n_b)])  # (b, G, k)
        proj = scores @ rows.T  # (b, G, q)
        v_star = d.cr1 * np.einsum("bgi,bgj->bij", proj, proj)
        dl = dev[test, :].T  # (b, q)
        stats_star[sl] = np.einsum("bi,bi->b", dl, np.linalg.solve(v_star, dl[:, :, None])[..., 0])
    return float((1 + np.sum(stats_star >= wald)) / (1 + config.n_boot))


def _pct(x: float) -> float:
    return 100.0 * math.expm1(x)


def _band(b: float, low: float, high: float) -> tuple[float, float, float]:
    """(point, low, high) in percent, rounded to 2 decimals and kept ordered."""
    point, lo, hi = (round(_pct(v), 2) for v in (b, low, high))
    return point, min(lo, point), max(hi, point)


def _insufficient(reason: str, base: dict[str, object]) -> DidFit:
    return DidFit(verdict=Verdict.insufficient_data, reason=reason, **base)  # type: ignore[arg-type]


def fit_did(panel: Panel, launch_date: dt.date, config: DidConfig | None = None) -> DidFit:
    """Fit Model C on a panel (one offense group). Never raises."""
    config = config or DidConfig()
    try:
        return _fit(panel, launch_date, config)
    except Exception as exc:  # never raise out of a model
        return _insufficient(
            f"{type(exc).__name__}: {exc}"[:300], {"data_through": panel.data_through}
        )


def _fit(panel: Panel, launch_date: dt.date, config: DidConfig) -> DidFit:
    f = panel.frame
    f = f[f["count"].notna() & f["exposure"].notna()].reset_index(drop=True)
    if f.empty:
        return _insufficient("empty panel", {"data_through": panel.data_through})
    if (f["count"] < 0).any():
        raise ValueError("counts must be non-negative")
    week = event_weeks(f["period"], launch_date, panel.granularity)
    keep = week.notna().to_numpy() & (week.fillna(config.lags + 1) <= config.lags).to_numpy()
    f = f[keep].reset_index(drop=True)
    week = week[keep].reset_index(drop=True).astype(int)

    base: dict[str, object] = {
        "n_obs": len(f),
        "n_cities": int(f["city"].nunique()),
        "n_states": int(f["state"].nunique()),
        "data_through": panel.data_through,
    }
    n_states = int(f["state"].nunique())
    if n_states < config.min_states:
        return _insufficient(f"{n_states} states with exposure (need {config.min_states})", base)
    post = (week >= 0).to_numpy()
    if not post.any() or post.all():
        return _insufficient("panel needs both pre- and post-launch periods", base)
    if f["exposure"].nunique() < 2:
        return _insufficient("exposure does not vary across states", base)
    exposure = f["exposure"].to_numpy(dtype=float)
    alpha = 1 - config.ci_level

    # --- main DiD: analytic CR1 for the point SE, wild bootstrap for p and the interval
    d = _design(f, post * exposure, config)
    beta_v, vcov, _ = _ols(d)
    beta, se = float(beta_v[0]), math.sqrt(max(float(vcov[0, 0]), 0.0))
    t_crit = float(stats.t.ppf(1 - alpha / 2, d.n_g - 1))
    boot = _ScalarBoot.build(d, beta, se, config)
    p_value = boot.p_value(0.0)
    low, high = boot.interval(alpha, t_crit)
    point_r, lo_r, hi_r = _band(beta, low, high)
    verdict = Verdict.no_detectable_change
    if lo_r > 0:
        verdict = Verdict.increase
    elif hi_r < 0:
        verdict = Verdict.decrease

    # --- event study: analytic CR1 intervals per week, bootstrap Wald for the pre-trend
    in_window = (week >= -config.event_pre_weeks).to_numpy()
    fe = f[in_window].reset_index(drop=True)
    we, xe = week[in_window].to_numpy(), exposure[in_window]
    candidates = [*range(-config.leads, _REF_WEEK), *range(config.lags + 1)]
    terms = [k for k in candidates if (we == k).any()]
    es_points: list[EventStudyPoint] = []
    pretrend_p: float | None = None
    if terms:
        de = _design(fe, np.column_stack([(we == k) * xe for k in terms]), config)
        b_es, v_es, inv_es = _ols(de)
        t_es = float(stats.t.ppf(1 - alpha / 2, de.n_g - 1))
        coefs: dict[int, tuple[float, float, float]] = {_REF_WEEK: (0.0, 0.0, 0.0)}
        for i, k in enumerate(terms):
            s = math.sqrt(max(float(v_es[i, i]), 0.0))
            coefs[k] = _band(float(b_es[i]), float(b_es[i]) - t_es * s, float(b_es[i]) + t_es * s)
        es_points = [
            EventStudyPoint(week=k, coef=c, low=lo, high=hi)
            for k, (c, lo, hi) in sorted(coefs.items())
        ]
        leads = [i for i, k in enumerate(terms) if k < _REF_WEEK]
        p = _wald_boot(de, b_es, v_es, inv_es, leads, config)
        pretrend_p = None if p is None else round(p, 4)

    return DidFit(
        verdict=verdict,
        beta=beta,
        se=se,
        p_value=p_value,
        pretrend_p=pretrend_p,
        event_study=es_points,
        beta_pct_per_sd=point_r,
        ci_low=lo_r,
        ci_high=hi_r,
        **base,  # type: ignore[arg-type]
    )
