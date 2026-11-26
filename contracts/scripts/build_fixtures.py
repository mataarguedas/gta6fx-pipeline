"""Build the canonical contract fixtures in contracts/fixtures/.

All numbers are synthetic and chosen by hand to exercise every contract path
(each verdict, a methods-disagree city, a stale city, an insufficient-data city
and DiD). They are not results. The national headline is deliberately
"no detectable change", and decreases outnumber increases, so fixtures do not
suggest any direction.

Run:  uv run python contracts/scripts/build_fixtures.py
"""

import json
import math
import random
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from typing import Any

from pydantic import BaseModel, RootModel

from gta6fx_contracts import (
    AppStatus,
    City,
    CityOffense,
    DidResult,
    Effect,
    EventStudyPoint,
    ExposureState,
    FreshnessStatus,
    Game,
    Headline,
    ItsEffect,
    Manifest,
    OffenseEffect,
    OffenseGroup,
    PlaceboBin,
    PlaceboSummary,
    ResultsBundle,
    RtciBlock,
    SeriesFile,
    SeriesPoint,
    Source,
    SourceFreshness,
    Summary,
    SummarySource,
    Verdict,
)

OUT = Path(__file__).resolve().parents[1] / "fixtures"
SEED = 20261119

GTA6_LAUNCH = date(2026, 11, 19)
GTAV_LAUNCH = date(2013, 9, 17)
MIN_DAYS = 28

V = Verdict
O = OffenseGroup  # noqa: E741

STATES: list[tuple[str, str]] = [
    ("AL", "01"), ("AK", "02"), ("AZ", "04"), ("AR", "05"), ("CA", "06"), ("CO", "08"),
    ("CT", "09"), ("DE", "10"), ("DC", "11"), ("FL", "12"), ("GA", "13"), ("HI", "15"),
    ("ID", "16"), ("IL", "17"), ("IN", "18"), ("IA", "19"), ("KS", "20"), ("KY", "21"),
    ("LA", "22"), ("ME", "23"), ("MD", "24"), ("MA", "25"), ("MI", "26"), ("MN", "27"),
    ("MS", "28"), ("MO", "29"), ("MT", "30"), ("NE", "31"), ("NV", "32"), ("NH", "33"),
    ("NJ", "34"), ("NM", "35"), ("NY", "36"), ("NC", "37"), ("ND", "38"), ("OH", "39"),
    ("OK", "40"), ("OR", "41"), ("PA", "42"), ("RI", "44"), ("SC", "45"), ("SD", "46"),
    ("TN", "47"), ("TX", "48"), ("UT", "49"), ("VT", "50"), ("VA", "51"), ("WA", "53"),
    ("WV", "54"), ("WI", "55"), ("WY", "56"),
]  # fmt: skip
LOW_VOLUME_STATES = {"WY", "VT"}  # Trends returns no value -> null exposure, never 0

# slug, name, state, lat, lon, population
CITY_META: list[tuple[str, str, str, float, float, int]] = [
    ("new-york", "New York City", "NY", 40.7128, -74.006, 8258035),
    ("los-angeles", "Los Angeles", "CA", 34.0522, -118.2437, 3820914),
    ("chicago", "Chicago", "IL", 41.8781, -87.6298, 2664452),
    ("phoenix", "Phoenix", "AZ", 33.4484, -112.074, 1650070),
    ("philadelphia", "Philadelphia", "PA", 39.9526, -75.1652, 1550542),
    ("austin", "Austin", "TX", 30.2672, -97.7431, 979882),
    ("seattle", "Seattle", "WA", 47.6062, -122.3321, 755078),
    ("denver", "Denver", "CO", 39.7392, -104.9903, 716577),
    ("boston", "Boston", "MA", 42.3601, -71.0589, 653833),
    ("baltimore", "Baltimore", "MD", 39.2904, -76.6122, 565239),
]

SOURCES = [
    Source(
        name="City open-data portals",
        url="https://www.opendatanetwork.com/",
        attribution="Incident data from each city's open-data portal; see the About page.",
    ),
    Source(
        name="Real-Time Crime Index",
        url="https://realtimecrimeindex.com/",
        attribution="Real-Time Crime Index by AH Datalytics.",
    ),
    Source(
        name="FBI Crime Data Explorer",
        url="https://cde.ucr.cjis.gov/",
        attribution="FBI Uniform Crime Reporting Program.",
    ),
    Source(
        name="Google Trends",
        url="https://trends.google.com/",
        attribution="Search interest data from Google Trends.",
    ),
    Source(
        name="US Census Bureau Population Estimates",
        url="https://www.census.gov/programs-surveys/popest.html",
        attribution="US Census Bureau, Population Estimates Program.",
    ),
]


