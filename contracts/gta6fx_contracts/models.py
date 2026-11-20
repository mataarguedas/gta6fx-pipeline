"""Pydantic v2 models for the published data contract (PRD §8.2).

These models are the single source of truth for everything under
``https://data.<domain>/v1/``. JSON Schema, TypeScript types, and Zod schemas
are generated from them (``gta6fx contracts export``); never edit those by hand.

Cross-field rules that JSON Schema cannot express (interval ordering, verdict
consistency, app-state gating) live in model validators here. The web app's
Zod schemas check shape only; the pipeline validates semantics before publish.
"""

from datetime import date, datetime
from enum import StrEnum
from itertools import pairwise
from typing import Annotated, Literal, Self

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    RootModel,
    StringConstraints,
    model_validator,
)

SCHEMA_VERSION: Literal["1.0.0"] = "1.0.0"

#: Significance threshold shared by the BH q-value and placebo p-value rules (PRD §5.6).
ALPHA = 0.05

# --------------------------------------------------------------------------------------
# Enums
# --------------------------------------------------------------------------------------


class Game(StrEnum):
    GTA6 = "GTA6"
    GTAV = "GTAV"


class AppStatus(StrEnum):
    pre_launch = "pre_launch"
    collecting = "collecting"
    estimating = "estimating"


class Verdict(StrEnum):
    increase = "increase"
    decrease = "decrease"
    no_detectable_change = "no_detectable_change"
    insufficient_data = "insufficient_data"


class OffenseGroup(StrEnum):
    homicide = "homicide"
    aggravated_assault = "aggravated_assault"
    robbery = "robbery"
    burglary = "burglary"
    larceny_theft = "larceny_theft"
    motor_vehicle_theft = "motor_vehicle_theft"
    violent_total = "violent_total"
    property_total = "property_total"
    all_total = "all_total"


class SummarySource(StrEnum):
    ai = "ai"
    template = "template"


class FreshnessStatus(StrEnum):
    ok = "ok"
    stale = "stale"
    error = "error"


# --------------------------------------------------------------------------------------
# Shared building blocks
# --------------------------------------------------------------------------------------

Probability = Annotated[float, Field(ge=0.0, le=1.0)]
NonNegInt = Annotated[int, Field(ge=0)]
NonNegFloat = Annotated[float, Field(ge=0.0)]
Slug = Annotated[str, StringConstraints(pattern=r"^[a-z0-9]+(?:-[a-z0-9]+)*$", max_length=64)]
StateCode = Annotated[str, StringConstraints(pattern=r"^[A-Z]{2}$")]
Fips = Annotated[str, StringConstraints(pattern=r"^[0-9]{2}$")]
HttpUrlStr = Annotated[str, StringConstraints(pattern=r"^https?://\S+$", max_length=2048)]
NonEmptyStr = Annotated[str, StringConstraints(min_length=1)]


class ContractModel(BaseModel):
    """Base config: strict shape, immutable, JSON-safe floats."""

    model_config = ConfigDict(
        extra="forbid",
        frozen=True,
        allow_inf_nan=False,
        json_schema_serialization_defaults_required=True,
    )


def _check_interval(low: float, point: float, high: float, what: str) -> None:
    if not low <= point <= high:
        raise ValueError(f"{what}: interval must satisfy ci_low <= estimate <= ci_high")


class Summary(ContractModel):
    """Plain-English summary text (AI-generated in the batch, or deterministic template)."""

    text: NonEmptyStr
    source: SummarySource


class ItsEffect(ContractModel):
    """Model B (interrupted time series) level change, shown as a cross-check."""

    level_pct: float
    ci_low: float
    ci_high: float

    @model_validator(mode="after")
    def _ordered(self) -> Self:
        _check_interval(self.ci_low, self.level_pct, self.ci_high, "its")
        return self


class Effect(ContractModel):
    """One estimate: point, 95% interval, verdict, and data freshness.

    Numeric fields are null only when ``verdict`` is ``insufficient_data``.
    """

    effect_pct: float | None
    ci_low: float | None
    ci_high: float | None
    verdict: Verdict
    placebo_p: Probability | None
    q_value: Probability | None
    methods_agree: bool | None
    window_days: NonNegInt
    data_through: date
    its: ItsEffect | None = None

    @model_validator(mode="after")
    def _consistent(self) -> Self:
        nums = (self.effect_pct, self.ci_low, self.ci_high)
        if self.verdict is Verdict.insufficient_data:
            if any(v is not None for v in nums) and any(v is None for v in nums):
                raise ValueError("effect_pct, ci_low, ci_high must be all set or all null")
            if self.effect_pct is not None:
                assert self.ci_low is not None
                assert self.ci_high is not None
                _check_interval(self.ci_low, self.effect_pct, self.ci_high, "effect")
            return self

        if self.effect_pct is None or self.ci_low is None or self.ci_high is None:
            raise ValueError(f"verdict {self.verdict.value} requires effect_pct, ci_low, ci_high")
        if self.placebo_p is None or self.q_value is None:
            raise ValueError(f"verdict {self.verdict.value} requires placebo_p and q_value")
        _check_interval(self.ci_low, self.effect_pct, self.ci_high, "effect")

        significant = self.q_value < ALPHA and self.placebo_p < ALPHA
        if self.verdict is Verdict.increase and not (self.ci_low > 0 and significant):
            raise ValueError(
                "verdict increase requires ci_low > 0, q_value < 0.05, placebo_p < 0.05"
            )
        if self.verdict is Verdict.decrease and not (self.ci_high < 0 and significant):
            raise ValueError(
                "verdict decrease requires ci_high < 0, q_value < 0.05, placebo_p < 0.05"
            )
        return self


