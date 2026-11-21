"""DerSimonian-Laird pooling of city effects (PRD §5.6) and the synthetic null check."""

import datetime as dt
import math
from collections.abc import Iterator
from concurrent.futures import Executor

import pytest
from synthetic.runners import city_with_placebos_once, make_pool, run_bsts_cities

from gta6fx.models.pooling import (
    CityEstimate,
    dersimonian_laird,
    pool_city_effects,
    pool_placebo_effects,
    to_log_scale,
)
from gta6fx.models.verdict import PooledCell, assemble_pooled, build_effect
from gta6fx_contracts import Verdict

# ------------------------------------------------------------------ scale conversion


def test_to_log_scale_round_trip() -> None:
    y, se = to_log_scale(10.0, 0.0, 21.0)
    assert y == pytest.approx(math.log(1.1))
    assert se == pytest.approx((math.log(1.21) - 0.0) / (2 * 1.959963984540054))


@pytest.mark.parametrize(
    ("effect", "low", "high"), [(-100.0, -100.0, 5.0), (5.0, 6.0, 7.0), (1.0, -2.0, 0.5)]
)
def test_to_log_scale_rejects_invalid(effect: float, low: float, high: float) -> None:
    with pytest.raises(ValueError, match=r"interval|-100"):
        to_log_scale(effect, low, high)


# ------------------------------------------------------------------ DL estimator


def test_dl_matches_hand_computed_example() -> None:
    # y = (0, 2, 4), se = 1: w = 1, y_FE = 2, Q = 8, C = 3 - 3/3 = 2,
    # tau2 = (8 - 2) / 2 = 3, w* = 1/4, mu = 2, se = 1/sqrt(3/4), I2 = 6/8.
    r = dersimonian_laird([0.0, 2.0, 4.0], [1.0, 1.0, 1.0])
    assert r.q == pytest.approx(8.0, abs=1e-12)
    assert r.tau2 == pytest.approx(3.0, abs=1e-12)
    assert r.estimate == pytest.approx(2.0, abs=1e-12)
    assert r.se == pytest.approx(1 / math.sqrt(0.75), abs=1e-6)
    assert r.i2 == pytest.approx(0.75, abs=1e-12)
    assert r.ci_low == pytest.approx(2.0 - 1.959963984540054 / math.sqrt(0.75), abs=1e-6)
    assert r.k == 3


#: BCG vaccine trials (Colditz et al. 1994): tpos, tneg, cpos, cneg.
BCG = [
    (4, 119, 11, 128), (6, 300, 29, 274), (3, 228, 11, 209), (62, 13536, 248, 12619),
    (33, 5036, 47, 5761), (180, 1361, 372, 1079), (8, 2537, 10, 619), (505, 87886, 499, 87892),
    (29, 7470, 45, 7232), (17, 1699, 65, 1600), (186, 50448, 141, 27197), (5, 2493, 3, 2338),
    (27, 16886, 29, 17825),
]  # fmt: skip


def test_dl_matches_textbook_bcg_example() -> None:
    """Published DL results (metafor ``rma(method="DL")`` on log risk ratios):
    estimate -0.7141 (se 0.1787), tau2 0.3088, I2 92.12%, Q 152.2330."""
    y = [math.log((a / (a + b)) / (c / (c + d))) for a, b, c, d in BCG]
    se = [math.sqrt(1 / a - 1 / (a + b) + 1 / c - 1 / (c + d)) for a, b, c, d in BCG]
    r = dersimonian_laird(y, se)
    assert r.estimate == pytest.approx(-0.7141, abs=1e-4)
    assert r.se == pytest.approx(0.1787, abs=1e-4)
    assert r.tau2 == pytest.approx(0.3088, abs=1e-4)
    assert r.i2 == pytest.approx(0.9212, abs=1e-4)
    assert r.q == pytest.approx(152.2330, abs=1e-4)
    assert (r.ci_low, r.ci_high) == pytest.approx((-1.0644, -0.3638), abs=1e-4)


def test_homogeneous_inputs_give_zero_tau2() -> None:
    r = dersimonian_laird([0.05, 0.05, 0.05, 0.05], [0.02, 0.03, 0.04, 0.05])
    assert r.tau2 == 0.0
    assert r.i2 == 0.0
    assert r.estimate == pytest.approx(0.05)
    # tau2 = 0 -> fixed-effect standard error
    w = [1 / s**2 for s in (0.02, 0.03, 0.04, 0.05)]
    assert r.se == pytest.approx(1 / math.sqrt(sum(w)), abs=1e-12)


def test_low_heterogeneity_is_truncated_at_zero() -> None:
    r = dersimonian_laird([0.1, 0.3, -0.05], [0.1, 0.2, 0.15])  # Q = 1.98 < df = 2
    assert r.tau2 == 0.0
    assert r.estimate == pytest.approx(15.27777777 / 169.44444444, abs=1e-6)


def test_single_study_passes_through() -> None:
    r = dersimonian_laird([0.2], [0.1])
    assert (r.estimate, r.se, r.tau2, r.k) == (pytest.approx(0.2), pytest.approx(0.1), 0.0, 1)


@pytest.mark.parametrize(
    ("y", "se"), [([], []), ([0.1], [0.0]), ([0.1, 0.2], [0.1]), ([math.nan], [0.1])]
)
def test_dl_rejects_bad_inputs(y: list[float], se: list[float]) -> None:
    with pytest.raises(ValueError):  # noqa: PT011
        dersimonian_laird(y, se)


