"""Registry of data sources and their attribution (PRD §4.1, published as bundle.sources).

Attribution text follows each provider's stated citation guidance, checked live
on 2026-11-20. City portals are added per city by the bundle builder.
"""

from gta6fx_contracts import Source

RTCI = Source(
    name="Crime Index (formerly Real-Time Crime Index), AH Datalytics",
    url="https://crimeindex.org",
    attribution=(
        "AH Datalytics, Crime Index: Nationwide crime data & trends [Data set], "
        "https://crimeindex.org, national full-sample monthly counts, with data from the "
        "participating agencies and state UCR programs."
    ),
)

FBI_CDE = Source(
    name="FBI Crime Data Explorer",
    url="https://cde.ucr.cjis.gov",
    attribution=(
        "Federal Bureau of Investigation, Uniform Crime Reporting Program, Crime Data "
        "Explorer API (api.usa.gov/crime/fbi/cde). Used for annual sanity checks only."
    ),
)

CENSUS_PEP = Source(
    name="U.S. Census Bureau Population Estimates Program",
    url="https://www.census.gov/programs-surveys/popest.html",
    attribution=(
        "U.S. Census Bureau, Population Division, Vintage 2025 Population Estimates "
        "(city, county, and state totals)."
    ),
)

#: Keyed by a stable id used in configs and run metadata.
SOURCES: dict[str, Source] = {
    "rtci": RTCI,
    "fbi_cde": FBI_CDE,
    "census_pep": CENSUS_PEP,
}


def sources_for(ids: list[str]) -> list[Source]:
    """Sources in the order given; unknown ids raise ``KeyError``."""
    return [SOURCES[i] for i in ids]


GOOGLE_TRENDS = Source(
    name="Google Trends",
    url="https://trends.google.com/trends/?geo=US",
    attribution=(
        "Search interest by US state from Google Trends (trends.google.com), on Google's "
        "relative 0-100 scale. Used as the exposure index (PRD §4.5)."
    ),
)

CITY_PORTALS = Source(
    name="City open-data portals",
    url="https://www.opendatanetwork.com/",
    attribution=(
        "Police incident data from each included city's open-data portal, aggregated to "
        "daily counts by offense group. Per-city sources are listed below."
    ),
)

SOURCES.update({"google_trends": GOOGLE_TRENDS, "city_portals": CITY_PORTALS})
