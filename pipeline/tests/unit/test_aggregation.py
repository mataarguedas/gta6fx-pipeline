"""Dedup, zero-filling, totals, and unmapped handling (PRD §4.2, §4.4)."""

import datetime as dt

import pytest
from ingest_helpers import OFFENSE_MAP

from gta6fx.config.registry import OffenseRule, default_offenses
from gta6fx.ingest.base import make_batch
from gta6fx.transform.aggregation import (
    aggregate_daily,
    dedup_mapped,
    output_groups,
    synthetic_ids,
)
from gta6fx.transform.mapping import OffenseMapper

D = dt.date
AGGS = default_offenses().aggregates
MAPPER = OffenseMapper([OffenseRule.model_validate(r) for r in OFFENSE_MAP])
MAPPED = {"homicide", "aggravated_assault", "robbery", "larceny_theft"}


def agg(rows: list[tuple[str | None, dt.date, str | None]], start: dt.date, end: dt.date):  # type: ignore[no-untyped-def]
    table = make_batch([r[0] for r in rows], [r[1] for r in rows], [r[2] for r in rows])
    return aggregate_daily(
        "testville",
        table,
        MAPPER,
        mapped_groups=MAPPED,
        aggregates=AGGS,
        cover_start=start,
        cover_end=end,
    )


def as_dict(result) -> dict[tuple[dt.date, str], int]:  # type: ignore[no-untyped-def]
    return {(c.date, c.offense_group): c.count for c in result.counts}


# ---------------------------------------------------------------- dedup


def test_dedup_with_ids_keeps_one_row_per_id_and_group() -> None:
    r = dedup_mapped(
        "x",
        ["a", "a", "a", "b"],
        [D(2026, 1, 1)] * 4,
        ["ROB", "ROB", "HOM", "ROB"],
        ["robbery", "robbery", "homicide", "robbery"],
    )
    # 'a' robbery twice (paging overlap) -> one; 'a' homicide is a distinct offense on one incident
    assert sorted(r.groups) == ["homicide", "robbery", "robbery"]
    assert r.duplicates == 1


def test_dedup_without_ids_keeps_genuine_repeats_and_is_stable() -> None:
    dates = [D(2026, 1, 1), D(2026, 1, 1), D(2026, 1, 2)]
    offenses = ["ROB", "ROB", "ROB"]
    first = synthetic_ids("x", dates, offenses)
    assert first == synthetic_ids("x", dates, offenses)  # stable across re-pulls
    assert len(set(first)) == 3  # identical-looking incidents are not collapsed
    assert all(s.startswith("h:") and len(s) == 2 + 64 for s in first)
    assert synthetic_ids("y", dates, offenses) != first  # city is part of the key

    r = dedup_mapped("x", [None, None, None], dates, offenses, ["robbery"] * 3)
    assert r.duplicates == 0
    assert len(r.groups) == 3


def test_dedup_mixed_ids_and_nulls() -> None:
    r = dedup_mapped(
        "x",
        ["a", None, "a", None],
        [D(2026, 1, 1)] * 4,
        ["ROB"] * 4,
        ["robbery"] * 4,
    )
    assert r.duplicates == 1
    assert len(r.groups) == 3


def test_duplicate_rows_count_once_in_daily_counts() -> None:
    day = D(2026, 3, 1)
    res = agg([("1", day, "ROB"), ("1", day, "ROB"), ("2", day, "ROB")], day, day)
    assert as_dict(res)[(day, "robbery")] == 2
    assert res.duplicates == 1


# ---------------------------------------------------------------- zero filling


def test_explicit_zeros_for_every_day_and_group() -> None:
    start, end = D(2026, 3, 1), D(2026, 3, 10)
    res = agg([("1", D(2026, 3, 5), "ROB")], start, end)
    groups = output_groups(MAPPED, AGGS)
    assert len(res.counts) == 10 * len(groups)
    d = as_dict(res)
    assert d[(D(2026, 3, 1), "robbery")] == 0
    assert d[(D(2026, 3, 5), "robbery")] == 1
    assert d[(D(2026, 3, 10), "all_total")] == 0
    assert {c.date for c in res.counts} == {start + dt.timedelta(days=i) for i in range(10)}


def test_empty_table_still_zero_fills() -> None:
    res = agg([], D(2026, 2, 27), D(2026, 3, 1))
    assert len(res.counts) == 3 * len(output_groups(MAPPED, AGGS))
    assert all(c.count == 0 for c in res.counts)
    assert res.max_date is None


def test_rows_outside_cover_are_ignored_and_counted() -> None:
    res = agg(
        [("1", D(2026, 3, 1), "ROB"), ("2", D(2026, 3, 9), "ROB")], D(2026, 3, 1), D(2026, 3, 5)
    )
    assert res.rows_out_of_range == 1
    assert res.group_totals["robbery"] == 1


def test_bad_cover_range() -> None:
    with pytest.raises(ValueError, match="cover_start"):
        agg([], D(2026, 3, 2), D(2026, 3, 1))


# ---------------------------------------------------------------- totals


def test_totals_equal_sum_of_components() -> None:
    day = D(2026, 4, 1)
    rows = [
        ("1", day, "HOM"),
        ("2", day, "ASLT"),
        ("3", day, "ASLT"),
        ("4", day, "ROB"),
        ("5", day, "THEFT FROM AUTO"),
        ("6", day, "THEFT"),
        ("7", day, "THEFT"),
    ]
    d = as_dict(agg(rows, day, day))
    assert d[(day, "violent_total")] == 1 + 2 + 1
    assert d[(day, "property_total")] == 3
    assert d[(day, "all_total")] == 7
    for total, comps in AGGS.items():
        assert d[(day, total)] == sum(d.get((day, c), 0) for c in comps)


def test_unmapped_offenses_do_not_enter_totals() -> None:
    day = D(2026, 4, 1)
    rows = [("1", day, "ROB"), ("2", day, "VANDALISM"), ("3", day, None), ("4", day, "VANDALISM")]
    res = agg(rows, day, day)
    d = as_dict(res)
    assert d[(day, "all_total")] == 1
    assert d[(day, "violent_total")] == 1
    assert res.mapping.unmapped == 3
    assert res.mapping.unmapped_values["VANDALISM"] == 2


def test_only_mapped_groups_and_their_aggregates_are_emitted() -> None:
    # burglary / motor_vehicle_theft are not mapped: the gap is left visible, not zero-filled
    groups = output_groups(MAPPED, AGGS)
    assert "burglary" not in groups
    assert "motor_vehicle_theft" not in groups
    assert {"violent_total", "property_total", "all_total"} <= set(groups)
    assert output_groups({"robbery"}, AGGS) == ["robbery", "all_total", "violent_total"]


def test_revised_data_changes_counts() -> None:
    """A re-pull where an incident was reclassified and another withdrawn."""
    day = D(2026, 5, 1)
    before = as_dict(agg([("1", day, "ROB"), ("2", day, "ROB")], day, day))
    after = as_dict(agg([("1", day, "ASLT")], day, day))
    assert before[(day, "robbery")] == 2
    assert after[(day, "robbery")] == 0
    assert after[(day, "aggravated_assault")] == 1
    assert before[(day, "all_total")] == 2
    assert after[(day, "all_total")] == 1