# --------------------------------------------------------------------------------------
# helpers
# --------------------------------------------------------------------------------------


def fmt_pct(x: float) -> str:
    sign = "+" if x > 0 else "\u2212" if x < 0 else ""  # true minus sign
    return f"{sign}{abs(x):.1f}%"


def fmt_date(d: date) -> str:
    return f"{d:%b} {d.day}, {d.year}"


VERDICT_TEXT = {
    V.increase: "an estimated increase",
    V.decrease: "an estimated decrease",
    V.no_detectable_change: "no detectable change",
}


def effect(
    pct: float | None,
    lo: float | None,
    hi: float | None,
    verdict: Verdict,
    *,
    p: float | None,
    q: float | None,
    agree: bool | None,
    window: int,
    through: date,
    its: tuple[float, float, float] | None = None,
) -> Effect:
    return Effect(
        effect_pct=pct,
        ci_low=lo,
        ci_high=hi,
        verdict=verdict,
        placebo_p=p,
        q_value=q,
        methods_agree=agree,
        window_days=window,
        data_through=through,
        its=ItsEffect(level_pct=its[0], ci_low=its[1], ci_high=its[2]) if its else None,
    )


def insufficient(window: int, through: date) -> Effect:
    return effect(
        None,
        None,
        None,
        V.insufficient_data,
        p=None,
        q=None,
        agree=None,
        window=window,
        through=through,
    )


def template_summary(subject: str, e: Effect) -> Summary:
    if e.verdict is V.insufficient_data or e.effect_pct is None:
        text = (
            f"There is not enough complete data for {subject} to produce an estimate yet. "
            f"Data through {fmt_date(e.data_through)}."
        )
    else:
        assert e.ci_low is not None
        assert e.ci_high is not None
        text = (
            f"Reported crime {subject} changed by an estimated {fmt_pct(e.effect_pct)} "
            f"compared with the modeled counterfactual (95% interval {fmt_pct(e.ci_low)} to "
            f"{fmt_pct(e.ci_high)}): {VERDICT_TEXT[e.verdict]}. "
            f"Data through {fmt_date(e.data_through)}."
        )
    return Summary(text=text, source=SummarySource.template)


def exposure(rng: random.Random, *, with_post: bool, scale: float = 1.0) -> list[ExposureState]:
    raw: dict[str, tuple[int | None, int | None]] = {}
    for st, _ in STATES:
        if st in LOW_VOLUME_STATES:
            raw[st] = (None, None)
            continue
        drawn = min(100, round(rng.uniform(38, 100) * scale))
        raw[st] = (drawn, max(0, min(100, round(drawn * rng.uniform(0.65, 0.95)))))
    posts = [p for p, _ in raw.values() if p is not None]
    mean = sum(posts) / len(posts)
    sd = math.sqrt(sum((p - mean) ** 2 for p in posts) / (len(posts) - 1))
    out = []
    for st, fips in STATES:
        post, pre = raw[st]
        z = round((post - mean) / sd, 2) if (post is not None and with_post) else None
        out.append(
            ExposureState(
                state=st,
                fips=fips,
                interest_post=post if with_post else None,
                interest_pre=pre,
                z=z,
            )
        )
    return out