# ------------------------------------------------------------------ city pooling


def test_pool_city_effects_excludes_stale_insufficient_and_missing() -> None:
    good = [CityEstimate("a", -2.0, -6.0, 2.0), CityEstimate("b", 1.0, -3.0, 5.0)]
    bad = [
        CityEstimate("stale", 40.0, 30.0, 50.0, stale=True),
        CityEstimate("thin", 40.0, 30.0, 50.0, insufficient=True),
        CityEstimate("none", None, None, None),
        CityEstimate("flat", 3.0, 3.0, 3.0),
    ]
    pooled = pool_city_effects([*good, *bad])
    assert pooled is not None
    assert pooled.cities == ("a", "b")
    assert pooled.k == 2
    assert pooled.ci_low < pooled.effect_pct < pooled.ci_high
    assert pooled == pool_city_effects(good)


def test_pool_city_effects_back_transforms_to_percent() -> None:
    pooled = pool_city_effects([CityEstimate("a", 10.0, 0.0, 21.0)])
    assert pooled is not None
    assert pooled.effect_pct == pytest.approx(10.0)
    assert (pooled.ci_low, pooled.ci_high) == pytest.approx((0.0, 21.0))


def test_pool_city_effects_empty_is_none() -> None:
    assert pool_city_effects([]) is None
    assert pool_city_effects([CityEstimate("s", 1.0, 0.0, 2.0, stale=True)]) is None


def test_pool_placebo_effects_groups_by_date_and_needs_min_cities() -> None:
    d1, d2 = dt.date(2024, 11, 19), dt.date(2025, 11, 19)
    by_date = {
        d2: [CityEstimate("a", 2.0, -2.0, 6.0), CityEstimate("b", 2.0, -1.0, 5.0)],
        d1: [CityEstimate("a", -1.0, -5.0, 3.0), CityEstimate("b", -1.0, -4.0, 2.0)],
        dt.date(2023, 1, 1): [CityEstimate("a", 9.0, 5.0, 13.0)],  # only one city
    }
    out = pool_placebo_effects(by_date, min_cities=2)
    assert out == pytest.approx([-1.0, 2.0])


# ------------------------------------------------------------------ synthetic null


@pytest.fixture(scope="module")
def pool() -> Iterator[Executor]:
    with make_pool() as p:
        yield p


N_CITIES = 10
N_SIMS = 12


def test_pooled_null_is_no_detectable_change(pool: Executor) -> None:
    """10 fake cities with no effect: the pooled verdict is no_detectable_change in >= 90%
    of simulations. The placebo gate is held open (placebo_p = 0), which makes this a
    stricter test than the full rule: only the pooled interval and q decide."""
    results = run_bsts_cities(N_CITIES, range(N_SIMS), start=dt.date(2024, 7, 1), pool=pool)
    verdicts = []
    for sim in results:
        assert not any(r.failed for r in sim)
        pooled = pool_city_effects(
            CityEstimate(f"c{i}", r.relative_effect_pct, r.rel_ci_low, r.rel_ci_high)
            for i, r in enumerate(sim)
        )
        assert pooled is not None
        assert pooled.k == N_CITIES
        effect = build_effect(
            pooled.effect_pct,
            pooled.ci_low,
            pooled.ci_high,
            q_value=pooled.p_value,  # a family of one: q = p
            placebo_p=0.0,
            window_days=84,
            data_through=dt.date(2027, 2, 10),
        )
        verdicts.append(effect.verdict)
    share = sum(v is Verdict.no_detectable_change for v in verdicts) / len(verdicts)
    assert share >= 0.90, verdicts


@pytest.mark.slow
def test_pooled_null_full_rule_slow() -> None:
    """Same check with the full verdict rule: per-city placebos on shared dates, pooled
    placebo distribution, BH over the family. 10 cities x 10 simulations."""
    start, post, n_sims = dt.date(2023, 7, 1), 84, 10
    jobs = [(s, c, start, post, 400, 6) for s in range(500, 500 + n_sims) for c in range(10)]
    with make_pool() as p:
        flat = list(p.map(city_with_placebos_once, jobs))
    verdicts = []
    for s in range(n_sims):
        sim = flat[s * 10 : (s + 1) * 10]
        reals = [r for r, _ in sim]
        assert not any(r.failed for r in reals)
        by_date: dict[object, list[CityEstimate]] = {}
        for i, (_, outs) in enumerate(sim):
            for o in outs:
                if not o.failed:
                    est = CityEstimate(f"c{i}", o.effect_pct, o.ci_low, o.ci_high)
                    by_date.setdefault(o.date, []).append(est)
        placebos = pool_placebo_effects(by_date, min_cities=5)
        assert len(placebos) >= 8
        pooled = pool_city_effects(
            CityEstimate(f"c{i}", r.relative_effect_pct, r.rel_ci_low, r.rel_ci_high)
            for i, r in enumerate(reals)
        )
        cell = PooledCell(pooled, post, dt.date(2027, 2, 10), placebos)
        verdicts.append(assemble_pooled({"all_total": cell})["all_total"].verdict)
    share = sum(v is Verdict.no_detectable_change for v in verdicts) / n_sims
    assert share >= 0.90, verdicts
