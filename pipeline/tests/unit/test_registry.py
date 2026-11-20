from pathlib import Path
from typing import Any

import pytest
import yaml
from pydantic import ValidationError

from gta6fx.config.registry import (
    BASE_GROUPS,
    CitiesConfig,
    CityConfig,
    OffenseRule,
    OffensesConfig,
    load_cities,
    load_offenses,
)

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "http" / "socrata"
CITIES = load_cities()
PRD_CANDIDATES = {
    "chicago", "new-york", "los-angeles", "san-francisco", "seattle", "austin", "dallas",
    "denver", "philadelphia", "baltimore", "washington-dc", "boston", "new-orleans",
    "cincinnati", "kansas-city-mo", "detroit", "louisville", "nashville", "minneapolis",
    "oakland", "phoenix", "memphis", "raleigh", "tucson", "montgomery-county-md",
}  # fmt: skip


# --------------------------------------------------------------------------------------
# offenses.yaml
# --------------------------------------------------------------------------------------


def test_offenses_yaml_is_valid() -> None:
    offenses = load_offenses()
    assert offenses.groups["homicide"].granularity == "weekly"
    assert offenses.aggregates["violent_total"] == ("homicide", "aggravated_assault", "robbery")
    assert offenses.aggregates["property_total"] == (
        "burglary",
        "larceny_theft",
        "motor_vehicle_theft",
    )
    assert set(offenses.aggregates["all_total"]) == set(BASE_GROUPS)


def _offenses_raw() -> dict[str, Any]:
    data: dict[str, Any] = yaml.safe_load(
        (Path(__file__).resolve().parents[2] / "src/gta6fx/config/offenses.yaml").read_text()
    )
    return data


def test_offenses_must_match_contract() -> None:
    raw = _offenses_raw()
    del raw["groups"]["robbery"]
    with pytest.raises(ValidationError, match="match the contract"):
        OffensesConfig.model_validate(raw)


def test_aggregate_components_must_be_base_groups() -> None:
    raw = _offenses_raw()
    raw["groups"]["all_total"]["components"] = ["violent_total", "property_total"]
    with pytest.raises(ValidationError, match="non-base"):
        OffensesConfig.model_validate(raw)


# --------------------------------------------------------------------------------------
# cities.yaml
# --------------------------------------------------------------------------------------


def test_cities_yaml_covers_every_prd_candidate() -> None:
    assert {c.slug for c in CITIES.cities} == PRD_CANDIDATES


@pytest.mark.parametrize("city", CITIES.cities, ids=lambda c: c.slug)
def test_every_city_entry_is_valid(city: CityConfig) -> None:
    # Re-validate each entry on its own (the file loaded, so this must pass).
    CityConfig.model_validate(city.model_dump())
    assert city.tz is not None


VERIFIED_SOCRATA = [c for c in CITIES.cities if c.status == "verified" and c.adapter == "socrata"]


@pytest.mark.parametrize("city", VERIFIED_SOCRATA, ids=lambda c: c.slug)
def test_verified_socrata_cities_are_complete(city: CityConfig) -> None:
    ref = city.socrata_ref()
    assert ref.domain
    assert ref.dataset_id
    assert city.offense_map
    assert set(city.mapped_groups) <= set(BASE_GROUPS)
    assert len(city.mapped_groups) >= 4, "PRD §4.3 rule 4: >= 4 of 6 base groups"
    assert (FIXTURES / f"{city.slug}.json").is_file(), "record a fixture for offline tests"


def test_at_least_some_socrata_cities_verified() -> None:
    assert len(VERIFIED_SOCRATA) >= 8


def _city(**overrides: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "slug": "testville",
        "name": "Testville",
        "state": "IL",
        "fips": "17",
        "lat": 41.0,
        "lon": -87.0,
        "timezone": "America/Chicago",
        "adapter": "socrata",
        "status": "verified",
        "dataset_ref": "data.example.gov/abcd-1234",
        "date_field": "date",
        "offense_field": "code",
        "history_start": "2020-01-01",
        "offense_map": [{"match": "120", "group": "robbery"}],
    }
    return {**base, **overrides}


@pytest.mark.parametrize(
    ("overrides", "message"),
    [
        ({"timezone": "Mars/Olympus"}, "timezone"),
        ({"dataset_ref": None}, "missing"),
        ({"offense_map": []}, "offense_map"),
        ({"dataset_ref": "not a ref"}, "dataset_ref"),
        ({"slug": "Not A Slug"}, "slug"),
        ({"adapter": "ftp"}, "adapter"),
        ({"state": "Illinois"}, "state"),
    ],
)
def test_invalid_city_rejected(overrides: dict[str, Any], message: str) -> None:
    with pytest.raises(ValidationError, match=message):
        CityConfig.model_validate(_city(**overrides))


def test_todo_city_needs_no_dataset() -> None:
    city = CityConfig.model_validate(
        _city(status="todo", dataset_ref=None, date_field=None, offense_map=[])
    )
    with pytest.raises(ValueError, match="not a configured socrata city"):
        city.socrata_ref()


@pytest.mark.parametrize(
    ("rule", "message"),
    [
        ({"group": "robbery"}, "exactly one"),
        ({"match": "1", "regex": "1", "group": "robbery"}, "exactly one"),
        ({"match": "1", "group": "violent_total"}, "base groups"),
        ({"match": "1", "group": "carjacking"}, "base groups"),
        ({"regex": "([", "group": "robbery"}, "invalid regex"),
    ],
)
def test_invalid_offense_rule(rule: dict[str, Any], message: str) -> None:
    with pytest.raises(ValidationError, match=message):
        OffenseRule.model_validate(rule)


def test_duplicate_slugs_rejected() -> None:
    with pytest.raises(ValidationError, match="duplicate"):
        CitiesConfig.model_validate({"version": 1, "cities": [_city(), _city()]})


def test_unknown_top_level_key_rejected() -> None:
    with pytest.raises(ValidationError):
        CitiesConfig.model_validate({"version": 1, "cities": [], "extra": 1})


def test_lookup_helpers() -> None:
    assert CITIES.get("chicago").name == "Chicago"
    with pytest.raises(KeyError):
        CITIES.get("atlantis")
    assert all(c.status == "todo" for c in CITIES.by_status("todo"))
