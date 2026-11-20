"""Model B: interrupted time series with a negative binomial GLM (PRD §5.3).

    log E[y_t] = b0 + b_trend * t + features_t * g
                 + b_level * post_t + b_slope * weeks_since_launch_t

- ``t`` is years from launch (pre-period trend), ``post_t`` = 1 on/after launch,
  ``weeks_since_launch_t`` = 0 before launch
- NB2 dispersion ``alpha`` comes from a maximum-likelihood fit
  (``statsmodels`` ``NegativeBinomial``); if that fails, a profile-likelihood grid
  over alpha with the GLM is used instead
- coefficients and intervals come from ``GLM(family=NegativeBinomial(alpha))`` with
  model-based standard errors by default. HAC (Newey-West) is available, but on
  synthetic data it under-covered (FPR ~0.09 with 7 lags, even with AR(1) noise)
  while model-based SEs stayed calibrated (FPR 0.03-0.06); real-data calibration is
  checked by the placebo framework (PRD §5.5); the GLM scale is the Pearson
  chi2 / df, which fixes small-sample optimism on weekly low-count series
- linearly dependent feature columns (e.g. weekly Thanksgiving vs Black Friday
  counts) are dropped before fitting; the level/slope/trend terms are always kept
- level change = 100 * (exp(b_level) - 1) %; slope change per week likewise

Pure function: no I/O. It never raises; problems come back as ``failed=True``
with a reason.
"""

import datetime as dt
import math
import warnings
from typing import Literal

import numpy as np
import pandas as pd
import statsmodels.api as sm
from pydantic import BaseModel, ConfigDict, Field
from scipy import stats
from statsmodels.discrete.discrete_model import NegativeBinomial

from gta6fx.transform.calendar import drop_constant_columns

Granularity = Literal["daily", "weekly"]


