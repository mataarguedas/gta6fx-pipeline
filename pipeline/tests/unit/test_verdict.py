"""BH q-values, verdict rule, methods agreement, insufficiency, Effect assembly (PRD §5.6)."""

import datetime as dt
import itertools

import pytest
from hypothesis import given
from hypothesis import strategies as st
from statsmodels.stats.multitest import multipletests

from gta6fx.models.bsts import BstsResult
from gta6fx.models.its import ItsResult
from gta6fx.models.pooling import PooledEffect
from gta6fx.models.verdict import (
    GridCell,
    PooledCell,
    VerdictConfig,
    assemble_grid,
    assemble_pooled,
    benjamini_hochberg,
    build_effect,
    decide_verdict,
    insufficient_reason,
    methods_agree,
)
from gta6fx_contracts import Effect, Verdict

THROUGH = dt.date(2027, 2, 10)

# ------------------------------------------------------------------ Benjamini-Hochberg

P_REF = [0.005, 0.009, 0.019, 0.022, 0.051, 0.101, 0.361, 0.387]
#: hand-computed: p_i * m / i, then cumulative minimum from the largest p downward
Q_REF = [0.036, 0.036, 0.044, 0.044, 0.0816, 0.101 * 8 / 6, 0.387, 0.387]


def test_bh_matches_reference_vector() -> None:
    assert benjamini_hochberg(P_REF) == pytest.approx(Q_REF, abs=1e-12)


def test_bh_is_order_invariant_and_matches_statsmodels() -> None:
    shuffled = [0.361, 0.005, 0.101, 0.022, 0.387, 0.009, 0.051, 0.019]
    expected = multipletests(shuffled, method="fdr_bh")[1]
    assert benjamini_hochberg(shuffled) == pytest.approx(list(expected), abs=1e-12)


def test_bh_skips_none_and_caps_at_one() -> None:
    q = benjamini_hochberg([0.01, None, 0.04, 1.0])
    assert q[1] is None
    assert q == [pytest.approx(0.03), None, pytest.approx(0.04 * 3 / 2), 1.0]
    assert benjamini_hochberg([]) == []
    assert benjamini_hochberg([None]) == [None]


@pytest.mark.parametrize("bad", [-0.1, 1.2, float("nan")])
def test_bh_rejects_invalid_p(bad: float) -> None:
    with pytest.raises(ValueError, match="p-values"):
        benjamini_hochberg([0.1, bad])


# ------------------------------------------------------------------ verdict truth table

INTERVALS = {  # name -> (ci_low, ci_high)
    "positive": (1.0, 9.0),
    "negative": (-9.0, -1.0),
    "straddles": (-3.0, 4.0),
    "touches_zero_low": (0.0, 5.0),
    "touches_zero_high": (-5.0, 0.0),
}
Q_VALUES = {"q_sig": 0.01, "q_edge": 0.05, "q_ns": 0.3}
PLACEBO = {"pp_sig": 0.02, "pp_edge": 0.05, "pp_ns": 0.4}


def _expected(interval: str, q: str, pp: str) -> Verdict:
    if q != "q_sig" or pp != "pp_sig":  # both strictly < 0.05 required
        return Verdict.no_detectable_change
    return {"positive": Verdict.increase, "negative": Verdict.decrease}.get(
        interval, Verdict.no_detectable_change
    )


@pytest.mark.parametrize(
    ("interval", "q", "pp"), list(itertools.product(INTERVALS, Q_VALUES, PLACEBO))
)
def test_verdict_truth_table(interval: str, q: str, pp: str) -> None:
    lo, hi = INTERVALS[interval]
    verdict = decide_verdict(lo, hi, Q_VALUES[q], PLACEBO[pp])
    assert verdict is _expected(interval, q, pp)
    # and the contract agrees with the rule
    Effect(
        effect_pct=(lo + hi) / 2,
        ci_low=lo,
        ci_high=hi,
        verdict=verdict,
        placebo_p=PLACEBO[pp],
        q_value=Q_VALUES[q],
        methods_agree=True,
        window_days=28,
        data_through=THROUGH,
    )


# ------------------------------------------------------------------ methods agreement

AGREE_TABLE = [
    # (A interval, B interval, agree)
    ((1, 5), (2, 8), True),  # both positive
    ((-5, -1), (-8, -2), True),  # both negative
    ((-2, 3), (-1, 1), True),  # both include 0
    ((1, 5), (-8, -2), False),  # opposite signs
    ((1, 5), (-1, 4), False),  # A excludes 0, B includes it
    ((-2, 3), (-8, -2), False),  # A includes 0, B excludes it
    ((0, 5), (-1, 4), True),  # touching 0 counts as including it
]


