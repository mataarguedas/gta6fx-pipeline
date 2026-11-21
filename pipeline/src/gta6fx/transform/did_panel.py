"""Load the Model C panel from the repositories (PRD §5.4, §4.5).

Kept out of ``models/`` so the model stays a pure function: this module reads
``daily_counts`` for the included cities, takes each city's state from the city
registry, and z-scores the stored post-window Google Trends interest across states
(``ingest.trends.exposure_z``). Cities whose state has null exposure are excluded by
``build_panel``; they are never imputed as 0.
"""

import datetime as dt

from gta6fx.db.repositories import Repositories
from gta6fx.ingest.trends import exposure_z
from gta6fx.models.did import Panel, PanelGranularity, build_panel


def state_exposure(repos: Repositories, game: str) -> dict[str, float | None]:
    """Post-window exposure z-score per state (``None`` where Trends has no value)."""
    values = {r.state: r.interest for r in repos.trends.get(game, "post")}
    return exposure_z(values)


def load_did_panel(
    repos: Repositories,
    game: str,
    offense_group: str,
    start: dt.date,
    end: dt.date,
    granularity: PanelGranularity = "weekly",
    *,
    exclude: frozenset[str] = frozenset(),
    only: frozenset[str] | None = None,
) -> Panel:
    """Panel for one offense group over ``start..end`` (pass the lag-buffer-trimmed end).

    ``exclude`` drops cities by slug (for example stale ones, PRD §7.4); ``only`` keeps
    just these slugs (for example the GTA V-eligible cities)."""
    cities = [
        c
        for c in repos.cities.list(included_only=True)
        if c.slug not in exclude and (only is None or c.slug in only)
    ]
    city_states = {c.slug: c.state for c in cities}
    rows = repos.daily_counts.panel(offense_group, start, end, sorted(city_states))
    return build_panel(rows, city_states, state_exposure(repos, game), granularity)
