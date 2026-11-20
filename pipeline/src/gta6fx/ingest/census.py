"""Census PEP population for cities and states (PRD §4.1).

The PEP API is awkward for this (vintage-specific endpoints, separate geography
levels), so populations live in a small committed CSV,
``config/population.csv``, built once from the PEP "sub-county totals" file,
which carries state (SUMLEV 040), county (050) and place (162) rows in one
download. Verified live on 2026-11-20: vintage 2025 at
``datasets/2020-2025/cities/totals/sub-est2025.csv`` (Latin-1 encoded).

Each city maps to a Census GEOID in cities.yaml (``census_geoid``): a 7-digit
place, or a 5-digit county for county police departments (Montgomery County, MD).
"""

import csv
import io
import re
from collections.abc import Iterable
from dataclasses import dataclass, replace
from importlib import resources
from pathlib import Path
from typing import Literal

from gta6fx.config.registry import CityConfig
from gta6fx.db.records import StateRecord
from gta6fx.db.repositories import CitiesRepo, StatesRepo

PEP_URL = (
    "https://www2.census.gov/programs-surveys/popest/datasets/2020-2025/cities/totals/"
    "sub-est2025.csv"
)
POPULATION_FILE = Path("pipeline/src/gta6fx/config/population.csv")

#: USPS abbreviation -> (state FIPS, name). The 50 states + DC.
STATES: dict[str, tuple[str, str]] = {
    "AL": ("01", "Alabama"), "AK": ("02", "Alaska"), "AZ": ("04", "Arizona"),
    "AR": ("05", "Arkansas"), "CA": ("06", "California"), "CO": ("08", "Colorado"),
    "CT": ("09", "Connecticut"), "DE": ("10", "Delaware"),
    "DC": ("11", "District of Columbia"), "FL": ("12", "Florida"), "GA": ("13", "Georgia"),
    "HI": ("15", "Hawaii"), "ID": ("16", "Idaho"), "IL": ("17", "Illinois"),
    "IN": ("18", "Indiana"), "IA": ("19", "Iowa"), "KS": ("20", "Kansas"),
    "KY": ("21", "Kentucky"), "LA": ("22", "Louisiana"), "ME": ("23", "Maine"),
    "MD": ("24", "Maryland"), "MA": ("25", "Massachusetts"), "MI": ("26", "Michigan"),
    "MN": ("27", "Minnesota"), "MS": ("28", "Mississippi"), "MO": ("29", "Missouri"),
    "MT": ("30", "Montana"), "NE": ("31", "Nebraska"), "NV": ("32", "Nevada"),
    "NH": ("33", "New Hampshire"), "NJ": ("34", "New Jersey"), "NM": ("35", "New Mexico"),
    "NY": ("36", "New York"), "NC": ("37", "North Carolina"), "ND": ("38", "North Dakota"),
    "OH": ("39", "Ohio"), "OK": ("40", "Oklahoma"), "OR": ("41", "Oregon"),
    "PA": ("42", "Pennsylvania"), "RI": ("44", "Rhode Island"), "SC": ("45", "South Carolina"),
    "SD": ("46", "South Dakota"), "TN": ("47", "Tennessee"), "TX": ("48", "Texas"),
    "UT": ("49", "Utah"), "VT": ("50", "Vermont"), "VA": ("51", "Virginia"),
    "WA": ("53", "Washington"), "WV": ("54", "West Virginia"), "WI": ("55", "Wisconsin"),
    "WY": ("56", "Wyoming"),
}  # fmt: skip
_ABBR_BY_FIPS = {fips: abbr for abbr, (fips, _) in STATES.items()}

Kind = Literal["state", "city"]
CSV_FIELDS = ("kind", "key", "name", "geoid", "year", "population")


class CensusError(RuntimeError):
    """PEP file or population CSV did not have the expected shape."""


@dataclass(frozen=True)
class PepTables:
    year: int
    states: dict[str, tuple[str, int]]  # state fips -> (name, population)
    places: dict[str, tuple[str, int]]  # 7-digit GEOID -> (name, population)
    counties: dict[str, tuple[str, int]]  # 5-digit GEOID -> (name, population)


def parse_pep(csv_text: str, year: int | None = None) -> PepTables:
    """Parse a PEP sub-county totals CSV; ``year`` defaults to the latest estimate."""
    reader = csv.DictReader(io.StringIO(csv_text))
    fields = reader.fieldnames or []
    years = sorted(int(m[1]) for f in fields if (m := re.fullmatch(r"POPESTIMATE(\d{4})", f)))
    if not years:
        raise CensusError("PEP file has no POPESTIMATEyyyy columns")
    year = year or years[-1]
    col = f"POPESTIMATE{year}"
    if col not in fields:
        raise CensusError(f"PEP file has no {col} column")
    for needed in ("SUMLEV", "STATE", "COUNTY", "PLACE", "NAME"):
        if needed not in fields:
            raise CensusError(f"PEP file is missing column {needed}")

    states: dict[str, tuple[str, int]] = {}
    places: dict[str, tuple[str, int]] = {}
    counties: dict[str, tuple[str, int]] = {}
    for row in reader:
        try:
            pop = int(row[col])
        except (TypeError, ValueError):
            continue
        level, st = row["SUMLEV"], row["STATE"]
        if level == "040":
            states[st] = (row["NAME"], pop)
        elif level == "050":
            counties[st + row["COUNTY"]] = (row["NAME"], pop)
        elif level == "162":
            places[st + row["PLACE"]] = (row["NAME"], pop)
    return PepTables(year=year, states=states, places=places, counties=counties)