@pytest.mark.parametrize(("a", "b", "agree"), AGREE_TABLE)
def test_methods_agree_truth_table(
    a: tuple[float, float], b: tuple[float, float], agree: bool
) -> None:
    assert methods_agree(*a, *b) is agree
    assert methods_agree(*b, *a) is agree  # symmetric


def test_methods_agree_without_model_b_is_none() -> None:
    assert methods_agree(1, 2, None, None) is None


# ------------------------------------------------------------------ insufficiency


def bsts(
    effect: float = 2.0,
    low: float = -3.0,
    high: float = 7.0,
    p: float = 0.4,
    *,
    n_pre: int = 1000,
    n_post: int = 84,
    granularity: str = "daily",
    observed: float = 4000.0,
    failed: bool = False,
) -> BstsResult:
    if failed:
        return BstsResult(failed=True, reason="MLE did not converge", n_pre=n_pre, n_post=n_post)
    return BstsResult(
        granularity=granularity,  # type: ignore[arg-type]
        n_pre=n_pre,
        n_post=n_post,
        observed_total=observed,
        relative_effect_pct=effect,
        rel_ci_low=low,
        rel_ci_high=high,
        p_value=p,
        converged=True,
    )


@pytest.mark.parametrize(
    ("result", "reason"),
    [
        (bsts(), None),
        (bsts(failed=True), "MLE did not converge"),
        (bsts(n_pre=300), "pre-period"),
        (bsts(n_post=27), "post window"),
        (bsts(n_post=28), None),  # exactly 28 days is enough
        (bsts(observed=0.0), "all-zero post"),
        (bsts(granularity="weekly", n_pre=60, n_post=4), None),  # 420 / 28 days
        (bsts(granularity="weekly", n_pre=51, n_post=4), "pre-period"),
        (bsts(granularity="weekly", n_pre=60, n_post=3), "post window"),
    ],
)
def test_insufficient_reason(result: BstsResult, reason: str | None) -> None:
    got = insufficient_reason(result)
    if reason is None:
        assert got is None
    else:
        assert got is not None
        assert reason in got


# ------------------------------------------------------------------ grid assembly


def its(level: float, low: float, high: float) -> ItsResult:
    return ItsResult(level_change_pct=level, level_ci_low=low, level_ci_high=high, converged=True)


def test_assemble_grid_builds_contract_effects() -> None:
    strong = [8.0] * 24  # placebo effects; |real| = 20 beats all -> placebo p = 1/25
    cells = {
        ("chicago", "robbery"): GridCell(
            bsts(20.0, 12.0, 28.0, p=0.001), THROUGH, strong, its(15.0, 5.0, 26.0)
        ),
        ("chicago", "burglary"): GridCell(
            bsts(-18.0, -25.0, -10.0, p=0.002), THROUGH, strong, its(1.0, -4.0, 6.0)
        ),
        ("denver", "robbery"): GridCell(bsts(1.5, -4.0, 7.0, p=0.6), THROUGH, strong),
        ("denver", "homicide"): GridCell(bsts(failed=True), THROUGH),
    }
    out = assemble_grid(cells)
    assert list(out) == list(cells)

    inc = out[("chicago", "robbery")]
    assert inc.verdict is Verdict.increase
    assert inc.placebo_p == pytest.approx(1 / 25, abs=1e-4)
    assert inc.methods_agree is True
    assert inc.its is not None
    assert inc.its.level_pct == 15.0

    dec = out[("chicago", "burglary")]
    assert dec.verdict is Verdict.decrease
    assert dec.methods_agree is False  # ITS includes 0 -> "Methods disagree"

    ndc = out[("denver", "robbery")]
    assert ndc.verdict is Verdict.no_detectable_change
    assert ndc.methods_agree is None
    assert ndc.its is None

    ins = out[("denver", "homicide")]
    assert ins.verdict is Verdict.insufficient_data
    assert (ins.effect_pct, ins.q_value, ins.placebo_p) == (None, None, None)

    # BH over the 3 usable cells only
    q = benjamini_hochberg([0.001, 0.002, 0.6])
    assert [inc.q_value, dec.q_value, ndc.q_value] == pytest.approx(q, abs=1e-4)
    for e in out.values():
        assert e.data_through == THROUGH
        Effect.model_validate(e.model_dump())  # round-trips through the contract