class Headline(Effect):
    """National headline estimate (PRD §7.2 item 4)."""

    scope: Literal["national_pooled"]
    offense: OffenseGroup
    summary: Summary


class ExposureState(ContractModel):
    """Google Trends interest for one state (0-100) and its z-score (PRD §4.5)."""

    state: StateCode
    fips: Fips
    interest_post: Annotated[int, Field(ge=0, le=100)] | None
    interest_pre: Annotated[int, Field(ge=0, le=100)] | None
    z: float | None


class CityOffense(ContractModel):
    offense: OffenseGroup
    effect: Effect


class City(ContractModel):
    slug: Slug
    name: NonEmptyStr
    state: StateCode
    lat: Annotated[float, Field(ge=-90, le=90)]
    lon: Annotated[float, Field(ge=-180, le=180)]
    population: Annotated[int, Field(gt=0)]
    data_through: date
    stale: bool
    overall: Effect | None
    offenses: list[CityOffense]
    summary: Summary | None = None

    @model_validator(mode="after")
    def _unique_offenses(self) -> Self:
        seen = [o.offense for o in self.offenses]
        if len(seen) != len(set(seen)):
            raise ValueError(f"city {self.slug}: duplicate offense entries")
        return self


class OffenseEffect(ContractModel):
    """National pooled effect for one offense group."""

    offense: OffenseGroup
    effect: Effect


class EventStudyPoint(ContractModel):
    week: int
    coef: float
    low: float
    high: float

    @model_validator(mode="after")
    def _ordered(self) -> Self:
        _check_interval(self.low, self.coef, self.high, f"event_study week {self.week}")
        return self


class DidResult(ContractModel):
    """Model C: dose-response difference-in-differences (PRD §5.4)."""

    beta_pct_per_sd: float | None
    ci_low: float | None
    ci_high: float | None
    pretrend_p: Probability | None
    verdict: Verdict
    data_through: date
    n_cities: NonNegInt
    n_states: NonNegInt
    event_study: list[EventStudyPoint]

    @model_validator(mode="after")
    def _consistent(self) -> Self:
        nums = (self.beta_pct_per_sd, self.ci_low, self.ci_high)
        if self.verdict is Verdict.insufficient_data:
            if any(v is not None for v in nums):
                raise ValueError("insufficient_data DiD must not carry an estimate")
            return self
        if self.beta_pct_per_sd is None or self.ci_low is None or self.ci_high is None:
            raise ValueError("DiD estimate requires beta_pct_per_sd, ci_low, ci_high")
        _check_interval(self.ci_low, self.beta_pct_per_sd, self.ci_high, "did")
        if self.verdict is Verdict.increase and not self.ci_low > 0:
            raise ValueError("DiD verdict increase requires ci_low > 0")
        if self.verdict is Verdict.decrease and not self.ci_high < 0:
            raise ValueError("DiD verdict decrease requires ci_high < 0")
        weeks = [p.week for p in self.event_study]
        if weeks != sorted(set(weeks)):
            raise ValueError("event_study weeks must be strictly increasing")
        return self


class PlaceboBin(ContractModel):
    bin_low: float
    bin_high: float
    n: NonNegInt

    @model_validator(mode="after")
    def _ordered(self) -> Self:
        if not self.bin_low < self.bin_high:
            raise ValueError("placebo bin requires bin_low < bin_high")
        return self


class PlaceboSummary(ContractModel):
    """Placebo-date backtest (PRD §5.5)."""

    fpr_model_a: Probability
    n_placebos: NonNegInt
    histogram: list[PlaceboBin]

    @model_validator(mode="after")
    def _counts(self) -> Self:
        if sum(b.n for b in self.histogram) != self.n_placebos:
            raise ValueError("placebo histogram counts must sum to n_placebos")
        for prev, nxt in pairwise(self.histogram):
            if nxt.bin_low < prev.bin_high:
                raise ValueError("placebo histogram bins must be sorted and non-overlapping")
        return self


class RtciBlock(ContractModel):
    """Monthly national cross-check from the Real-Time Crime Index (PRD §5.6)."""

    available: bool
    effect: Effect | None

    @model_validator(mode="after")
    def _available(self) -> Self:
        if self.available != (self.effect is not None):
            raise ValueError("rtci.effect must be set exactly when rtci.available is true")
        return self


