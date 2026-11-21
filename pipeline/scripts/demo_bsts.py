"""Fit Model A on one synthetic series and print the result (no notebook needed).

    uv run python pipeline/scripts/demo_bsts.py [--effect -0.10] [--seed 1] [--post-days 84]

The series is synthetic (pipeline/tests/synthetic/generators.py) with a known effect, so
you can compare the estimate with the truth. No network, no database.
"""

import argparse
import datetime as dt
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tests"))

from synthetic.generators import SyntheticSpec, generate_daily

from gta6fx.models.bsts import fit_bsts
from gta6fx.transform.calendar import make_features


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--effect", type=float, default=-0.10, help="injected relative effect")
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--post-days", type=int, default=84)
    args = ap.parse_args()

    spec = SyntheticSpec(start=dt.date(2021, 7, 1), effect=args.effect, post_days=args.post_days)
    y = generate_daily(spec, args.seed)
    t0 = time.perf_counter()
    r = fit_bsts(y, make_features(y.index), spec.launch)
    elapsed = time.perf_counter() - t0

    print(f"Synthetic daily series {spec.start} → {spec.end}, launch {spec.launch}")
    print(f"Injected effect: {100 * args.effect:+.1f}%   (fit took {elapsed:.2f}s)")
    if r.failed:
        print(f"Model failed: {r.reason}")
        return 1
    print(
        f"Estimated change: {r.relative_effect_pct:+.1f}%  "
        f"95% interval {r.rel_ci_low:+.1f}% to {r.rel_ci_high:+.1f}%  p = {r.p_value:.3f}"
    )
    print(
        f"Observed {r.observed_total:,.0f} vs counterfactual {r.cf_total:,.0f} "
        f"over {r.n_post} days (cumulative {r.cumulative_effect:+,.0f}, "
        f"interval {r.cum_ci_low:+,.0f} to {r.cum_ci_high:+,.0f})"
    )
    print("Variances:", ", ".join(f"{k} {v:.2e}" for k, v in r.params.items()))
    print("\nFirst post-launch days:")
    for p in [p for p in r.series if p.is_post][:5]:
        print(
            f"  {p.date}  observed {p.observed:5.0f}  counterfactual {p.cf_mean:6.1f} "
            f"[{p.cf_low:6.1f}, {p.cf_high:6.1f}]"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