def write(path: Path, model: BaseModel | RootModel[Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    data = model.model_dump(mode="json")
    if isinstance(data, list):  # series: one point per line keeps diffs readable
        body = "[\n" + ",\n".join("  " + json.dumps(p, ensure_ascii=False) for p in data) + "\n]\n"
    else:
        body = json.dumps(data, indent=2, ensure_ascii=False) + "\n"
    path.write_text(body, encoding="utf-8")
    print(f"wrote {path.relative_to(OUT.parent.parent)}")


# --------------------------------------------------------------------------------------
# GTA 6: estimating
# --------------------------------------------------------------------------------------

EST_RUN = datetime(2027, 1, 20, 9, 0, tzinfo=UTC)
EST_THROUGH = date(2027, 1, 13)  # 7-day lag buffer before the run date
EST_DAYS = (EST_THROUGH - GTA6_LAUNCH).days + 1  # 56 complete post-launch days
STALE_THROUGH = date(2026, 12, 20)

# slug -> (overall effect, offenses)
Spec = tuple[Effect, list[CityOffense]]


def _ndc(pct: float, half: float, p: float, q: float, through: date, window: int) -> Effect:
    return effect(
        pct,
        round(pct - half, 1),
        round(pct + half, 1),
        V.no_detectable_change,
        p=p,
        q=q,
        agree=True,
        window=window,
        through=through,
    )


def gta6_city_specs() -> dict[str, Spec]:
    t, w = EST_THROUGH, EST_DAYS
    st_w = (STALE_THROUGH - GTA6_LAUNCH).days + 1

    def offs(*items: tuple[OffenseGroup, Effect]) -> list[CityOffense]:
        return [CityOffense(offense=o, effect=e) for o, e in items]

    return {
        "new-york": (
            # Model A says no change, Model B a small decrease: methods disagree.
            effect(1.9, -0.6, 4.5, V.no_detectable_change, p=0.18, q=0.44, agree=False,
                   window=w, through=t, its=(-1.4, -2.7, -0.1)),
            offs(
                (O.violent_total, _ndc(1.2, 4.1, 0.49, 0.72, t, w)),
                (O.property_total, _ndc(2.3, 3.0, 0.21, 0.47, t, w)),
                (O.homicide, _ndc(-4.0, 24.5, 0.77, 0.86, t, w)),
            ),
        ),
        "los-angeles": (
            effect(-6.3, -9.8, -2.7, V.decrease, p=0.02, q=0.03, agree=True,
                   window=w, through=t, its=(-5.1, -8.6, -1.5)),
            offs(
                (O.violent_total, _ndc(-2.0, 5.6, 0.51, 0.72, t, w)),
                (O.property_total, effect(-7.9, -11.6, -4.1, V.decrease, p=0.01, q=0.02,
                                          agree=True, window=w, through=t)),
                (O.motor_vehicle_theft, effect(-9.4, -14.8, -3.6, V.decrease, p=0.02,
                                               q=0.04, agree=True, window=w, through=t)),
            ),
        ),
        "chicago": (
            effect(-0.8, -4.1, 2.6, V.no_detectable_change, p=0.52, q=0.71, agree=True,
                   window=w, through=t, its=(-0.5, -3.9, 3.0)),
            offs(
                (O.violent_total, _ndc(-1.5, 5.0, 0.58, 0.74, t, w)),
                (O.property_total, _ndc(-0.4, 3.6, 0.83, 0.88, t, w)),
                (O.robbery, _ndc(-3.2, 8.1, 0.44, 0.68, t, w)),
            ),
        ),
        "phoenix": (
            effect(0.6, -3.5, 4.9, V.no_detectable_change, p=0.69, q=0.82, agree=True,
                   window=w, through=t, its=(0.9, -3.0, 5.0)),
            offs(
                (O.violent_total, _ndc(0.2, 6.3, 0.94, 0.95, t, w)),
                (O.property_total, _ndc(0.8, 4.4, 0.72, 0.84, t, w)),
            ),
        ),
        "philadelphia": (
            # Stale: freshness > 14 days at run time; shown greyed out, excluded from pooling.
            effect(-0.4, -4.7, 4.1, V.no_detectable_change, p=0.83, q=0.88, agree=True,
                   window=st_w, through=STALE_THROUGH, its=(-0.2, -4.4, 4.2)),
            offs(
                (O.violent_total, _ndc(-0.9, 6.8, 0.81, 0.88, STALE_THROUGH, st_w)),
                (O.property_total, _ndc(-0.1, 5.0, 0.97, 0.97, STALE_THROUGH, st_w)),
            ),
        ),
        "austin": (
            effect(5.4, 2.1, 8.8, V.increase, p=0.03, q=0.04, agree=True,
                   window=w, through=t, its=(4.6, 1.2, 8.1)),
            offs(
                (O.violent_total, _ndc(2.1, 5.6, 0.47, 0.71, t, w)),
                (O.property_total, effect(6.8, 2.9, 10.9, V.increase, p=0.02, q=0.03,
                                          agree=True, window=w, through=t)),
            ),
        ),
        "seattle": (
            effect(-2.2, -6.9, 2.8, V.no_detectable_change, p=0.38, q=0.61, agree=True,
                   window=w, through=t, its=(-1.8, -6.0, 2.6)),
            offs(
                (O.violent_total, _ndc(-1.0, 7.4, 0.79, 0.87, t, w)),
                (O.property_total, _ndc(-2.6, 5.1, 0.33, 0.58, t, w)),
                (O.burglary, _ndc(-4.4, 9.3, 0.36, 0.60, t, w)),
            ),
        ),
        "denver": (
            # Offense mapping changed mid-window: fails minimum-data checks.
            insufficient(w, t),
            [],
        ),
        "boston": (
            effect(-1.6, -6.4, 3.4, V.no_detectable_change, p=0.55, q=0.73, agree=True,
                   window=w, through=t, its=(-1.1, -5.8, 3.8)),
            offs(
                (O.violent_total, _ndc(-2.4, 7.9, 0.57, 0.74, t, w)),
                (O.property_total, _ndc(-1.3, 5.2, 0.62, 0.78, t, w)),
            ),
        ),
        "baltimore": (
            effect(-3.1, -8.0, 2.1, V.no_detectable_change, p=0.27, q=0.58, agree=True,
                   window=w, through=t, its=(-2.5, -7.6, 2.9)),
            offs(
                (O.violent_total, _ndc(-3.8, 8.6, 0.39, 0.62, t, w)),
                (O.property_total, _ndc(-2.7, 6.0, 0.41, 0.66, t, w)),
                (O.aggravated_assault, insufficient(w, t)),
            ),
        ),
    }  # fmt: skip


def national_offenses(through: date, window: int) -> list[OffenseEffect]:
    t, w = through, window
    items: list[tuple[OffenseGroup, Effect]] = [
        (O.homicide, _ndc(3.5, 17.0, 0.64, 0.81, t, w)),
        (O.aggravated_assault, _ndc(-0.9, 3.8, 0.62, 0.78, t, w)),
        (O.robbery, _ndc(-2.4, 4.8, 0.33, 0.61, t, w)),
        (O.burglary, _ndc(-1.7, 4.3, 0.45, 0.70, t, w)),
        (O.larceny_theft, _ndc(-0.6, 2.8, 0.71, 0.83, t, w)),
        # Interval excludes 0 but the BH q-value does not pass: the conservative
        # verdict rule still reports no detectable change (PRD §5.6).
        (
            O.motor_vehicle_theft,
            effect(-4.8, -8.9, -0.5, V.no_detectable_change, p=0.04, q=0.09, agree=True,
                   window=w, through=t),
        ),
        (O.violent_total, _ndc(-1.1, 3.4, 0.54, 0.73, t, w)),
        (O.property_total, _ndc(-1.3, 2.8, 0.40, 0.65, t, w)),
    ]  # fmt: skip
    return [OffenseEffect(offense=o, effect=e) for o, e in items]


def placebo_summary() -> PlaceboSummary:
    counts = [0, 1, 1, 2, 3, 5, 4, 3, 2, 1, 1, 1]
    bins = [PlaceboBin(bin_low=-6 + i, bin_high=-5 + i, n=n) for i, n in enumerate(counts)]
    return PlaceboSummary(fpr_model_a=0.06, n_placebos=sum(counts), histogram=bins)


def event_study(rng: random.Random, n_lags: int) -> list[EventStudyPoint]:
    weeks = [w for w in range(-8, n_lags) if w != -1]  # week -1 is the omitted reference
    pts = []
    for wk in weeks:
        coef = round(rng.gauss(0.0, 0.35), 2)
        half = round(1.1 + 0.04 * abs(wk), 2)
        pts.append(EventStudyPoint(week=wk, coef=coef, low=round(coef - half, 2),
                                   high=round(coef + half, 2)))  # fmt: skip
    return pts


def build_cities(
    specs: dict[str, Spec] | None, *, through: date, stale: set[str], with_summary: bool
) -> list[City]:
    out = []
    for slug, name, st, lat, lon, pop in CITY_META:
        if specs is not None and slug not in specs:
            continue
        overall, offenses = specs[slug] if specs else (None, [])
        city_through = overall.data_through if overall else through
        out.append(
            City(
                slug=slug,
                name=name,
                state=st,
                lat=lat,
                lon=lon,
                population=pop,
                data_through=city_through,
                stale=slug in stale,
                overall=overall,
                offenses=offenses,
                summary=(
                    template_summary(f"in {name}", overall) if overall and with_summary else None
                ),
            )
        )
    return out


def gta6_estimating(rng: random.Random) -> ResultsBundle:
    specs = gta6_city_specs()
    pooled = sum(
        1
        for slug, (e, _) in specs.items()
        if slug != "philadelphia" and e.verdict is not V.insufficient_data
    )
    head = effect(-1.2, -3.8, 1.5, V.no_detectable_change, p=0.41, q=0.62, agree=True,
                  window=EST_DAYS, through=EST_THROUGH, its=(-1.0, -3.5, 1.6))  # fmt: skip
    headline = Headline(
        **head.model_dump(),
        scope="national_pooled",
        offense=O.all_total,
        summary=template_summary(f"across {pooled} US cities", head),
    )
    rtci_through = date(2026, 12, 31)
    return ResultsBundle(
        schema_version="1.0.0",
        run_id="2027-01-20T09:00:00Z-f1x7e5",
        generated_at=EST_RUN,
        game=Game.GTA6,
        launch_date=GTA6_LAUNCH,
        status=AppStatus.estimating,
        days_post_launch=EST_DAYS,
        min_days_required=MIN_DAYS,
        data_through=EST_THROUGH,
        headline=headline,
        status_summary=None,
        exposure=exposure(rng, with_post=True),
        cities=build_cities(specs, through=EST_THROUGH, stale={"philadelphia"}, with_summary=True),
        offenses=national_offenses(EST_THROUGH, EST_DAYS),
        did=DidResult(
            beta_pct_per_sd=0.3,
            ci_low=-0.9,
            ci_high=1.4,
            pretrend_p=0.55,
            verdict=V.no_detectable_change,
            data_through=EST_THROUGH,
            n_cities=9,
            n_states=9,
            event_study=event_study(rng, n_lags=EST_DAYS // 7),
        ),
        placebo=placebo_summary(),
        rtci=RtciBlock(
            available=True,
            effect=effect(
                -0.9,
                -4.2,
                2.5,
                V.no_detectable_change,
                p=0.58,
                q=0.58,
                agree=None,
                window=31,
                through=rtci_through,
            ),
        ),
        sources=SOURCES,
    )


# --------------------------------------------------------------------------------------
# GTA 6: collecting and pre_launch
# --------------------------------------------------------------------------------------


def gta6_collecting(rng: random.Random) -> ResultsBundle:
    through = date(2026, 11, 29)
    days = (through - GTA6_LAUNCH).days + 1  # 11
    text = (
        f"Collecting post-launch data: {days} of {MIN_DAYS} complete days so far. Estimates "
        f"appear after {MIN_DAYS} complete days. Data through {fmt_date(through)}."
    )
    return ResultsBundle(
        schema_version="1.0.0",
        run_id="2026-12-06T09:00:00Z-c0113c",
        generated_at=datetime(2026, 12, 6, 9, 0, tzinfo=UTC),
        game=Game.GTA6,
        launch_date=GTA6_LAUNCH,
        status=AppStatus.collecting,
        days_post_launch=days,
        min_days_required=MIN_DAYS,
        data_through=through,
        headline=None,
        status_summary=Summary(text=text, source=SummarySource.template),
        exposure=exposure(rng, with_post=True),
        cities=build_cities(None, through=through, stale=set(), with_summary=False),
        offenses=[],
        did=None,
        placebo=None,
        rtci=RtciBlock(available=False, effect=None),
        sources=SOURCES,
    )


def gta6_pre_launch(rng: random.Random) -> ResultsBundle:
    through = date(2026, 11, 7)
    text = (
        f"GTA 6 launches on {fmt_date(GTA6_LAUNCH)}. Estimates appear after {MIN_DAYS} "
        f"complete days of post-launch data. Data through {fmt_date(through)}."
    )
    return ResultsBundle(
        schema_version="1.0.0",
        run_id="2026-11-15T09:00:00Z-9e1a0b",
        generated_at=datetime(2026, 11, 15, 9, 0, tzinfo=UTC),
        game=Game.GTA6,
        launch_date=GTA6_LAUNCH,
        status=AppStatus.pre_launch,
        days_post_launch=0,
        min_days_required=MIN_DAYS,
        data_through=through,
        headline=None,
        status_summary=Summary(text=text, source=SummarySource.template),
        exposure=exposure(rng, with_post=False),
        cities=build_cities(None, through=through, stale=set(), with_summary=False),
        offenses=[],
        did=None,
        placebo=None,
        rtci=RtciBlock(available=False, effect=None),
        sources=SOURCES,
    )


# --------------------------------------------------------------------------------------
# GTA V (2013)
# --------------------------------------------------------------------------------------


def gtav_bundle(rng: random.Random) -> ResultsBundle:
    t = date(2013, 12, 9)
    w = (t - GTAV_LAUNCH).days + 1  # 84
    specs: dict[str, Spec] = {
        "new-york": (_ndc(-0.7, 3.1, 0.68, 0.81, t, w), []),
        "los-angeles": (_ndc(1.4, 4.0, 0.49, 0.74, t, w), []),
        "chicago": (
            effect(-4.6, -7.9, -1.2, V.decrease, p=0.03, q=0.04, agree=True, window=w,
                   through=t, its=(-3.9, -7.2, -0.5)),
            [CityOffense(offense=O.property_total, effect=_ndc(-3.1, 4.2, 0.18, 0.39, t, w))],
        ),
        "philadelphia": (_ndc(0.9, 4.6, 0.71, 0.81, t, w), []),
        "seattle": (_ndc(-1.8, 5.5, 0.52, 0.74, t, w), []),
    }  # fmt: skip
    head = effect(0.4, -2.9, 3.8, V.no_detectable_change, p=0.77, q=0.81, agree=True,
                  window=w, through=t, its=(0.2, -3.1, 3.6))  # fmt: skip
    return ResultsBundle(
        schema_version="1.0.0",
        run_id="2027-01-20T09:00:00Z-f1x7e5",
        generated_at=EST_RUN,
        game=Game.GTAV,
        launch_date=GTAV_LAUNCH,
        status=AppStatus.estimating,
        days_post_launch=w,
        min_days_required=MIN_DAYS,
        data_through=t,
        headline=Headline(
            **head.model_dump(),
            scope="national_pooled",
            offense=O.all_total,
            summary=template_summary(f"across {len(specs)} US cities after GTA V", head),
        ),
        status_summary=None,
        exposure=exposure(rng, with_post=True, scale=0.9),
        cities=build_cities(specs, through=t, stale=set(), with_summary=True),
        offenses=[
            OffenseEffect(offense=O.violent_total, effect=_ndc(-0.8, 4.4, 0.70, 0.81, t, w)),
            OffenseEffect(offense=O.property_total, effect=_ndc(0.7, 3.5, 0.66, 0.81, t, w)),
        ],
        # Only 5 states have both exposure and eligible cities (< 8): Model C abstains.
        did=DidResult(
            beta_pct_per_sd=None,
            ci_low=None,
            ci_high=None,
            pretrend_p=None,
            verdict=V.insufficient_data,
            data_through=t,
            n_cities=5,
            n_states=5,
            event_study=[],
        ),
        placebo=placebo_summary(),
        rtci=RtciBlock(available=False, effect=None),
        sources=[s for s in SOURCES if s.name != "Real-Time Crime Index"],
    )


# --------------------------------------------------------------------------------------
# Series and manifest
# --------------------------------------------------------------------------------------

SERIES_START = date(2026, 9, 1)
SERIES_END = date(2027, 1, 20)  # run date; the last 7 days are the lag buffer
WEEKLY = [1.00, 0.97, 0.98, 1.00, 1.06, 1.10, 1.02]  # Mon..Sun
HOLIDAYS = {date(2026, 11, 26): 0.85, date(2026, 12, 25): 0.82, date(2027, 1, 1): 1.10}


def series(
    rng: random.Random,
    base: float,
    effect_pct: float,
    noise_sd: float,
    *,
    start: date = SERIES_START,
    end: date = SERIES_END,
    launch: date = GTA6_LAUNCH,
    through: date | None = None,
    holidays: dict[date, float] | None = None,
) -> SeriesFile:
    """Synthetic daily series. Days after `through` (default: the estimating data-through
    date) are the reporting-lag buffer; `through=end` publishes no buffer (historical)."""
    through = EST_THROUGH if through is None else through
    holidays = HOLIDAYS if holidays is None else holidays
    pts = []
    total = (SERIES_END - SERIES_START).days  # trend slope stays the same for every run date
    d = start
    while d <= end:
        t = (d - start).days
        expected = base * (1 - 0.08 * t / total) * WEEKLY[d.weekday()] * holidays.get(d, 1.0)
        is_post = d >= launch
        lag = d > through
        mult = 1 + effect_pct / 100 if is_post else 1.0
        obs = expected * mult * rng.gauss(1.0, noise_sd)
        if lag:  # late-filed reports not yet in: most recent days least complete
            obs *= 0.55 + 0.06 * (end - d).days
        days_out = (d - launch).days + 1 if is_post else 0
        half = 1.96 * noise_sd * expected * (1 + 0.02 * days_out)
        pts.append(
            SeriesPoint(
                date=d,
                observed=float(max(0, round(obs))),
                cf_mean=round(expected, 1),
                cf_low=round(max(0.0, expected - half), 1),
                cf_high=round(expected + half, 1),
                is_post=is_post,
                is_lag_buffer=lag,
            )
        )
        d += timedelta(days=1)
    return SeriesFile(pts)


def manifest(bundle: ResultsBundle, files: list[str]) -> Manifest:
    rows = [
        SourceFreshness(
            source="city_portal",
            city_slug=c.slug,
            last_occurrence_date=c.data_through,
            rows=c.population // 40,
            status=FreshnessStatus.stale if c.stale else FreshnessStatus.ok,
            error=None,
            checked_at=bundle.generated_at,
        )
        for c in bundle.cities
    ]
    rows.append(
        SourceFreshness(
            source="rtci",
            city_slug=None,
            last_occurrence_date=date(2026, 12, 31),
            rows=12,
            status=FreshnessStatus.ok,
            error=None,
            checked_at=bundle.generated_at,
        )
    )
    rows.append(
        SourceFreshness(
            source="google_trends",
            city_slug=None,
            last_occurrence_date=None,
            rows=0,
            status=FreshnessStatus.error,
            error="HTTP 429 rate limited; using cached values from the previous week",
            checked_at=bundle.generated_at,
        )
    )
    return Manifest(
        schema_version="1.0.0",
        run_id=bundle.run_id,
        generated_at=bundle.generated_at,
        git_sha="0000000000000000000000000000000000000000",
        config_hash="sha256:fixture",
        status=bundle.status,
        data_through=bundle.data_through,
        files=files,
        freshness=rows,
    )


def main() -> None:
    rng = random.Random(SEED)
    est = gta6_estimating(rng)
    write(OUT / "bundle.pre_launch.json", gta6_pre_launch(rng))
    write(OUT / "bundle.collecting.json", gta6_collecting(rng))
    write(OUT / "bundle.estimating.json", est)
    write(OUT / "gtav.bundle.json", gtav_bundle(rng))

    # scope -> (base daily count, effect % injected into the synthetic series, noise)
    scopes = {
        "national": (3600.0, -1.2, 0.02),
        "chicago": (650.0, -0.8, 0.045),
        "los-angeles": (520.0, -6.3, 0.05),
        "austin": (230.0, 5.4, 0.07),
    }
    files = ["bundle.json", "gtav/bundle.json", "manifest.json"]
    for scope, (base, eff, sd) in scopes.items():
        rel = f"series/{scope}/all_total.json"
        write(OUT / rel, series(rng, base, eff, sd))
        files.append(rel)
    write(OUT / "manifest.estimating.json", manifest(est, files))

    # Appended after every earlier draw so the fixtures above stay byte-identical.
    # National series for the other two GTA 6 states (served by the web app's fixture mode
    # from {state}/series/...): each ends on that bundle's run date, with its own lag buffer.
    write(
        OUT / "collecting/series/national/all_total.json",
        series(rng, 3600.0, 0.0, 0.02, end=date(2026, 12, 6), through=date(2026, 11, 29)),
    )
    write(
        OUT / "pre_launch/series/national/all_total.json",
        series(rng, 3600.0, 0.0, 0.02, end=date(2026, 11, 15), through=date(2026, 11, 7)),
    )
    # GTA V: historical, 12 weeks post-launch, no lag buffer (published as gtav/series/...).
    write(
        OUT / "gtav/series/national/all_total.json",
        series(
            rng,
            1900.0,
            0.4,
            0.025,
            start=date(2013, 6, 1),
            end=date(2013, 12, 9),
            launch=GTAV_LAUNCH,
            through=date(2013, 12, 9),
            holidays={date(2013, 11, 28): 0.85, date(2013, 10, 31): 1.08},
        ),
    )


if __name__ == "__main__":
    main()
