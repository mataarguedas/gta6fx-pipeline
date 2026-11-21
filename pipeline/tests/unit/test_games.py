"""GameConfig presets (PRD §1.1 G4, §3, §5.5)."""

import datetime as dt

import pytest

from gta6fx.config.games import GAMES, GTA6, GTAV, GameConfig, game_config
from gta6fx.ingest.trends import GAMES as TRENDS_GAMES
from gta6fx.ingest.trends import plan_windows
from gta6fx.models.placebo import placebo_dates
from gta6fx_contracts import Game


def test_presets() -> None:
    assert (GTA6.game, GTA6.launch_date, GTA6.training_start) == (
        Game.GTA6, dt.date(2026, 11, 19), dt.date(2021, 7, 1)
    )  # fmt: skip
    assert (GTAV.game, GTAV.launch_date, GTAV.training_start) == (
        Game.GTAV, dt.date(2013, 9, 17), dt.date(2011, 1, 1)
    )  # fmt: skip
    assert GTA6.placebo_years == (2022, 2023, 2024, 2025)
    assert GTAV.placebo_years == (2010, 2011, 2012)
    assert GTA6.windows_days == GTAV.windows_days == (28, 56, 84)
    assert not GTAV.include_pandemic
    assert GTAV.historical
    assert not GTA6.historical
    assert set(GAMES) == {"GTA6", "GTAV"}
    assert game_config("gtav") is GTAV
    with pytest.raises(KeyError, match="unknown game"):
        game_config("GTA4")


def test_launch_dates_match_the_trends_presets() -> None:
    for name, cfg in GAMES.items():
        assert TRENDS_GAMES[name].launch == cfg.launch_date


def test_gtav_window_is_fixed_and_historical() -> None:
    assert GTAV.max_end == dt.date(2013, 12, 9)  # launch + 84 days - 1
    for today in (dt.date(2013, 10, 1), dt.date(2026, 11, 21), dt.date(2040, 1, 1)):
        assert GTAV.analysis_end(today) == dt.date(2013, 12, 9)


def test_gta6_analysis_end_applies_lag_buffer_and_cap() -> None:
    assert GTA6.analysis_end(dt.date(2026, 12, 30)) == dt.date(2026, 12, 22)  # 7-day buffer
    assert GTA6.analysis_end(dt.date(2027, 6, 1)) == dt.date(2027, 2, 10)  # 12-week cap


@pytest.mark.parametrize(
    ("available", "window"), [(0, 0), (27, 0), (28, 28), (55, 28), (56, 56), (84, 84), (200, 84)]
)
def test_window_for(available: int, window: int) -> None:
    assert GTA6.window_for(available) == window


def test_trends_windows_match_ingest_plan() -> None:
    for name, cfg in GAMES.items():
        ours = cfg.trends_windows()
        plan = {p.window: p for p in plan_windows(TRENDS_GAMES[name], dt.date(2030, 1, 1))}
        assert ours["pre"] == (plan["pre"].start, plan["pre"].end)
        assert ours["post"] == (plan["post"].start, plan["post"].end)
    assert GTAV.trends_windows()["pre"] == (dt.date(2013, 7, 23), dt.date(2013, 9, 16))


def test_gtav_placebo_dates() -> None:
    dates = placebo_dates(GTAV.launch_date, GTAV.training_start, 84, GTAV.placebo())
    calendar = [d.date for d in dates if d.kind == "calendar"]
    # 2010 predates the data; 2011-09-17 has < 365 days of lead
    assert calendar == [dt.date(2012, 9, 17)]
    assert len(dates) == 21
    for d in dates:
        assert (d.date - GTAV.training_start).days >= 365
        assert (GTAV.launch_date - (d.date + dt.timedelta(days=83))).days > 60


def test_gta6_placebo_dates() -> None:
    dates = placebo_dates(GTA6.launch_date, GTA6.training_start, 84, GTA6.placebo())
    assert [d.date.year for d in dates if d.kind == "calendar"] == [2022, 2023, 2024, 2025]
    assert len(dates) == 24


def test_calendar_and_placebo_overrides() -> None:
    assert GTAV.calendar().include_pandemic is False
    assert GTA6.calendar().include_pandemic is True
    p = GTAV.placebo(n_random=3, seed=9)
    assert (p.calendar_years, p.n_random, p.seed) == ((2010, 2011, 2012), 3, 9)


def test_invalid_config() -> None:
    with pytest.raises(ValueError, match="training_start"):
        GameConfig.model_validate({**GTA6.model_dump(), "training_start": dt.date(2027, 1, 1)})
    with pytest.raises(ValueError, match="windows_days"):
        GameConfig.model_validate({**GTA6.model_dump(), "windows_days": (56, 28)})