class ItsConfig(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    cov_type: Literal["HAC", "nonrobust"] = "nonrobust"
    hac_maxlags_daily: int = Field(default=7, ge=0)
    hac_maxlags_weekly: int = Field(default=2, ge=0)
    max_iter: int = Field(default=200, ge=10)
    min_pre_daily: int = Field(default=180, ge=14)
    min_post_daily: int = Field(default=7, ge=1)
    min_pre_weekly: int = Field(default=52, ge=8)
    min_post_weekly: int = Field(default=2, ge=1)
    alpha_grid: tuple[float, ...] = (
        1e-4, 3e-4, 1e-3, 3e-3, 0.01, 0.02, 0.04, 0.07, 0.1, 0.15, 0.25, 0.4, 0.7, 1.0, 2.0
    )  # fmt: skip
    ci_level: float = Field(default=0.95, gt=0.5, lt=1.0)
    pearson_scale: bool = True


class ItsResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    failed: bool = False
    reason: str | None = None
    granularity: Granularity | None = None
    n_pre: int = 0
    n_post: int = 0
    n_excluded: int = 0  # rows straddling launch (weekly) or with missing values
    level_change_pct: float | None = None
    level_ci_low: float | None = None
    level_ci_high: float | None = None
    level_p_value: float | None = None
    slope_change_pct_per_week: float | None = None
    slope_ci_low: float | None = None
    slope_ci_high: float | None = None
    slope_p_value: float | None = None
    alpha: float | None = None  # NB2 dispersion
    alpha_method: Literal["mle", "profile"] | None = None
    pearson_dispersion: float | None = None  # Pearson chi2 / df; ~1 for a good fit
    converged: bool = False
    cov_type: str | None = None


def infer_granularity(index: pd.DatetimeIndex) -> Granularity:
    if len(index) < 2:
        raise ValueError("need at least two observations")
    step = pd.Series(index).diff().dropna().dt.days
    if (step == 1).all():
        return "daily"
    if (step % 7 == 0).all() and (index.day_of_week == 0).all():
        return "weekly"
    raise ValueError("index must be consecutive days or Monday weeks")


def _pct(x: float) -> float:
    return 100.0 * math.expm1(min(x, 700.0))


PROTECTED = ("const", "trend", "post", "slope")


def independent_columns(x: pd.DataFrame, protect: tuple[str, ...] = PROTECTED) -> pd.DataFrame:
    """Greedily keep columns that add rank, protected columns first."""
    order = [c for c in protect if c in x.columns] + [c for c in x.columns if c not in protect]
    kept: list[str] = []
    rank = 0
    for c in order:
        trial = np.linalg.matrix_rank(x[[*kept, c]].to_numpy(dtype=float))
        if trial > rank:
            kept.append(c)
            rank = trial
        elif c in protect:
            raise ValueError(f"design term {c!r} is collinear with the others")
    return x[[c for c in x.columns if c in kept]]


def design(
    series: pd.Series, features: pd.DataFrame, launch_date: dt.date, granularity: Granularity
) -> tuple[pd.Series, pd.DataFrame, int]:
    """Aligned (y, X, n_excluded). X has const, trend, the features, post, slope."""
    period = 1 if granularity == "daily" else 7
    idx = pd.DatetimeIndex(series.index)
    launch = pd.Timestamp(launch_date)
    end = idx + pd.Timedelta(days=period - 1)
    straddle = (idx < launch) & (end >= launch)
    feats = features.reindex(idx)
    ok = ~straddle & series.notna().to_numpy() & feats.notna().all(axis=1).to_numpy()
    y = series[ok].astype(float)
    use = pd.DatetimeIndex(y.index)
    days_from_launch = (use - launch).days.to_numpy()
    post = (use >= launch).astype(float)
    x = drop_constant_columns(feats[ok])
    x = x.assign(
        trend=days_from_launch / 365.25,
        post=post,
        slope=np.where(post > 0, days_from_launch / 7.0, 0.0),
    )
    x.insert(0, "const", 1.0)
    return y, independent_columns(x), int((~ok).sum())


def _alpha_mle(y: np.ndarray, x: np.ndarray, max_iter: int) -> float | None:
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            res = NegativeBinomial(y, x, loglike_method="nb2").fit(disp=0, maxiter=max_iter)
        alpha = float(res.params[-1])
        ok = bool(res.mle_retvals.get("converged", False))
    except Exception:
        return None
    return alpha if ok and math.isfinite(alpha) and 0 < alpha < 50 else None


def _alpha_profile(y: np.ndarray, x: np.ndarray, grid: tuple[float, ...]) -> float | None:
    best: tuple[float, float] | None = None
    for a in grid:
        try:
            with warnings.catch_warnings():
                warnings.simplefilter("ignore")
                fit = sm.GLM(y, x, family=sm.families.NegativeBinomial(alpha=a)).fit()
        except Exception:
            continue
        if fit.converged and math.isfinite(fit.llf) and (best is None or fit.llf > best[0]):
            best = (float(fit.llf), a)
    return best[1] if best else None


def fit_its(
    series: pd.Series,
    features: pd.DataFrame,
    launch_date: dt.date,
    config: ItsConfig | None = None,
) -> ItsResult:
    """Fit Model B on a daily or Monday-weekly count series (pre + post, no lag buffer)."""
    config = config or ItsConfig()
    try:
        return _fit(series, features, launch_date, config)
    except Exception as exc:  # never raise out of a model
        return ItsResult(failed=True, reason=f"{type(exc).__name__}: {exc}"[:300])


def _fit(
    series: pd.Series, features: pd.DataFrame, launch_date: dt.date, config: ItsConfig
) -> ItsResult:
    gran = infer_granularity(pd.DatetimeIndex(series.index))
    y, x, n_excluded = design(series, features, launch_date, gran)
    n_post = int(x["post"].sum())
    n_pre = len(y) - n_post
    base = ItsResult(granularity=gran, n_pre=n_pre, n_post=n_post, n_excluded=n_excluded)
    min_pre, min_post = (
        (config.min_pre_daily, config.min_post_daily)
        if gran == "daily"
        else (config.min_pre_weekly, config.min_post_weekly)
    )
    if n_pre < min_pre or n_post < min_post:
        return base.model_copy(
            update={"failed": True, "reason": f"insufficient data (pre {n_pre}, post {n_post})"}
        )
    if (y < 0).any() or not np.allclose(y, np.round(y)):
        return base.model_copy(
            update={"failed": True, "reason": "counts must be non-negative integers"}
        )
    if y.sum() == 0:
        return base.model_copy(update={"failed": True, "reason": "all-zero series"})

    yv, xv = y.to_numpy(), x.to_numpy(dtype=float)
    alpha = _alpha_mle(yv, xv, config.max_iter)
    method: Literal["mle", "profile"] = "mle"
    if alpha is None:
        alpha, method = _alpha_profile(yv, xv, config.alpha_grid), "profile"
    if alpha is None:
        return base.model_copy(update={"failed": True, "reason": "could not estimate NB alpha"})

    maxlags = config.hac_maxlags_daily if gran == "daily" else config.hac_maxlags_weekly
    # Pearson scale (chi2 / df_resid): ~1 when alpha fits, and corrects small-sample
    # optimism when many terms are fit to few rows (weekly, low counts).
    kw: dict[str, object] = {
        "maxiter": config.max_iter,
        "scale": "X2" if config.pearson_scale else None,
    }
    if config.cov_type == "HAC":
        kw.update(cov_type="HAC", cov_kwds={"maxlags": maxlags})
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        fit = sm.GLM(yv, xv, family=sm.families.NegativeBinomial(alpha=alpha)).fit(**kw)
    names = list(x.columns)
    params = pd.Series(np.asarray(fit.params), index=names)
    bse = pd.Series(np.asarray(fit.bse), index=names)
    diag = {
        "alpha": alpha,
        "alpha_method": method,
        "converged": bool(fit.converged),
        "cov_type": config.cov_type,
        "pearson_dispersion": float(fit.pearson_chi2 / fit.df_resid) if fit.df_resid > 0 else None,
    }
    if not fit.converged:
        return base.model_copy(update={**diag, "failed": True, "reason": "GLM did not converge"})
    key = ["post", "slope"]
    if (bse[key] > 10).any():  # a log-scale SE this large means the term is not identified
        return base.model_copy(update={**diag, "failed": True, "reason": "unstable estimates"})
    if (
        not np.isfinite(params[["post", "slope"]]).all()
        or not np.isfinite(bse[["post", "slope"]]).all()
    ):
        return base.model_copy(update={**diag, "failed": True, "reason": "non-finite estimates"})

    z = float(stats.norm.ppf(0.5 + config.ci_level / 2))

    def summary(term: str) -> tuple[float, float, float, float]:
        b, se = float(params[term]), float(bse[term])
        p = float(2 * stats.norm.sf(abs(b / se))) if se > 0 else float("nan")
        return _pct(b), _pct(b - z * se), _pct(b + z * se), p

    lvl, lvl_lo, lvl_hi, lvl_p = summary("post")
    slp, slp_lo, slp_hi, slp_p = summary("slope")
    return base.model_copy(
        update={
            **diag,
            "level_change_pct": lvl,
            "level_ci_low": lvl_lo,
            "level_ci_high": lvl_hi,
            "level_p_value": lvl_p,
            "slope_change_pct_per_week": slp,
            "slope_ci_low": slp_lo,
            "slope_ci_high": slp_hi,
            "slope_p_value": slp_p,
        }
    )
