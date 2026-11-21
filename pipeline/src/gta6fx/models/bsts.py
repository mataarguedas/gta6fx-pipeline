"""Model A: structural time-series counterfactual (PRD §5.2). The headline model.

On ``log1p(count)``, fit on the pre-period only:

    y_t = level_t + seasonal_t + x_t' beta + e_t
    level_{t+1} = level_t + trend_t + u_t,  trend_{t+1} = trend_t + v_t   (local linear trend)
    seasonal: 7-day (daily mode only; weekly series have none)

with ``statsmodels`` ``UnobservedComponents``. The regression coefficients sit in the
state vector (``mle_regression=False``), so only the variances are optimized by MLE
(fast) and coefficient uncertainty flows into the forecast.

The post-period counterfactual is simulated: ``n_sims`` draws of the end-of-sample
state from its predicted distribution, propagated with state and observation shocks
using the post-period exogenous features, then ``expm1`` and clipped at 0. Effects
compare observed counts with each draw:

- relative effect  = sum(obs) / sum(cf) - 1   (reported in %)
- average effect   = mean(obs - cf) per period
- cumulative effect = sum(obs - cf)

Point estimates use the counterfactual mean; intervals are simulation quantiles. The
tail probability is the share of draws at least as extreme as what was observed, on
the smaller side: ``min(P(sum cf >= sum obs), P(sum cf <= sum obs))``; ``p_value``
is twice that (capped at 1).

Day-of-week dummies are dropped from the features in daily mode: the seasonal
component models the weekly pattern. Pure function: no I/O. It never raises.
"""

import datetime as dt
import math
import warnings
from typing import Literal

import numpy as np
import pandas as pd
from pydantic import BaseModel, ConfigDict, Field
from scipy import stats
from statsmodels.tsa.statespace.structural import UnobservedComponents

from gta6fx.models.common import Granularity, independent_columns, infer_granularity
from gta6fx.transform.calendar import drop_constant_columns
from gta6fx_contracts import SeriesPoint

TrendKind = Literal["local linear trend", "local level"]
_LOG_CLIP = 30.0  # keep expm1 finite for diverging draws


