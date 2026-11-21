"""Synthetic city x week panels with a known dose-response effect (Model C tests).

20 cities in 12 states by default; each state gets a random exposure, z-scored across
states (as ``ingest.trends.exposure_z`` does). Weekly (Monday) log means:

    log mu_ct = log(base_c) + national_t + state_noise_st
              + beta * Post_t * z_s                       (dose-response effect)
              + gamma * z_s * (k_t + 1) for k_t >= -ramp_weeks         (differential trend)

The differential trend starts ``ramp_weeks`` before launch and continues afterwards (a
divergence already under way, which the event-study leads should reveal); earlier
weeks sit flat at its starting value.

``national_t`` holds a secular decline, annual seasonality, week-to-week national noise,
and an optional shock in the Thanksgiving week (all cities alike). Counts are NB2.
Seeded; the week containing the launch is generated but the model drops it.
"""

import datetime as dt
from dataclasses import dataclass, replace

import numpy as np
import pandas as pd

from gta6fx.models.did import Panel, event_weeks

GTA6_LAUNCH = dt.date(2026, 11, 19)
STATES = ("CA", "TX", "NY", "IL", "PA", "WA", "CO", "MA", "GA", "TN", "AZ", "MN")


@dataclass(frozen=True)
class PanelSpec:
    start: dt.date = dt.date(2021, 7, 5)  # a Monday
    launch: dt.date = GTA6_LAUNCH
    post_weeks: int = 13
    n_cities: int = 20
    n_states: int = 12
    beta: float = 0.0  # log effect per SD of exposure
    gamma: float = 0.0  # differential pre-trend per week per SD
    ramp_weeks: int = 26
    national_shock: float = 0.0  # log shock in the Thanksgiving week, every city
    shock_week: dt.date = dt.date(2026, 11, 23)  # Thanksgiving 2026 week = event week 0
    base_low: float = 20.0
    base_high: float = 120.0  # daily means; weekly counts are ~7x
    alpha: float = 0.005  # NB2 overdispersion of weekly counts
    national_sd: float = 0.03
    state_sd: float = 0.01

    def with_(self, **kw: object) -> "PanelSpec":
        return replace(self, **kw)  # type: ignore[arg-type]


def state_exposure(spec: PanelSpec, rng: np.random.Generator) -> dict[str, float]:
    raw = rng.normal(size=spec.n_states)
    z = (raw - raw.mean()) / raw.std()
    return dict(zip(STATES[: spec.n_states], z.tolist(), strict=True))


def generate_panel(spec: PanelSpec, seed: int) -> Panel:
    rng = np.random.default_rng(seed)
    exposure = state_exposure(spec, rng)
    end = pd.Timestamp(spec.launch) + pd.Timedelta(weeks=spec.post_weeks)
    weeks = pd.date_range(spec.start, end, freq="W-MON")
    n_t = len(weeks)
    k = event_weeks(weeks, spec.launch, "weekly")
    post = (k.fillna(-1) >= 0).to_numpy()
    kk = k.to_numpy(dtype=float, na_value=np.nan)
    kk = np.where(np.isnan(kk), 0.0, kk)  # the straddling week (dropped by the model)
    ramp = np.maximum(kk, -spec.ramp_weeks) + 1  # 0 at week -1, flat before the ramp

    years = (weeks - weeks[0]).days.to_numpy() / 365.25
    national = (
        -0.03 * years
        + 0.12 * np.sin(2 * np.pi * (weeks.day_of_year.to_numpy() - 105) / 365.25)
        + rng.normal(0, spec.national_sd, n_t)
    )
    national[weeks == pd.Timestamp(spec.shock_week)] += spec.national_shock

    states = STATES[: spec.n_states]
    state_noise = {s: rng.normal(0, spec.state_sd, n_t) for s in states}
    frames = []
    for c in range(spec.n_cities):
        state = states[c % spec.n_states]
        z = exposure[state]
        base = np.log(7 * rng.uniform(spec.base_low, spec.base_high))
        log_mu = base + national + state_noise[state] + spec.beta * post * z
        log_mu = log_mu + spec.gamma * z * ramp
        mu = np.exp(log_mu)
        lam = mu * rng.gamma(1 / spec.alpha, spec.alpha, n_t) if spec.alpha > 0 else mu
        frames.append(
            pd.DataFrame(
                {
                    "city": f"city-{c:02d}",
                    "state": state,
                    "period": weeks,
                    "count": rng.poisson(lam).astype(float),
                    "exposure": z,
                }
            )
        )
    return Panel(pd.concat(frames, ignore_index=True), "weekly")


def true_pct(beta: float) -> float:
    return 100.0 * float(np.expm1(beta))
