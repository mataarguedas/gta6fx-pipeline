"""Game presets: the analysis is game-agnostic, parameterized by a ``GameConfig``.

- ``GTA6``: launch 2026-11-19, training from 2021-07-01, placebo years 2022-2025
  (PRD §3, §5.5). The pandemic indicator is on but constant (zero) over this window,
  so the models drop it.
- ``GTAV``: launch 2013-09-17, training from 2011-01-01, placebo years 2010-2012 where
  the data reach (in practice 2012, given the one-year placebo lead), pandemic indicator
  off. The GTA V analysis is historical: it is always ``estimating`` and stops at the
  longest evaluation window after launch, whatever today is (PRD §1.1 G4).

Evaluation windows are 4, 8, and 12 weeks; the headline uses the longest window
available, capped at 12 weeks (PRD §3).
"""

import datetime as dt

from pydantic import BaseModel, ConfigDict, Field, model_validator

from gta6fx.models.placebo import PlaceboConfig
from gta6fx.transform.calendar import CalendarConfig
from gta6fx_contracts import Game

__all__ = ["GAMES", "GTA6", "GTAV", "GameConfig", "game_config"]


class GameConfig(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    game: Game
    launch_date: dt.date
    training_start: dt.date
    windows_days: tuple[int, ...] = (28, 56, 84)
    placebo_years: tuple[int, ...]
    trends_pre_weeks: int = Field(default=8, ge=1)
    trends_post_max_weeks: int = Field(default=12, ge=1)
    include_pandemic: bool
    historical: bool  # fixed analysis window; status always "estimating"
    lag_buffer_days: int = Field(default=7, ge=0)

    @model_validator(mode="after")
    def _check(self) -> "GameConfig":
        if not self.training_start < self.launch_date:
            raise ValueError("training_start must be before launch_date")
        if not self.windows_days or list(self.windows_days) != sorted(set(self.windows_days)):
            raise ValueError("windows_days must be strictly increasing")
        return self

    @property
    def min_window_days(self) -> int:
        return self.windows_days[0]

    @property
    def max_window_days(self) -> int:
        return self.windows_days[-1]

    @property
    def max_end(self) -> dt.date:
        """Last day any estimate can use: launch + longest window - 1."""
        return self.launch_date + dt.timedelta(days=self.max_window_days - 1)

    def analysis_end(self, today: dt.date) -> dt.date:
        """Last usable day: the window cap, and (live games) today minus the lag buffer."""
        if self.historical:
            return self.max_end
        return min(self.max_end, today - dt.timedelta(days=self.lag_buffer_days + 1))

    def window_for(self, available_days: int) -> int:
        """Longest evaluation window that fits in ``available_days`` (0 if none does)."""
        fitting = [w for w in self.windows_days if w <= available_days]
        return fitting[-1] if fitting else 0

    def trends_windows(self) -> dict[str, tuple[dt.date, dt.date]]:
        """Google Trends windows (PRD §4.5): ``pre`` (anticipation) and the full ``post``."""
        pre_start = self.launch_date - dt.timedelta(weeks=self.trends_pre_weeks)
        post_end = self.launch_date + dt.timedelta(weeks=self.trends_post_max_weeks, days=-1)
        return {
            "pre": (pre_start, self.launch_date - dt.timedelta(days=1)),
            "post": (self.launch_date, post_end),
        }

    def calendar(self) -> CalendarConfig:
        return CalendarConfig(include_pandemic=self.include_pandemic)

    def placebo(self, **overrides: object) -> PlaceboConfig:
        return PlaceboConfig(calendar_years=self.placebo_years).model_copy(update=overrides)


GTA6 = GameConfig(
    game=Game.GTA6,
    launch_date=dt.date(2026, 11, 19),
    training_start=dt.date(2021, 7, 1),
    placebo_years=(2022, 2023, 2024, 2025),
    include_pandemic=True,
    historical=False,
)

GTAV = GameConfig(
    game=Game.GTAV,
    launch_date=dt.date(2013, 9, 17),
    training_start=dt.date(2011, 1, 1),
    placebo_years=(2010, 2011, 2012),
    include_pandemic=False,
    historical=True,
)

GAMES: dict[str, GameConfig] = {"GTA6": GTA6, "GTAV": GTAV}


def game_config(name: str) -> GameConfig:
    try:
        return GAMES[name.upper()]
    except KeyError as exc:
        raise KeyError(f"unknown game {name!r} (expected one of {', '.join(GAMES)})") from exc
