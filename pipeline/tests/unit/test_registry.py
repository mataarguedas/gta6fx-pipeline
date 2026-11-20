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


# --------------------------------------------------------------------------------------
# dataset refs, archives, identifiers (Prompt 5)
# --------------------------------------------------------------------------------------

ALL_FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "http"


@pytest.mark.parametrize(
    "city", [c for c in CITIES.cities if c.status == "verified"], ids=lambda c: c.slug
)
def test_every_verified_city_has_a_recorded_fixture(city: CityConfig) -> None:
    assert (ALL_FIXTURES / city.adapter / f"{city.slug}.json").is_file()
    assert len(city.mapped_groups) >= 4


@pytest.mark.parametrize(
    ("adapter", "ref", "ok"),
    [
        ("socrata", "data.example.gov/abcd-1234", True),
        ("socrata", "https://data.example.gov/abcd-1234", False),
        ("arcgis", "https://g.example.gov/arcgis/rest/services/X/FeatureServer/0", True),
        ("arcgis", "https://g.example.gov/arcgis/rest/services/X/MapServer/12", True),
        ("arcgis", "https://g.example.gov/arcgis/rest/services/X/FeatureServer", False),
        ("arcgis", "http://g.example.gov/x/FeatureServer/0", False),
        ("ckan", "data.example.gov/0123abcd-0000-1111-2222-333344445555", True),
        ("ckan", "data.example.gov/not-a-uuid", False),
        ("carto", "phl.carto.com/incidents_part1_part2", True),
        ("carto", "phl.carto.com/drop table", False),
    ],
)
def test_dataset_ref_patterns(adapter: str, ref: str, ok: bool) -> None:
    kw: dict[str, Any] = {"adapter": adapter, "dataset_ref": ref}
    if ok:
        CityConfig.model_validate(_city(**kw))
    else:
        with pytest.raises(ValidationError, match="dataset_ref"):
            CityConfig.model_validate(_city(**kw))


@pytest.mark.parametrize("field", ["date_field", "offense_field", "id_field"])
def test_field_names_must_be_identifiers(field: str) -> None:
    with pytest.raises(ValidationError, match="identifiers"):
        CityConfig.model_validate(_city(**{field: "x; DROP TABLE y"}))


def _archive(ref: str, until: str, **kw: Any) -> dict[str, Any]:
    return {"dataset_ref": ref, "covers_until": until, **kw}


def test_archives_must_be_ordered_and_valid() -> None:
    a21 = _archive("data.example.gov/aaaa-2021", "2021-12-31")
    a22 = _archive("data.example.gov/aaaa-2022", "2022-12-31", id_field="report_no")
    CityConfig.model_validate(_city(archives=[a21, a22]))
    with pytest.raises(ValidationError, match="ordered"):
        CityConfig.model_validate(_city(archives=[a22, a21]))
    with pytest.raises(ValidationError, match="dataset_ref"):
        CityConfig.model_validate(_city(archives=[_archive("nope", "2021-12-31")]))
    with pytest.raises(ValidationError, match="identifiers"):
        CityConfig.model_validate(
            _city(archives=[_archive("data.example.gov/aaaa-2021", "2021-12-31", id_field="a b")])
        )


def test_segments_pick_archives_that_can_hold_the_window() -> None:
    c = CityConfig.model_validate(
        _city(
            id_field="report",
            archives=[
                _archive("data.example.gov/aaaa-2021", "2021-12-31", id_field="report_no"),
                _archive("data.example.gov/aaaa-2022", "2022-12-31"),
            ],
        )
    )
    import datetime as dt

    def refs(day: dt.date) -> list[tuple[str, str | None]]:
        return [(s.dataset_ref, s.id_field) for s in c.segments(day)]

    current = ("data.example.gov/abcd-1234", "report")
    assert refs(dt.date(2023, 1, 1)) == [current]
    assert refs(dt.date(2022, 6, 1)) == [("data.example.gov/aaaa-2022", "report"), current]
    assert refs(dt.date(2021, 7, 1)) == [
        ("data.example.gov/aaaa-2021", "report_no"),
        ("data.example.gov/aaaa-2022", "report"),
        current,
    ]


def test_split_ref() -> None:
    from gta6fx.config.registry import split_ref

    assert split_ref("carto", "phl.carto.com/incidents") == ("phl.carto.com", "incidents")
    with pytest.raises(ValueError, match="cannot split"):
        split_ref("arcgis", "https://g.example.gov/x/FeatureServer/0")
