"""Property tests: the Effect validator accepts exactly the PRD §5.6-consistent inputs."""

from datetime import date

from hypothesis import given
from hypothesis import strategies as st
from pydantic import ValidationError

from gta6fx_contracts import ALPHA, Effect, Verdict

pcts = st.floats(min_value=-100, max_value=100, allow_nan=False, allow_infinity=False)
probs = st.floats(min_value=0, max_value=1, allow_nan=False)
estimate_verdicts = st.sampled_from(
    [Verdict.increase, Verdict.decrease, Verdict.no_detectable_change]
)


def _expected_valid(verdict: Verdict, pct: float, lo: float, hi: float, p: float, q: float) -> bool:
    if not lo <= pct <= hi:
        return False
    significant = p < ALPHA and q < ALPHA
    if verdict is Verdict.increase:
        return lo > 0 and significant
    if verdict is Verdict.decrease:
        return hi < 0 and significant
    return True


@given(verdict=estimate_verdicts, a=pcts, b=pcts, c=pcts, p=probs, q=probs)
def test_effect_validator_matches_rule(
    verdict: Verdict, a: float, b: float, c: float, p: float, q: float
) -> None:
    kwargs = {
        "effect_pct": a,
        "ci_low": b,
        "ci_high": c,
        "verdict": verdict,
        "placebo_p": p,
        "q_value": q,
        "methods_agree": None,
        "window_days": 28,
        "data_through": date(2027, 1, 1),
    }
    expected = _expected_valid(verdict, a, b, c, p, q)
    try:
        Effect.model_validate(kwargs)
    except ValidationError:
        assert not expected
    else:
        assert expected


@given(
    verdict=estimate_verdicts,
    xs=st.lists(pcts, min_size=3, max_size=3),
    p=probs,
    q=probs,
)
def test_valid_effects_round_trip(verdict: Verdict, xs: list[float], p: float, q: float) -> None:
    lo, pct, hi = sorted(xs)
    kwargs = {
        "effect_pct": pct,
        "ci_low": lo,
        "ci_high": hi,
        "verdict": verdict,
        "placebo_p": p,
        "q_value": q,
        "methods_agree": True,
        "window_days": 28,
        "data_through": date(2027, 1, 1),
    }
    if not _expected_valid(verdict, pct, lo, hi, p, q):
        return
    e = Effect.model_validate(kwargs)
    assert Effect.model_validate_json(e.model_dump_json()) == e