@dataclass(frozen=True)
class PopulationRow:
    kind: Kind
    key: str  # state abbr or city slug
    name: str
    geoid: str
    year: int
    population: int


def build_population_rows(pep: PepTables, cities: Iterable[CityConfig]) -> list[PopulationRow]:
    """States (all 50 + DC) + every city with a ``census_geoid``. Missing geoids raise."""
    rows: list[PopulationRow] = []
    for abbr, (fips, _) in sorted(STATES.items()):
        if fips not in pep.states:
            raise CensusError(f"PEP file has no state row for {abbr} ({fips})")
        name, pop = pep.states[fips]
        rows.append(PopulationRow("state", abbr, name, fips, pep.year, pop))
    for city in sorted(cities, key=lambda c: c.slug):
        if city.census_geoid is None:
            continue
        table = pep.counties if len(city.census_geoid) == 5 else pep.places
        if city.census_geoid not in table:
            raise CensusError(f"{city.slug}: GEOID {city.census_geoid} not in the PEP file")
        name, pop = table[city.census_geoid]
        rows.append(PopulationRow("city", city.slug, name, city.census_geoid, pep.year, pop))
    return rows


def dump_population_csv(rows: Iterable[PopulationRow]) -> str:
    buf = io.StringIO()
    buf.write("# GENERATED from Census PEP by `gta6fx ingest census --refresh`. Do not edit.\n")
    writer = csv.writer(buf, lineterminator="\n")
    writer.writerow(CSV_FIELDS)
    for r in rows:
        writer.writerow([r.kind, r.key, r.name, r.geoid, r.year, r.population])
    return buf.getvalue()


def parse_population_csv(text: str) -> list[PopulationRow]:
    lines = [ln for ln in text.splitlines() if ln and not ln.startswith("#")]
    reader = csv.DictReader(lines)
    if tuple(reader.fieldnames or ()) != CSV_FIELDS:
        raise CensusError(f"population CSV header must be {','.join(CSV_FIELDS)}")
    out: list[PopulationRow] = []
    for row in reader:
        kind = row["kind"]
        if kind not in ("state", "city"):
            raise CensusError(f"bad kind {kind!r} in population CSV")
        try:
            year, pop = int(row["year"]), int(row["population"])
        except ValueError as exc:
            raise CensusError(f"bad number in population CSV row {row}") from exc
        if pop <= 0:
            raise CensusError(f"population must be positive: {row}")
        out.append(PopulationRow(kind, row["key"], row["name"], row["geoid"], year, pop))  # type: ignore[arg-type]
    return out


def load_population(path: Path | None = None) -> list[PopulationRow]:
    if path is not None:
        return parse_population_csv(path.read_text(encoding="utf-8"))
    text = resources.files("gta6fx.config").joinpath("population.csv").read_text(encoding="utf-8")
    return parse_population_csv(text)


@dataclass(frozen=True)
class ApplyResult:
    states: int
    cities: int
    missing_cities: list[str]


def apply_population(
    rows: Iterable[PopulationRow],
    *,
    cities: Iterable[CityConfig],
    cities_repo: CitiesRepo,
    states_repo: StatesRepo,
) -> ApplyResult:
    """Upsert all states and set ``population`` on every configured city that has one."""
    from gta6fx.ingest.city_ingest import ensure_city_row

    rows = list(rows)
    for r in rows:
        if r.kind == "state" and (r.key not in STATES or r.geoid != STATES[r.key][0]):
            raise CensusError(f"state row {r.key} does not match a known state FIPS code")
    state_rows = [
        StateRecord(
            abbr=r.key,
            fips=STATES[r.key][0],
            name=STATES[r.key][1],
            population=r.population,
            population_year=r.year,
        )
        for r in rows
        if r.kind == "state"
    ]
    states_repo.upsert(state_rows)

    pops = {r.key: r.population for r in rows if r.kind == "city"}
    n, missing = 0, []
    for city in cities:
        if city.slug not in pops:
            if city.census_geoid is not None:
                missing.append(city.slug)
            continue
        ensure_city_row(cities_repo, city, included=False)
        existing = cities_repo.get(city.slug)
        assert existing is not None
        if existing.population != pops[city.slug]:
            cities_repo.upsert([replace(existing, population=pops[city.slug])])
        n += 1
    return ApplyResult(states=len(state_rows), cities=n, missing_cities=sorted(missing))


def state_abbr_for_fips(fips: str) -> str:
    return _ABBR_BY_FIPS[fips]