def test_grid_needs_placebos_to_be_significant() -> None:
    """Without placebos the placebo p is 1, so even a large effect is not a verdict."""
    out = assemble_grid({"a": GridCell(bsts(30.0, 20.0, 40.0, p=1e-6), THROUGH)})
    assert out["a"].verdict is Verdict.no_detectable_change
    assert out["a"].placebo_p == 1.0


def test_grid_placebo_effects_as_large_as_real_block_the_verdict() -> None:
    cell = GridCell(bsts(20.0, 12.0, 28.0, p=1e-4), THROUGH, [25.0, -22.0] + [1.0] * 22)
    out = assemble_grid({"a": cell})
    assert out["a"].placebo_p == pytest.approx(3 / 25, abs=1e-4)
    assert out["a"].verdict is Verdict.no_detectable_change


def test_grid_window_days_and_weekly_cells() -> None:
    cell = GridCell(bsts(granularity="weekly", n_pre=200, n_post=8), THROUGH)
    assert assemble_grid({"h": cell})["h"].window_days == 56
    short = GridCell(bsts(n_post=10), THROUGH)
    e = assemble_grid({"s": short}, VerdictConfig(min_post_days=28))["s"]
    assert e.verdict is Verdict.insufficient_data
    assert e.window_days == 10


def test_failed_its_is_dropped() -> None:
    cell = GridCell(bsts(), THROUGH, its=ItsResult(failed=True, reason="x"))
    e = assemble_grid({"a": cell})["a"]
    assert e.its is None
    assert e.methods_agree is None


# ------------------------------------------------------------------ pooled family


def pooled(effect: float, low: float, high: float, p: float) -> PooledEffect:
    return PooledEffect(effect, low, high, p, tau2=0.0, i2=0.0, k=10, cities=("a",))


def test_assemble_pooled_bh_over_national_family() -> None:
    placebos = [0.5, -0.4, 0.3] * 8
    cells = {
        "all_total": PooledCell(
            pooled(-1.2, -3.8, 1.5, 0.37), 84, THROUGH, placebos, pooled(-0.8, -3.0, 1.4, 0.4)
        ),
        "motor_vehicle_theft": PooledCell(
            pooled(-6.0, -9.0, -3.0, 0.0001), 84, THROUGH, placebos, pooled(-5.0, -8.0, -2.0, 0.01)
        ),
        "homicide": PooledCell(None, 84, THROUGH),
        "robbery": PooledCell(pooled(1.0, -2.0, 4.0, 0.5), 20, THROUGH, placebos),  # too short
    }
    out = assemble_pooled(cells)
    assert out["all_total"].verdict is Verdict.no_detectable_change
    assert out["all_total"].methods_agree is True
    assert out["motor_vehicle_theft"].verdict is Verdict.decrease
    assert out["motor_vehicle_theft"].methods_agree is True
    assert out["homicide"].verdict is Verdict.insufficient_data
    assert out["robbery"].verdict is Verdict.insufficient_data
    q = benjamini_hochberg([0.37, 0.0001])
    assert [out["all_total"].q_value, out["motor_vehicle_theft"].q_value] == pytest.approx(
        q, abs=1e-4
    )


# ------------------------------------------------------------------ properties

finite = st.floats(min_value=-90, max_value=300, allow_nan=False)
prob = st.floats(min_value=0, max_value=1, allow_nan=False)


@given(a=finite, b=finite, c=finite, q=prob, pp=prob)
def test_build_effect_always_valid(a: float, b: float, c: float, q: float, pp: float) -> None:
    """Any ordered interval becomes a contract-valid Effect (rounding never inverts it),
    and the verdict follows the rule on the published numbers."""
    lo, mid, hi = sorted((a, b, c))
    e = build_effect(mid, lo, hi, q_value=q, placebo_p=pp, window_days=28, data_through=THROUGH)
    assert e.ci_low is not None
    assert e.ci_high is not None
    assert e.q_value is not None
    assert e.placebo_p is not None
    assert e.ci_low <= e.effect_pct <= e.ci_high  # type: ignore[operator]
    assert e.verdict is decide_verdict(e.ci_low, e.ci_high, e.q_value, e.placebo_p)


def test_verdict_uses_rounded_q_and_placebo_p() -> None:
    """q = 0.049996 publishes as 0.05, so it must not count as significant."""
    e = build_effect(
        20.0, 10.0, 30.0, q_value=0.049996, placebo_p=0.01, window_days=28, data_through=THROUGH
    )
    assert e.q_value == 0.05
    assert e.verdict is Verdict.no_detectable_change