class BstsConfig(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    trend: TrendKind = "local linear trend"
    n_sims: int = Field(default=1000, ge=100, le=20_000)
    seed: int = 0
    ci_level: float = Field(default=0.95, gt=0.5, lt=1.0)
    max_iter: int = Field(default=500, ge=20)
    min_pre_daily: int = Field(default=180, ge=28)
    min_pre_weekly: int = Field(default=52, ge=12)
    min_post: int = Field(default=1, ge=1)


class BstsResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    failed: bool = False
    reason: str | None = None
    granularity: Granularity | None = None
    n_pre: int = 0
    n_post: int = 0
    n_excluded: int = 0
    observed_total: float | None = None
    cf_total: float | None = None
    relative_effect_pct: float | None = None
    rel_ci_low: float | None = None
    rel_ci_high: float | None = None
    average_effect: float | None = None
    avg_ci_low: float | None = None
    avg_ci_high: float | None = None
    cumulative_effect: float | None = None
    cum_ci_low: float | None = None
    cum_ci_high: float | None = None
    tail_probability: float | None = None
    p_value: float | None = None
    params: dict[str, float] = Field(default_factory=dict)
    converged: bool = False
    series: list[SeriesPoint] = Field(default_factory=list)


# --------------------------------------------------------------------------------------
# helpers
# --------------------------------------------------------------------------------------


def _matrix(m: np.ndarray) -> np.ndarray:
    """Time-invariant system matrices come back 2-D; time-varying ones 3-D."""
    return m[:, :, 0] if m.ndim == 3 else m


def _prepare(
    series: pd.Series, features: pd.DataFrame, launch_date: dt.date, gran: Granularity
) -> tuple[pd.Series, pd.DataFrame, np.ndarray, int]:
    """(y, X, post mask, n_excluded) with straddling weeks and NaN rows removed."""
    period = 1 if gran == "daily" else 7
    idx = pd.DatetimeIndex(series.index)
    launch = pd.Timestamp(launch_date)
    straddle = (idx < launch) & ((idx + pd.Timedelta(days=period - 1)) >= launch)
    feats = features.reindex(idx)
    if gran == "daily":
        feats = feats[[c for c in feats.columns if not c.startswith("dow_")]]
    ok = ~straddle & series.notna().to_numpy() & feats.notna().all(axis=1).to_numpy()
    y = series[ok].astype(float)
    x = feats[ok]
    post = np.asarray(pd.DatetimeIndex(y.index) >= launch)
    # Columns must vary (and be independent) within the pre-period, where beta is learned.
    pre_x = independent_columns(drop_constant_columns(x[~post]))
    return y, x[pre_x.columns], post, int((~ok).sum())


def _fit_uc(
    log_y: np.ndarray, x: np.ndarray, config: BstsConfig, seasonal: int | None
) -> tuple[object, bool]:
    kw: dict[str, object] = {"level": config.trend}
    if seasonal:
        kw["seasonal"] = seasonal
    if x.shape[1]:
        kw.update(exog=x, mle_regression=False)
    model = UnobservedComponents(log_y, **kw)
    start = _start_params(model.param_names, log_y, x, seasonal)
    res = None
    # The likelihood surface has several optima. Nelder-Mead from OLS-based starting
    # values found the best one (or tied) in every synthetic check, in fewer
    # evaluations than Powell; L-BFGS stalled at the zero-variance boundary.
    for method, start_params in (("nm", start), ("powell", None)):
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            res = model.fit(
                disp=False, maxiter=config.max_iter, method=method, start_params=start_params
            )
        if bool(res.mle_retvals.get("converged", False)) and np.isfinite(res.llf):
            return res, True
    return res, False


def _start_params(
    names: list[str], log_y: np.ndarray, x: np.ndarray, seasonal: int | None
) -> list[float]:
    """Irregular variance from an OLS fit (intercept, trend, day-of-week, features);
    small fractions of it for the stochastic level, trend, and seasonal variances."""
    n = len(log_y)
    cols = [np.ones(n), np.arange(n) / 365.25]
    if seasonal:
        cols.extend((np.arange(n) % seasonal == k).astype(float) for k in range(1, seasonal))
    a = np.column_stack([*cols, x]) if x.shape[1] else np.column_stack(cols)
    beta, *_ = np.linalg.lstsq(a, log_y, rcond=None)
    s2 = max(float(np.var(log_y - a @ beta)), 1e-6)
    share = {"sigma2.irregular": 1.0, "sigma2.level": 1e-3, "sigma2.trend": 1e-6}
    return [s2 * share.get(name, 1e-3) for name in names]


def _simulate(res: object, x_post: np.ndarray, horizon: int, n: int, seed: int) -> np.ndarray:
    """(n, horizon) draws of log1p counts for the post-period."""
    fr = res.filter_results  # type: ignore[attr-defined]
    model = res.model  # type: ignore[attr-defined]
    k = int(model.k_states)
    kx = x_post.shape[1]
    design = fr.design
    base = (design[0, : k - kx, 0] if design.ndim == 3 else design[0, : k - kx]).astype(float)
    transition = _matrix(fr.transition)
    selection = _matrix(fr.selection)
    state_sd = np.sqrt(np.clip(np.diag(_matrix(fr.state_cov)), 0.0, None))
    obs_sd = math.sqrt(max(float(_matrix(fr.obs_cov)[0, 0]), 0.0))

    rng = np.random.default_rng(seed)
    mean = np.asarray(res.predicted_state[:, -1], dtype=np.float64)  # type: ignore[attr-defined]
    cov = np.asarray(res.predicted_state_cov[:, :, -1], dtype=np.float64)  # type: ignore[attr-defined]
    cov = (cov + cov.T) / 2
    w, v = np.linalg.eigh(cov)
    alpha = mean + (rng.standard_normal((n, k)) * np.sqrt(np.clip(w, 0.0, None))) @ v.T

    z = np.concatenate([np.tile(base, (horizon, 1)), x_post], axis=1)
    out = np.empty((n, horizon))
    for t in range(horizon):
        out[:, t] = alpha @ z[t] + rng.standard_normal(n) * obs_sd
        shocks = rng.standard_normal((n, state_sd.size)) * state_sd
        alpha = alpha @ transition.T + shocks @ selection.T
    return out


def _pre_band(res: object, z: float) -> tuple[np.ndarray, np.ndarray, np.ndarray, int]:
    """One-step-ahead in-sample band on the count scale, and the diffuse burn-in length."""
    pred = res.get_prediction()  # type: ignore[attr-defined]
    m = np.asarray(pred.predicted_mean, dtype=np.float64)
    sd = np.sqrt(np.clip(np.asarray(pred.var_pred_mean, dtype=np.float64), 0.0, None))
    burn = int(getattr(res, "loglikelihood_burn", 0) or 0)
    mean = np.clip(np.expm1(np.clip(m + sd**2 / 2, None, _LOG_CLIP)), 0.0, None)
    low = np.clip(np.expm1(np.clip(m - z * sd, None, _LOG_CLIP)), 0.0, None)
    high = np.clip(np.expm1(np.clip(m + z * sd, None, _LOG_CLIP)), 0.0, None)
    return mean, low, high, burn


# --------------------------------------------------------------------------------------
# entry point
# --------------------------------------------------------------------------------------


def fit_bsts(
    series: pd.Series,
    features: pd.DataFrame,
    launch_date: dt.date,
    config: BstsConfig | None = None,
) -> BstsResult:
    """Fit Model A on a daily or Monday-weekly count series (pre + post, no lag buffer)."""
    config = config or BstsConfig()
    try:
        return _fit(series, features, launch_date, config)
    except Exception as exc:  # never raise out of a model
        return BstsResult(failed=True, reason=f"{type(exc).__name__}: {exc}"[:300])


def _fit(
    series: pd.Series, features: pd.DataFrame, launch_date: dt.date, config: BstsConfig
) -> BstsResult:
    gran = infer_granularity(pd.DatetimeIndex(series.index))
    y, x, post, n_excluded = _prepare(series, features, launch_date, gran)
    n_post, n_pre = int(post.sum()), int((~post).sum())
    base = BstsResult(granularity=gran, n_pre=n_pre, n_post=n_post, n_excluded=n_excluded)
    min_pre = config.min_pre_daily if gran == "daily" else config.min_pre_weekly
    if n_pre < min_pre or n_post < config.min_post:
        return base.model_copy(
            update={"failed": True, "reason": f"insufficient data (pre {n_pre}, post {n_post})"}
        )
    yv = y.to_numpy()
    if (yv < 0).any() or not np.allclose(yv, np.round(yv)):
        return base.model_copy(
            update={"failed": True, "reason": "counts must be non-negative integers"}
        )
    if yv[~post].sum() == 0:
        return base.model_copy(update={"failed": True, "reason": "all-zero pre-period"})

    xv = x.to_numpy(dtype=np.float64)
    res, converged = _fit_uc(np.log1p(yv[~post]), xv[~post], config, 7 if gran == "daily" else None)
    params = {
        str(n): float(v)
        for n, v in zip(res.model.param_names, np.asarray(res.params), strict=True)  # type: ignore[attr-defined]
    }
    diag = {"converged": converged, "params": params}
    if not converged:
        return base.model_copy(update={**diag, "failed": True, "reason": "MLE did not converge"})

    sims = _simulate(res, xv[post], n_post, config.n_sims, config.seed)
    cf = np.clip(np.expm1(np.clip(sims, None, _LOG_CLIP)), 0.0, None)
    obs = yv[post]
    cf_sum = cf.sum(axis=1)
    if not np.isfinite(cf).all() or (cf_sum <= 0).any():
        return base.model_copy(
            update={**diag, "failed": True, "reason": "degenerate counterfactual draws"}
        )

    tail = (1 - config.ci_level) / 2
    q = [tail, 1 - tail]
    obs_sum = float(obs.sum())
    cf_mean = cf.mean(axis=0)
    rel = 100.0 * (obs_sum / cf_sum - 1.0)
    diff = obs - cf  # (n_sims, n_post)
    rel_lo, rel_hi = np.quantile(rel, q)
    cum_lo, cum_hi = np.quantile(diff.sum(axis=1), q)
    tail_p = float(min((cf_sum >= obs_sum).mean(), (cf_sum <= obs_sum).mean()))

    # published series: pre = one-step-ahead fit, post = simulated counterfactual band
    z = float(stats.norm.ppf(1 - tail))
    pre_mean, pre_low, pre_high, burn = _pre_band(res, z)
    post_low, post_high = np.quantile(cf, q, axis=0)
    points: list[SeriesPoint] = []
    pre_dates = pd.DatetimeIndex(y.index[~post])
    for i, d in enumerate(pre_dates):
        band = (None, None, None) if i < burn else (pre_low[i], pre_mean[i], pre_high[i])
        points.append(_point(d, yv[~post][i], band, is_post=False))
    for i, d in enumerate(pd.DatetimeIndex(y.index[post])):
        points.append(_point(d, obs[i], (post_low[i], cf_mean[i], post_high[i]), is_post=True))

    return base.model_copy(
        update={
            **diag,
            "observed_total": obs_sum,
            "cf_total": float(cf_mean.sum()),
            "relative_effect_pct": 100.0 * (obs_sum / float(cf_mean.sum()) - 1.0),
            "rel_ci_low": float(rel_lo),
            "rel_ci_high": float(rel_hi),
            "average_effect": float((obs - cf_mean).mean()),
            "avg_ci_low": float(cum_lo) / n_post,
            "avg_ci_high": float(cum_hi) / n_post,
            "cumulative_effect": float((obs - cf_mean).sum()),
            "cum_ci_low": float(cum_lo),
            "cum_ci_high": float(cum_hi),
            "tail_probability": tail_p,
            "p_value": min(1.0, 2.0 * tail_p),
            "series": points,
        }
    )


def _point(
    day: pd.Timestamp,
    observed: float,
    band: tuple[float | None, float | None, float | None],
    *,
    is_post: bool,
) -> SeriesPoint:
    low, mean, high = band
    if mean is not None and low is not None and high is not None:
        low, high = min(low, mean), max(high, mean)  # keep the contract's ordering exact
        low, mean, high = round(low, 3), round(mean, 3), round(high, 3)
    return SeriesPoint(
        date=day.date(),
        observed=float(observed),
        cf_mean=mean,
        cf_low=low,
        cf_high=high,
        is_post=is_post,
        is_lag_buffer=False,
    )
