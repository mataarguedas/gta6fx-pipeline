"""Deterministic fallback summaries (PRD §6): built from the same numbers, always valid.

The site never shows an empty summary: when the AI path is disabled, over budget,
errors, or fails validation, these texts are published with ``source="template"``.
"""

import datetime as dt

from gta6fx.publish_text import signed
from gta6fx.summarize.units import GAME_LABEL, SummaryUnit
from gta6fx_contracts import AppStatus, Verdict

VERDICT_PHRASE = {
    Verdict.increase: "an estimated increase",
    Verdict.decrease: "an estimated decrease",
    Verdict.no_detectable_change: "no detectable change",
}


def fmt_date(d: dt.date) -> str:
    """``Dec 14, 2026`` (matches lib/format.ts on the site)."""
    return f"{d:%b} {d.day}, {d.year}"


def _subject(unit: SummaryUnit) -> str:
    if unit.kind == "city":
        return f"in {unit.area}"
    if unit.kind == "gtav":
        return f"across {unit.area} after the {GAME_LABEL[unit.game]} launch"
    return f"across {unit.area}"


def template_text(unit: SummaryUnit) -> str:
    """Neutral 1-3 sentence summary for any status x verdict."""
    through = f"Data through {fmt_date(unit.data_through)}."
    game = GAME_LABEL[unit.game]
    if unit.status is AppStatus.pre_launch:
        return (
            f"{game} launches on {fmt_date(unit.launch_date)}. Estimates appear after "
            f"{unit.min_days_required} complete days of post-launch data. {through}"
        )
    if unit.status is AppStatus.collecting:
        return (
            f"Collecting post-launch data: {unit.days_post_launch} of {unit.min_days_required} "
            f"complete days so far. Estimates appear after {unit.min_days_required} complete "
            f"days. {through}"
        )
    if not unit.has_estimate or unit.verdict is None:
        return (
            f"There is not enough complete data {_subject(unit)} to produce an estimate yet. "
            f"{through}"
        )
    assert unit.effect_pct is not None
    assert unit.ci_low is not None
    assert unit.ci_high is not None
    return (
        f"Reported crime {_subject(unit)} changed by an estimated {signed(unit.effect_pct)} "
        f"compared with the modeled counterfactual (95% interval {signed(unit.ci_low)} to "
        f"{signed(unit.ci_high)}): {VERDICT_PHRASE[unit.verdict]}. {through}"
    )
