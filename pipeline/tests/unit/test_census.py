"""Census PEP parsing, the committed population CSV, and loading into repos (offline)."""

import datetime as dt
from pathlib import Path

import httpx
import pytest
import respx
from ingest_helpers import ingest_city
from typer.testing import CliRunner

from gta6fx.cli import app
from gta6fx.config.registry import default_cities
from gta6fx.db.memory import memory_repos
from gta6fx.db.records import CityRecord
from gta6fx.ingest.census import (
    PEP_URL,
    STATES,
    CensusError,
    PepTables,
    PopulationRow,
    apply_population,
    build_population_rows,
    dump_population_csv,
    load_population,
    parse_pep,
    parse_population_csv,
)
from gta6fx.ingest.national import ingest_census

FIXTURE = Path(__file__).resolve().parents[1] / "fixtures" / "http" / "census"
PEP_TEXT = (FIXTURE / "sub-est2025_trimmed.csv").read_bytes().decode("latin-1")
NOW = dt.datetime(2026, 11, 20, 9, tzinfo=dt.UTC)


def test_parse_pep_levels_and_latest_year() -> None:
    pep = parse_pep(PEP_TEXT)
    assert pep.year == 2025
    assert pep.states["17"] == ("Illinois", pep.states["17"][1])
    assert pep.places["1714000"][0] == "Chicago city"
    assert pep.places["1714000"][1] == 2731585  # recorded value
    assert pep.counties["24031"][0] == "Montgomery County"
    assert "1714000" in pep.places
    # county-subdivision rows (SUMLEV 061) are not places
    assert len(pep.places) == 3
    assert parse_pep(PEP_TEXT, year=2020).year == 2020


def test_parse_pep_errors() -> None:
    with pytest.raises(CensusError, match="POPESTIMATE"):
        parse_pep("SUMLEV,STATE,NAME\n040,01,Alabama\n")
    with pytest.raises(CensusError, match="POPESTIMATE1999"):
        parse_pep(PEP_TEXT, year=1999)


def full_pep() -> PepTables:
    pep = parse_pep(PEP_TEXT)
    states = {fips: (name, 1_000_000) for _, (fips, name) in STATES.items()}
    return PepTables(pep.year, {**states, **pep.states}, pep.places, pep.counties)


def test_build_rows_states_places_and_county() -> None:
    cities = [
        ingest_city("chicago", census_geoid="1714000", fips="17"),
        ingest_city("montgomery-county-md", census_geoid="24031", fips="24", state="MD"),
        ingest_city("no-geoid"),
    ]
    rows = build_population_rows(full_pep(), cities)
    states = [r for r in rows if r.kind == "state"]
    assert len(states) == 51
    assert {r.key for r in states} == set(STATES)
    city = {r.key: r for r in rows if r.kind == "city"}
    assert set(city) == {"chicago", "montgomery-county-md"}
    assert city["montgomery-county-md"].population == 1074582  # recorded county value
    with pytest.raises(CensusError, match="not in the PEP file"):
        build_population_rows(full_pep(), [ingest_city("x", census_geoid="1799999")])
    with pytest.raises(CensusError, match="no state row"):
        build_population_rows(parse_pep(PEP_TEXT), [])  # trimmed fixture lacks most states


def test_population_csv_roundtrip_and_validation() -> None:
    rows = [
        PopulationRow("state", "IL", "Illinois", "17", 2025, 12_719_141),
        PopulationRow("city", "chicago", "Chicago city", "1714000", 2025, 2_731_585),
    ]
    text = dump_population_csv(rows)
    assert text.startswith("# GENERATED")
    assert parse_population_csv(text) == rows
    with pytest.raises(CensusError, match="header"):
        parse_population_csv("a,b\n1,2\n")
    with pytest.raises(CensusError, match="positive"):
        parse_population_csv(text.replace("12719141", "0"))
    with pytest.raises(CensusError, match="bad kind"):
        parse_population_csv(text.replace("state,IL", "county,IL"))