class Source(ContractModel):
    name: NonEmptyStr
    url: HttpUrlStr
    attribution: NonEmptyStr


# --------------------------------------------------------------------------------------
# Top-level documents
# --------------------------------------------------------------------------------------


class ResultsBundle(ContractModel):
    """``/v1/latest/bundle.json`` and ``/v1/latest/gtav/bundle.json``."""

    schema_version: Literal["1.0.0"]
    run_id: NonEmptyStr
    generated_at: datetime
    game: Game
    launch_date: date
    status: AppStatus
    days_post_launch: NonNegInt
    min_days_required: Annotated[int, Field(gt=0)]
    data_through: date
    headline: Headline | None
    status_summary: Summary | None
    exposure: list[ExposureState]
    cities: list[City]
    offenses: list[OffenseEffect]
    did: DidResult | None
    placebo: PlaceboSummary | None
    rtci: RtciBlock
    sources: list[Source]

    @model_validator(mode="after")
    def _gating(self) -> Self:
        slugs = [c.slug for c in self.cities]
        if len(slugs) != len(set(slugs)):
            raise ValueError("city slugs must be unique")
        states = [e.state for e in self.exposure]
        if len(states) != len(set(states)):
            raise ValueError("exposure states must be unique")

        if self.game is Game.GTAV and self.status is not AppStatus.estimating:
            raise ValueError("GTA V bundles are always estimating")

        if self.status is AppStatus.estimating:
            if self.headline is None:
                raise ValueError("estimating bundle requires a headline")
            if self.days_post_launch < self.min_days_required:
                raise ValueError("estimating requires days_post_launch >= min_days_required")
            return self

        # pre_launch / collecting: no verdicts anywhere (PRD §5.7).
        if self.status is AppStatus.pre_launch and self.days_post_launch != 0:
            raise ValueError("pre_launch requires days_post_launch == 0")
        if self.status is AppStatus.collecting and self.days_post_launch >= self.min_days_required:
            raise ValueError("collecting requires days_post_launch < min_days_required")
        if self.headline is not None:
            raise ValueError(f"{self.status.value} bundle must not have a headline")
        if self.status_summary is None:
            raise ValueError(f"{self.status.value} bundle requires status_summary")
        if self.offenses or self.did is not None or self.placebo is not None or self.rtci.available:
            raise ValueError(f"{self.status.value} bundle must not carry estimates")
        for c in self.cities:
            if c.overall is not None or c.offenses:
                raise ValueError(f"{self.status.value} bundle: city {c.slug} carries estimates")
        return self


class SeriesPoint(ContractModel):
    """One day (or week) of observed vs counterfactual counts."""

    date: date
    observed: NonNegFloat
    cf_mean: NonNegFloat | None
    cf_low: NonNegFloat | None
    cf_high: NonNegFloat | None
    is_post: bool
    is_lag_buffer: bool

    @model_validator(mode="after")
    def _band(self) -> Self:
        cf = (self.cf_low, self.cf_mean, self.cf_high)
        if any(v is None for v in cf):
            if any(v is not None for v in cf):
                raise ValueError("cf_low, cf_mean, cf_high must be all set or all null")
            return self
        assert self.cf_low is not None
        assert self.cf_mean is not None
        assert self.cf_high is not None
        _check_interval(self.cf_low, self.cf_mean, self.cf_high, f"series {self.date}")
        return self


class SeriesFile(RootModel[list[SeriesPoint]]):
    """``/v1/latest/series/{scope}/{offense}.json``: a date-ordered array."""

    model_config = ConfigDict(frozen=True)

    @model_validator(mode="after")
    def _ordered(self) -> Self:
        dates = [p.date for p in self.root]
        if any(b <= a for a, b in pairwise(dates)):
            raise ValueError("series dates must be strictly increasing")
        return self


class SourceFreshness(ContractModel):
    source: NonEmptyStr
    city_slug: Slug | None
    last_occurrence_date: date | None
    rows: NonNegInt
    status: FreshnessStatus
    error: str | None
    checked_at: datetime


class Manifest(ContractModel):
    """``/v1/latest/manifest.json``: run metadata and source freshness."""

    schema_version: Literal["1.0.0"]
    run_id: NonEmptyStr
    generated_at: datetime
    git_sha: str
    config_hash: str
    status: AppStatus
    data_through: date
    files: list[NonEmptyStr]
    freshness: list[SourceFreshness]


__all__ = [
    "ALPHA",
    "SCHEMA_VERSION",
    "AppStatus",
    "City",
    "CityOffense",
    "DidResult",
    "Effect",
    "EventStudyPoint",
    "ExposureState",
    "FreshnessStatus",
    "Game",
    "Headline",
    "ItsEffect",
    "Manifest",
    "OffenseEffect",
    "OffenseGroup",
    "PlaceboBin",
    "PlaceboSummary",
    "ResultsBundle",
    "RtciBlock",
    "SeriesFile",
    "SeriesPoint",
    "Source",
    "SourceFreshness",
    "Summary",
    "SummarySource",
    "Verdict",
]
