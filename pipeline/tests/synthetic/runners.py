"""Parallel simulation runners for model tests.

Module-level functions so spawned worker processes can import them.
"""

import datetime as dt
import os
from collections.abc import Iterable
from concurrent.futures import Executor, ProcessPoolExecutor
from dataclasses import dataclass
from typing import TYPE_CHECKING

from synthetic.generators import SyntheticSpec, generate_daily

if TYPE_CHECKING:
    from gta6fx.models.bsts import BstsResult
    from gta6fx.models.placebo import PlaceboOutcome


@dataclass(frozen=True)
class SimOutcome:
    effect: float
    seed: int
    failed: bool
    estimate: float | None
    low: float | None
    high: float | None

    def covers(self) -> bool:
        assert self.low is not None
        assert self.high is not None
        return self.low <= 100 * self.effect <= self.high

    def significant(self) -> bool:
        assert self.low is not None
        assert self.high is not None
        return not self.low <= 0 <= self.high


def bsts_once(args: tuple[float, int, dt.date, int, int]) -> SimOutcome:
    from gta6fx.models.bsts import BstsConfig, fit_bsts
    from gta6fx.transform.calendar import make_features

    effect, seed, start, post_days, n_sims = args
    spec = SyntheticSpec(start=start, effect=effect, post_days=post_days)
    y = generate_daily(spec, seed)
    r = fit_bsts(y, make_features(y.index), spec.launch, BstsConfig(n_sims=n_sims))
    return SimOutcome(effect, seed, r.failed, r.relative_effect_pct, r.rel_ci_low, r.rel_ci_high)


def make_pool() -> ProcessPoolExecutor:
    """A worker pool; reuse one per test module, since each worker start re-imports pandas
    and statsmodels (seconds)."""
    # One BLAS thread per worker: N processes x N threads would oversubscribe the CPU.
    for var in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS"):
        os.environ.setdefault(var, "1")
    return ProcessPoolExecutor(max_workers=min(8, os.cpu_count() or 2))


def run_bsts(
    effects: Iterable[float],
    seeds: Iterable[int],
    *,
    start: dt.date,
    post_days: int = 84,
    n_sims: int = 1000,
    pool: Executor | None = None,
) -> list[SimOutcome]:
    seeds = list(seeds)
    jobs = [(e, s, start, post_days, n_sims) for e in effects for s in seeds]
    if pool is not None:
        return list(pool.map(bsts_once, jobs))
    with make_pool() as own:
        return list(own.map(bsts_once, jobs))


#: Base daily means for fake cities (larger and smaller cities, as in the real panel).
CITY_BASES = (15.0, 25.0, 40.0, 60.0, 90.0, 120.0, 30.0, 50.0, 75.0, 20.0, 35.0, 110.0)


def bsts_city_once(args: tuple[float, int, int, dt.date, int, int]) -> "BstsResult":
    from gta6fx.models.bsts import BstsConfig, fit_bsts
    from gta6fx.transform.calendar import make_features

    effect, sim, city, start, post_days, n_sims = args
    base = CITY_BASES[city % len(CITY_BASES)]
    spec = SyntheticSpec(start=start, effect=effect, post_days=post_days, base_mean=base)
    y = generate_daily(spec, 10_000 * sim + city)
    r = fit_bsts(y, make_features(y.index), spec.launch, BstsConfig(n_sims=n_sims))
    return r.model_copy(update={"series": []})  # keep inter-process payloads small


def run_bsts_cities(
    n_cities: int,
    sims: Iterable[int],
    *,
    start: dt.date,
    effect: float = 0.0,
    post_days: int = 84,
    n_sims: int = 400,
    pool: Executor,
) -> list[list["BstsResult"]]:
    """Model A for ``n_cities`` independent fake cities per simulation."""
    sims = list(sims)
    jobs = [(effect, s, c, start, post_days, n_sims) for s in sims for c in range(n_cities)]
    flat = list(pool.map(bsts_city_once, jobs))
    return [flat[i * n_cities : (i + 1) * n_cities] for i in range(len(sims))]


def city_with_placebos_once(
    args: tuple[int, int, dt.date, int, int, int],
) -> tuple["BstsResult", list["PlaceboOutcome"]]:
    """One null city: the real Model A fit plus its placebo fits (serial, in this worker)."""
    from gta6fx.models.bsts import BstsConfig, fit_bsts
    from gta6fx.models.placebo import PlaceboConfig, placebo_dates, run_placebos
    from gta6fx.transform.calendar import make_features

    sim, city, start, post_days, n_sims, n_random = args
    base = CITY_BASES[city % len(CITY_BASES)]
    spec = SyntheticSpec(start=start, post_days=post_days, base_mean=base)
    y = generate_daily(spec, 10_000 * sim + city)
    feats = make_features(y.index)
    cfg = BstsConfig(n_sims=n_sims)
    real = fit_bsts(y, feats, spec.launch, cfg).model_copy(update={"series": []})
    dates = placebo_dates(spec.launch, start, post_days, PlaceboConfig(n_random=n_random))
    return real, run_placebos(y, feats, dates, post_days, cfg, launch_date=spec.launch)
