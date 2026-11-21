"""Multiple comparisons, verdicts, methods agreement, and Effect assembly (PRD §5.6).

- **Benjamini-Hochberg** q-values over a family of Model A p-values: the
  city x offense grid, and separately the national pooled offense family.
- **Verdict** per estimate:
    ``increase``  if the 95% interval is entirely > 0 and q < 0.05 and placebo p < 0.05
    ``decrease``  if the 95% interval is entirely < 0 and q < 0.05 and placebo p < 0.05
    ``no_detectable_change`` otherwise
    ``insufficient_data`` when the series fails the minimum-data checks
- **Methods agreement**: Model A and Model B agree when both intervals exclude 0 with the
  same sign, or both include 0; otherwise they disagree. ``None`` if B is missing.
- **Insufficient data**: Model A failed (it already rejects short or all-zero
  pre-periods), fewer than ``min_pre_days`` of pre-period, a post window shorter than
  ``min_post_days`` (PRD §3: 28 days), or an all-zero post-period (a reporting outage
  rather than a measurable change).

Published numbers are rounded first (effects to 2 decimals, which is monotonic so
interval order survives; q and placebo p to 4) and the verdict is decided on the
rounded values, so it always matches what the contract re-checks.
Pure functions: no I/O.
"""

import datetime as dt
import math
from collections.abc import Hashable, Mapping, Sequence
from dataclasses import dataclass, field

import numpy as np
from pydantic import BaseModel, ConfigDict, Field

from gta6fx.models.bsts import BstsResult
from gta6fx.models.its import ItsResult
from gta6fx.models.placebo import placebo_p_value
from gta6fx.models.pooling import PooledEffect
from gta6fx_contracts import ALPHA, Effect, ItsEffect, Verdict

__all__ = [
    "GridCell",
    "PooledCell",
    "VerdictConfig",
    "assemble_grid",
    "assemble_pooled",
    "benjamini_hochberg",
    "build_effect",
    "decide_verdict",
    "insufficient_effect",
    "insufficient_reason",
    "methods_agree",
]

_DECIMALS = 2  # effect percentages
_P_DECIMALS = 4  # q-values and placebo p-values


