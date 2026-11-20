"""Typed loaders for offenses.yaml and cities.yaml (PRD §4.2, §4.3)."""

import datetime as dt
import re
from functools import lru_cache
from importlib import resources
from pathlib import Path
from typing import Any, Literal, Self
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

import yaml
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from gta6fx_contracts import OffenseGroup

BASE_GROUPS: tuple[str, ...] = (
    "homicide",
    "aggravated_assault",
    "robbery",
    "burglary",
    "larceny_theft",
    "motor_vehicle_theft",
)

AdapterKind = Literal["socrata", "arcgis", "ckan", "carto"]
CityStatus = Literal["verified", "todo", "unsupported"]
TimestampKind = Literal["floating", "utc"]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


# --------------------------------------------------------------------------------------
# offenses.yaml
# --------------------------------------------------------------------------------------


class OffenseGroupConfig(_Strict):
    category: Literal["violent", "property", "aggregate"]
    granularity: Literal["daily", "weekly"]
    components: tuple[str, ...] = ()


class OffensesConfig(_Strict):
    version: int
    groups: dict[str, OffenseGroupConfig]

    @model_validator(mode="after")
    def _consistent(self) -> Self:
        expected = {o.value for o in OffenseGroup}
        if set(self.groups) != expected:
            raise ValueError(f"offense groups must match the contract exactly: {sorted(expected)}")
        for name, g in self.groups.items():
            if g.category == "aggregate":
                if not g.components:
                    raise ValueError(f"aggregate {name} needs components")
                bad = [c for c in g.components if c not in BASE_GROUPS]
                if bad:
                    raise ValueError(f"aggregate {name} has non-base components {bad}")
            elif g.components:
                raise ValueError(f"base group {name} must not have components")
            if name in BASE_GROUPS and g.category == "aggregate":
                raise ValueError(f"{name} is a base group, not an aggregate")
        return self

    @property
    def aggregates(self) -> dict[str, tuple[str, ...]]:
        return {n: g.components for n, g in self.groups.items() if g.category == "aggregate"}


# --------------------------------------------------------------------------------------
# cities.yaml
# --------------------------------------------------------------------------------------


class OffenseRule(_Strict):
    match: str | None = None
    regex: str | None = None
    group: str

    @model_validator(mode="after")
    def _one_matcher(self) -> Self:
        if (self.match is None) == (self.regex is None):
            raise ValueError("an offense rule needs exactly one of `match` or `regex`")
        if self.group not in BASE_GROUPS:
            raise ValueError(
                f"offense rules may only target base groups {BASE_GROUPS}, got {self.group!r}"
            )
        if self.regex is not None:
            try:
                re.compile(self.regex)
            except re.error as exc:
                raise ValueError(f"invalid regex {self.regex!r}: {exc}") from exc
        return self


class SocrataRef(_Strict):
    domain: str
    dataset_id: str


_SOCRATA_REF = re.compile(r"^(?P<domain>[a-z0-9.-]+\.[a-z]{2,})/(?P<id>[a-z0-9]{4}-[a-z0-9]{4})$")


class CityConfig(_Strict):
    slug: str = Field(pattern=r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
    name: str
    state: str = Field(pattern=r"^[A-Z]{2}$")
    fips: str = Field(pattern=r"^[0-9]{2}$")
    lat: float = Field(ge=18, le=72)  # US incl. AK/HI
    lon: float = Field(ge=-180, le=-60)
    timezone: str
    adapter: AdapterKind
    status: CityStatus
    dataset_ref: str | None = None
    date_field: str | None = None
    timestamp_kind: TimestampKind = "floating"
    offense_field: str | None = None
    id_field: str | None = None
    history_start: dt.date | None = None
    offense_map: tuple[OffenseRule, ...] = ()
    notes: str | None = None

    @field_validator("timezone")
    @classmethod
    def _tz(cls, value: str) -> str:
        try:
            ZoneInfo(value)
        except (ZoneInfoNotFoundError, ValueError) as exc:
            raise ValueError(f"unknown IANA timezone {value!r}") from exc
        return value

    @model_validator(mode="after")
    def _verified_is_complete(self) -> Self:
        if self.status != "verified":
            return self
        missing = [
            f
            for f in ("dataset_ref", "date_field", "offense_field", "history_start")
            if getattr(self, f) is None
        ]
        if missing:
            raise ValueError(f"{self.slug}: verified city is missing {missing}")
        if not self.offense_map:
            raise ValueError(f"{self.slug}: verified city needs an offense_map")
        if self.adapter == "socrata":
            assert self.dataset_ref is not None
            if not _SOCRATA_REF.match(self.dataset_ref):
                raise ValueError(
                    f"{self.slug}: socrata dataset_ref must look like 'domain/abcd-1234'"
                )
        return self

    @property
    def tz(self) -> ZoneInfo:
        return ZoneInfo(self.timezone)

    @property
    def mapped_groups(self) -> set[str]:
        return {r.group for r in self.offense_map}

    def socrata_ref(self) -> SocrataRef:
        if self.adapter != "socrata" or self.dataset_ref is None:
            raise ValueError(f"{self.slug} is not a configured socrata city")
        m = _SOCRATA_REF.match(self.dataset_ref)
        if not m:
            raise ValueError(f"{self.slug}: bad socrata dataset_ref {self.dataset_ref!r}")
        return SocrataRef(domain=m["domain"], dataset_id=m["id"])


class CitiesConfig(_Strict):
    version: int
    anchors: dict[str, Any] = Field(default_factory=dict)  # YAML anchor holder only
    cities: tuple[CityConfig, ...]

    @model_validator(mode="after")
    def _unique(self) -> Self:
        slugs = [c.slug for c in self.cities]
        dupes = {s for s in slugs if slugs.count(s) > 1}
        if dupes:
            raise ValueError(f"duplicate city slugs: {sorted(dupes)}")
        return self

    def get(self, slug: str) -> CityConfig:
        for c in self.cities:
            if c.slug == slug:
                return c
        raise KeyError(slug)

    def by_status(self, status: CityStatus) -> list[CityConfig]:
        return [c for c in self.cities if c.status == status]


# --------------------------------------------------------------------------------------
# loading
# --------------------------------------------------------------------------------------


def _read_yaml(path: Path | None, packaged: str) -> Any:
    if path is not None:
        text = path.read_text(encoding="utf-8")
    else:
        text = resources.files("gta6fx.config").joinpath(packaged).read_text(encoding="utf-8")
    return yaml.safe_load(text)


def load_offenses(path: Path | None = None) -> OffensesConfig:
    return OffensesConfig.model_validate(_read_yaml(path, "offenses.yaml"))


def load_cities(path: Path | None = None) -> CitiesConfig:
    return CitiesConfig.model_validate(_read_yaml(path, "cities.yaml"))


@lru_cache(maxsize=1)
def default_offenses() -> OffensesConfig:
    return load_offenses()


@lru_cache(maxsize=1)
def default_cities() -> CitiesConfig:
    return load_cities()
