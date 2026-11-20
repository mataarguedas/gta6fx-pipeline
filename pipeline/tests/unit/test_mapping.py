import datetime as dt

import pytest

from gta6fx.config.registry import OffenseRule, load_cities
from gta6fx.ingest.base import make_batch
from gta6fx.transform.mapping import NULL_LABEL, OffenseMapper

D = dt.date(2026, 11, 19)


def rules(*items: dict[str, str]) -> list[OffenseRule]:
    return [OffenseRule.model_validate(i) for i in items]


def test_exact_match_is_case_insensitive_and_trimmed() -> None:
    m = OffenseMapper(rules({"match": "Aggravated Assault", "group": "aggravated_assault"}))
    assert m.map_value("aggravated assault") == "aggravated_assault"
    assert m.map_value("  AGGRAVATED ASSAULT ") == "aggravated_assault"
    assert m.map_value("Aggravated Assault - Gun") is None, "exact means exact"


def test_regex_is_a_full_match() -> None:
    m = OffenseMapper(rules({"regex": "23[A-H]", "group": "larceny_theft"}))
    assert m.map_value("23F") == "larceny_theft"
    assert m.map_value("23f") == "larceny_theft"
    assert m.map_value("23Z") is None
    assert m.map_value("123F") is None
    assert m.map_value("23FX") is None


def test_first_rule_in_file_order_wins() -> None:
    m = OffenseMapper(
        rules(
            {"regex": "Larceny.*", "group": "larceny_theft"},
            {"match": "Larceny - Auto Parts", "group": "motor_vehicle_theft"},
        )
    )
    assert m.map_value("Larceny - Auto Parts") == "larceny_theft"


def test_null_and_unknown_are_unmapped() -> None:
    m = OffenseMapper(rules({"match": "120", "group": "robbery"}))
    assert m.map_value(None) is None
    assert m.map_values(["120", "999", None]) == ["robbery", None, None]


def test_map_table_adds_group_column_and_reports_unmapped() -> None:
    m = OffenseMapper(
        rules(
            {"match": "120", "group": "robbery"},
            {"regex": "23[A-H]", "group": "larceny_theft"},
        )
    )
    raw = ["120", "23F", "23C", "999", "999", None, "13B", "120"]
    table = make_batch([str(i) for i in range(len(raw))], [D] * len(raw), raw)
    out, report = m.map_table(table)

    assert out.column("offense_group").to_pylist() == [
        "robbery", "larceny_theft", "larceny_theft", None, None, None, None, "robbery",
    ]  # fmt: skip
    assert out.num_rows == table.num_rows, "no rows are dropped by mapping"
    assert report.total == 8
    assert report.mapped == {"larceny_theft": 2, "robbery": 2}
    assert report.unmapped == 4
    assert report.unmapped_values == {"999": 2, NULL_LABEL: 1, "13B": 1}
    assert report.top_unmapped(1) == [("999", 2)]


def test_empty_table() -> None:
    out, report = OffenseMapper(rules({"match": "1", "group": "robbery"})).map_table(
        make_batch([], [], [])
    )
    assert out.num_rows == 0
    assert report.total == 0
    assert report.unmapped == 0


@pytest.mark.parametrize(
    ("code", "group"),
    [
        ("09A", "homicide"),
        ("09B", None),  # negligent manslaughter is not homicide in UCR Part I
        ("13A", "aggravated_assault"),
        ("13B", None),  # simple assault excluded
        ("120", "robbery"),
        ("220", "burglary"),
        ("23A", "larceny_theft"),
        ("23H", "larceny_theft"),
        ("240", "motor_vehicle_theft"),
        ("999", None),
    ],
)
def test_shared_nibrs_map(code: str, group: str | None) -> None:
    for slug in ("seattle", "dallas", "montgomery-county-md"):
        city = load_cities().get(slug)
        assert OffenseMapper(city.offense_map).map_value(code) == group, slug


@pytest.mark.parametrize(
    ("slug", "value", "group"),
    [
        ("chicago", "04B", "aggravated_assault"),
        ("chicago", "08B", None),  # simple battery
        ("san-francisco", "Robbery - Carjacking", "robbery"),
        ("san-francisco", "Motor Vehicle Theft (Attempted)", "motor_vehicle_theft"),
        ("san-francisco", "Simple Assault", None),
        ("austin", "Auto Theft", "motor_vehicle_theft"),
        ("austin", "Theft", "larceny_theft"),
        ("oakland", "BURG - AUTO", "larceny_theft"),
        ("oakland", "HOMICIDE", None),  # deliberately unmapped; see cities.yaml notes
        ("new-york", "341", "larceny_theft"),
        ("cincinnati", "Theft from Auto", "larceny_theft"),
    ],
)
def test_city_specific_maps(slug: str, value: str, group: str | None) -> None:
    city = load_cities().get(slug)
    assert OffenseMapper(city.offense_map).map_value(value) == group