class VerdictConfig(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    alpha: float = Field(default=ALPHA, gt=0, lt=1)
    min_pre_days: int = Field(default=364, ge=28)  # a year: annual seasonality is estimable
    min_post_days: int = Field(default=28, ge=1)


# --------------------------------------------------------------------------------------
# building blocks
# --------------------------------------------------------------------------------------


def benjamini_hochberg(p_values: Sequence[float | None]) -> list[float | None]:
    """BH-adjusted q-values; ``None`` entries are skipped and stay ``None``."""
    present = [(i, float(p)) for i, p in enumerate(p_values) if p is not None]
    for _, p in present:
        if not (math.isfinite(p) and 0.0 <= p <= 1.0):
            raise ValueError(f"p-values must be in [0, 1], got {p}")
    out: list[float | None] = [None] * len(p_values)
    if not present:
        return out
    m = len(present)
    order = sorted(range(m), key=lambda j: present[j][1])
    ranked = np.array([present[j][1] for j in order]) * m / np.arange(1, m + 1)
    q_sorted = np.minimum(np.minimum.accumulate(ranked[::-1])[::-1], 1.0)
    for rank, j in enumerate(order):
        out[present[j][0]] = float(q_sorted[rank])
    return out


def decide_verdict(
    ci_low: float, ci_high: float, q_value: float, placebo_p: float, alpha: float = ALPHA
) -> Verdict:
    significant = q_value < alpha and placebo_p < alpha
    if significant and ci_low > 0:
        return Verdict.increase
    if significant and ci_high < 0:
        return Verdict.decrease
    return Verdict.no_detectable_change


def _sign(low: float, high: float) -> int:
    """+1 / -1 when the interval excludes 0 on that side, 0 when it includes 0."""
    return 1 if low > 0 else -1 if high < 0 else 0


def methods_agree(
    a_low: float, a_high: float, b_low: float | None, b_high: float | None
) -> bool | None:
    if b_low is None or b_high is None:
        return None
    return _sign(a_low, a_high) == _sign(b_low, b_high)


def _r(x: float) -> float:
    return round(float(x), _DECIMALS)


def _interval(point: float, low: float, high: float) -> tuple[float, float, float]:
    """Rounded and ordered: low <= point <= high even if simulation noise inverted them."""
    p, lo, hi = _r(point), _r(low), _r(high)
    return p, min(lo, p), max(hi, p)


def insufficient_effect(window_days: int, data_through: dt.date) -> Effect:
    return Effect(
        effect_pct=None,
        ci_low=None,
        ci_high=None,
        verdict=Verdict.insufficient_data,
        placebo_p=None,
        q_value=None,
        methods_agree=None,
        window_days=max(0, window_days),
        data_through=data_through,
    )


def build_effect(
    effect_pct: float,
    ci_low: float,
    ci_high: float,
    *,
    q_value: float,
    placebo_p: float,
    window_days: int,
    data_through: dt.date,
    its: ItsEffect | None = None,
    alpha: float = ALPHA,
) -> Effect:
    """A contract Effect whose verdict and methods agreement follow the PRD rules,
    evaluated on the rounded (published) numbers. ``its`` is the Model B cross-check."""
    p, lo, hi = _interval(effect_pct, ci_low, ci_high)
    agree = methods_agree(lo, hi, its.ci_low, its.ci_high) if its is not None else None
    q, pp = (round(min(max(v, 0.0), 1.0), _P_DECIMALS) for v in (q_value, placebo_p))
    return Effect(
        effect_pct=p,
        ci_low=lo,
        ci_high=hi,
        verdict=decide_verdict(lo, hi, q, pp, alpha),
        placebo_p=pp,
        q_value=q,
        methods_agree=agree,
        window_days=window_days,
        data_through=data_through,
        its=its,
    )


def _its_effect(point: float | None, low: float | None, high: float | None) -> ItsEffect | None:
    if point is None or low is None or high is None:
        return None
    p, lo, hi = _interval(point, low, high)
    return ItsEffect(level_pct=p, ci_low=lo, ci_high=hi)


def _its_block(its: ItsResult | None) -> ItsEffect | None:
    if its is None or its.failed:
        return None
    return _its_effect(its.level_change_pct, its.level_ci_low, its.level_ci_high)


def _period_days(r: BstsResult) -> int:
    return 7 if r.granularity == "weekly" else 1


def window_days(r: BstsResult) -> int:
    return r.n_post * _period_days(r)


def insufficient_reason(r: BstsResult, config: VerdictConfig | None = None) -> str | None:
    """Why a Model A result cannot carry a verdict, or ``None`` if it can."""
    config = config or VerdictConfig()
    if r.failed:
        return r.reason or "model A failed"
    if r.relative_effect_pct is None or r.rel_ci_low is None or r.rel_ci_high is None:
        return "model A returned no effect"
    if r.p_value is None:
        return "model A returned no p-value"
    if r.n_pre * _period_days(r) < config.min_pre_days:
        return f"pre-period shorter than {config.min_pre_days} days"
    if window_days(r) < config.min_post_days:
        return f"post window shorter than {config.min_post_days} days"
    if not r.observed_total:
        return "all-zero post-period"
    return None


# --------------------------------------------------------------------------------------
# city x offense grid
# --------------------------------------------------------------------------------------


@dataclass(frozen=True)
class GridCell:
    """Everything needed to publish one city x offense estimate."""

    bsts: BstsResult
    data_through: dt.date
    placebo_effects: Sequence[float] = field(default_factory=tuple)
    its: ItsResult | None = None
    stale: bool = False


def assemble_grid[K: Hashable](
    cells: Mapping[K, GridCell], config: VerdictConfig | None = None
) -> dict[K, Effect]:
    """Effects for the whole grid. BH runs over the cells that can carry a verdict;
    stale cities are still estimated and shown, but excluded from pooling elsewhere."""
    config = config or VerdictConfig()
    keys = list(cells)
    reasons = {k: insufficient_reason(cells[k].bsts, config) for k in keys}
    usable = [k for k in keys if reasons[k] is None]
    q_values = benjamini_hochberg([cells[k].bsts.p_value for k in usable])
    q_by_key = dict(zip(usable, q_values, strict=True))

    out: dict[K, Effect] = {}
    for k in keys:
        cell = cells[k]
        r = cell.bsts
        if reasons[k] is not None:
            out[k] = insufficient_effect(window_days(r), cell.data_through)
            continue
        assert r.relative_effect_pct is not None
        assert r.rel_ci_low is not None
        assert r.rel_ci_high is not None
        q = q_by_key[k]
        assert q is not None
        out[k] = build_effect(
            r.relative_effect_pct,
            r.rel_ci_low,
            r.rel_ci_high,
            q_value=q,
            placebo_p=placebo_p_value(r.relative_effect_pct, cell.placebo_effects),
            window_days=window_days(r),
            data_through=cell.data_through,
            its=_its_block(cell.its),
            alpha=config.alpha,
        )
    return out


# --------------------------------------------------------------------------------------
# national pooled family
# --------------------------------------------------------------------------------------


@dataclass(frozen=True)
class PooledCell:
    """A national pooled estimate (one offense group) plus its pooled placebo effects.

    ``pooled_its`` is the DL pooling of the cities' Model B level changes, used for the
    methods-agreement badge.
    """

    pooled: PooledEffect | None
    window_days: int
    data_through: dt.date
    placebo_effects: Sequence[float] = field(default_factory=tuple)
    pooled_its: PooledEffect | None = None


def assemble_pooled[K: Hashable](
    cells: Mapping[K, PooledCell], config: VerdictConfig | None = None
) -> dict[K, Effect]:
    """Effects for the national pooled family, with BH across that family."""
    config = config or VerdictConfig()
    keys = list(cells)
    usable = [
        k
        for k in keys
        if cells[k].pooled is not None and cells[k].window_days >= config.min_post_days
    ]
    q_values = benjamini_hochberg([cells[k].pooled.p_value for k in usable])  # type: ignore[union-attr]
    q_by_key = dict(zip(usable, q_values, strict=True))

    out: dict[K, Effect] = {}
    for k in keys:
        cell = cells[k]
        pooled = cell.pooled
        if k not in q_by_key or pooled is None:
            out[k] = insufficient_effect(cell.window_days, cell.data_through)
            continue
        q = q_by_key[k]
        assert q is not None
        b = cell.pooled_its
        out[k] = build_effect(
            pooled.effect_pct,
            pooled.ci_low,
            pooled.ci_high,
            q_value=q,
            placebo_p=placebo_p_value(pooled.effect_pct, cell.placebo_effects),
            window_days=cell.window_days,
            data_through=cell.data_through,
            its=_its_effect(b.effect_pct, b.ci_low, b.ci_high) if b is not None else None,
            alpha=config.alpha,
        )
    return out