def test_committed_population_file_covers_every_included_city() -> None:
    rows = load_population()
    states = {r.key for r in rows if r.kind == "state"}
    assert states == set(STATES)
    cities = {r.key: r for r in rows if r.kind == "city"}
    configured = [c for c in default_cities().cities if c.census_geoid]
    assert {c.slug for c in configured} == set(cities)
    for c in configured:
        assert cities[c.slug].geoid == c.census_geoid
        assert cities[c.slug].population > 100_000
    assert {r.year for r in rows} == {2025}


def test_apply_population_sets_city_and_state_rows() -> None:
    repos = memory_repos()
    chicago = ingest_city("chicago", census_geoid="1714000", fips="17")
    missing = ingest_city("gone", census_geoid="1799999", fips="17")
    repos.cities.upsert(
        [CityRecord("chicago", "Chicago", "IL", "17", 41.9, -87.6, "socrata", included=True)]
    )
    rows = [
        PopulationRow("state", "IL", "Illinois", "17", 2025, 12_719_141),
        PopulationRow("city", "chicago", "Chicago city", "1714000", 2025, 2_731_585),
    ]
    res = apply_population(
        rows, cities=[chicago, missing], cities_repo=repos.cities, states_repo=repos.states
    )
    assert (res.states, res.cities, res.missing_cities) == (1, 1, ["gone"])
    city = repos.cities.get("chicago")
    assert city is not None
    assert city.population == 2_731_585
    assert city.included  # untouched
    state = repos.states.get("IL")
    assert state is not None
    assert (state.fips, state.population, state.population_year) == ("17", 12_719_141, 2025)

    bad = [PopulationRow("state", "IL", "Illinois", "99", 2025, 1)]
    with pytest.raises(CensusError, match="FIPS"):
        apply_population(bad, cities=[], cities_repo=repos.cities, states_repo=repos.states)


def test_ingest_census_from_committed_file() -> None:
    repos = memory_repos()
    included = [c for c in default_cities().cities if c.census_geoid]
    out = ingest_census(repos, included, now=NOW)
    assert out.status == "ok"
    assert len(repos.states.list()) == 51
    assert all((repos.cities.get(c.slug) or c).population for c in included)  # type: ignore[union-attr]
    fresh = repos.freshness.latest("census_pep", None)
    assert fresh is not None
    assert fresh.last_occurrence_date == dt.date(2025, 7, 1)


@respx.mock
def test_cli_refresh_downloads_latin1_and_writes_file(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import gta6fx.config.registry as registry

    (tmp_path / "pipeline/src/gta6fx/config").mkdir(parents=True)
    (tmp_path / "contracts").mkdir()
    lines = PEP_TEXT.splitlines()
    header = lines[0].split(",")
    extra = []
    for _, (fips, name) in STATES.items():
        if fips in {"06", "11", "17", "24", "35"}:
            continue  # already in the trimmed fixture
        row = dict.fromkeys(header, "0")
        row.update(SUMLEV="040", STATE=fips, NAME=name, STNAME=name, POPESTIMATE2025="500000")
        extra.append(",".join(row[h] for h in header))
    body = "\n".join([lines[0], *extra, *lines[1:]]).replace("Chicago city", "Chicagoñ city")
    respx.get(PEP_URL).mock(return_value=httpx.Response(200, content=body.encode("latin-1")))
    only_chicago = registry.CitiesConfig(
        version=1, cities=(ingest_city("chicago", census_geoid="1714000", fips="17"),)
    )
    monkeypatch.setattr(registry, "default_cities", lambda: only_chicago)

    result = CliRunner().invoke(app, ["ingest", "census", "--refresh", "--root", str(tmp_path)])
    assert result.exit_code == 0, result.output
    written = (tmp_path / "pipeline/src/gta6fx/config/population.csv").read_text(encoding="utf-8")
    rows = parse_population_csv(written)
    assert len([r for r in rows if r.kind == "state"]) == 51
    (chicago,) = [r for r in rows if r.kind == "city"]
    assert chicago.name == "Chicagoñ city"  # Latin-1 decoded correctly
    assert chicago.population == 2731585


def test_cli_show() -> None:
    result = CliRunner().invoke(app, ["ingest", "census"])
    assert result.exit_code == 0
    assert "chicago" in result.output
