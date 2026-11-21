"""Helpers shared by the models: granularity detection and design-matrix pruning."""

from typing import Literal

import numpy as np
import pandas as pd

Granularity = Literal["daily", "weekly"]


def infer_granularity(index: pd.DatetimeIndex) -> Granularity:
    """``daily`` for consecutive days, ``weekly`` for consecutive Monday weeks."""
    if len(index) < 2:
        raise ValueError("need at least two observations")
    step = pd.Series(index).diff().dropna().dt.days
    if (step == 1).all():
        return "daily"
    if (step == 7).all() and (index.day_of_week == 0).all():
        return "weekly"
    raise ValueError("index must be consecutive days or Monday weeks")


def independent_columns(x: pd.DataFrame, protect: tuple[str, ...] = ()) -> pd.DataFrame:
    """Greedily keep columns that add rank, ``protect`` columns first (they must all stay)."""
    order = [c for c in protect if c in x.columns] + [c for c in x.columns if c not in protect]
    kept: list[str] = []
    rank = 0
    for c in order:
        trial = int(np.linalg.matrix_rank(x[[*kept, c]].to_numpy(dtype=float)))
        if trial > rank:
            kept.append(c)
            rank = trial
        elif c in protect:
            raise ValueError(f"design term {c!r} is collinear with the others")
    return x[[c for c in x.columns if c in kept]]
