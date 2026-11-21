"""What gets summarized: one ``SummaryUnit`` per headline, city, or GTA V page (PRD §6).

A unit holds only structured numbers and labels for one result; it is the entire input
the model sees (no raw data, no free text from sources). ``canonical_json`` is the
stable serialization used both in the prompt and in the cache key.
"""

import datetime as dt
import json
from collections.abc import Mapping, Sequence
from typing import Literal

from pydantic import BaseModel, ConfigDict

from gta6fx.db.records import ResultRecord
from gta6fx_contracts import AppStatus, Effect, Game, Verdict

UnitKind = Literal["headline", "city", "gtav"]

GAME_LABEL = {Game.GTA6: "GTA 6", Game.GTAV: "GTA V"}


class SummaryUnit(BaseModel):
    """Structured input for one summary. Effect fields are null outside ``estimating``."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    kind: UnitKind
    game: Game
    status: AppStatus
    #: Human label of the scope, e.g. "8 US cities" or "Chicago".
    area: str
    #: Number of cities in the scope (1 for a city).
    n_cities: int
    launch_date: dt.date
    data_through: dt.date
    days_post_launch: int
    min_days_required: int
    verdict: Verdict | None = None
    effect_pct: float | None = None
    ci_low: float | None = None
    ci_high: float | None = None
    placebo_p: float | None = None
    q_value: float | None = None
    methods_agree: bool | None = None
    window_days: int | None = None

    @property
    def unit_id(self) -> str:
        return f"{self.game.value}:{self.kind}:{self.area}"

    @property
    def has_estimate(self) -> bool:
        return (
            self.status is AppStatus.estimating
            and self.verdict is not None
            and self.verdict is not Verdict.insufficient_data
            and self.effect_pct is not None
            and self.ci_low is not None
            and self.ci_high is not None
        )

    def canonical_json(self) -> str:
        return json.dumps(self.model_dump(mode="json"), sort_keys=True, separators=(",", ":"))

    @classmethod
    def from_effect(
        cls,
        kind: UnitKind,
        game: Game,
        area: str,
        n_cities: int,
        effect: Effect,
        *,
        launch_date: dt.date,
        days_post_launch: int,
        min_days_required: int,
    ) -> "SummaryUnit":
        """An ``estimating`` unit. Numbers are rounded to what the site displays."""

        def r1(x: float | None) -> float | None:
            return None if x is None else round(x, 1)

        def r3(x: float | None) -> float | None:
            return None if x is None else round(x, 3)

        return cls(
            kind=kind,
            game=game,
            status=AppStatus.estimating,
            area=area,
            n_cities=n_cities,
            launch_date=launch_date,
            data_through=effect.data_through,
            days_post_launch=days_post_launch,
            min_days_required=min_days_required,
            verdict=effect.verdict,
            effect_pct=r1(effect.effect_pct),
            ci_low=r1(effect.ci_low),
            ci_high=r1(effect.ci_high),
            placebo_p=r3(effect.placebo_p),
            q_value=r3(effect.q_value),
            methods_agree=effect.methods_agree,
            window_days=effect.window_days,
        )


def units_from_results(
    records: Sequence[ResultRecord],
    game: Game,
    city_names: Mapping[str, str],
) -> list[SummaryUnit]:
    """Headline (or GTA V) unit plus one unit per city, from one run's ``analyze`` records.

    Uses the ``_run``/``meta`` record for status and dates, ``national``/``all_total``
    ``effect`` + ``pooled`` for the headline, and ``{slug}``/``all_total`` ``effect`` per
    city. Before ``estimating`` only the headline-kind status unit is returned."""
    by_key = {(r.scope, r.offense, r.model): r.payload for r in records if r.game == game.value}
    meta = by_key.get(("_run", "all_total", "meta"))
    if meta is None:
        raise KeyError(f"no meta record for {game.value} in these results")
    status = AppStatus(meta["status"])
    launch = dt.date.fromisoformat(meta["launch_date"])
    through = dt.date.fromisoformat(meta["data_through"])
    days = int(meta["days_post_launch"])
    min_days = int(meta["min_days_required"])
    cities = [c["slug"] for c in meta.get("cities", [])]
    head_kind: UnitKind = "gtav" if game is Game.GTAV else "headline"

    national = by_key.get(("national", "all_total", "effect"))
    pooled = by_key.get(("national", "all_total", "pooled"))
    n_pooled = len(pooled["cities"]) if pooled and pooled.get("cities") else len(cities)

    if status is not AppStatus.estimating or national is None:
        return [
            SummaryUnit(
                kind=head_kind,
                game=game,
                status=status,
                area=f"{len(cities)} US cities",
                n_cities=len(cities),
                launch_date=launch,
                data_through=through,
                days_post_launch=days,
                min_days_required=min_days,
            )
        ]

    def unit(kind: UnitKind, area: str, n: int, payload: dict[str, object]) -> SummaryUnit:
        return SummaryUnit.from_effect(
            kind, game, area, n, Effect.model_validate(payload),
            launch_date=launch, days_post_launch=days, min_days_required=min_days,
        )  # fmt: skip

    units = [unit(head_kind, f"{n_pooled} US cities", n_pooled, national)]
    for slug in cities:
        payload = by_key.get((slug, "all_total", "effect"))
        if payload is None:
            continue
        name = city_names.get(slug, slug)
        units.append(unit("city", name, 1, payload))
    return units
