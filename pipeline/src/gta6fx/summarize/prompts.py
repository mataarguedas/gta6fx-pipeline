"""Versioned prompt templates for AI summaries (PRD §6, §5.8).

Bump ``PROMPT_VERSION`` whenever any text here changes: it is part of the cache key,
so every summary is regenerated with the new prompt on the next run.
"""

from gta6fx.summarize.templates import VERDICT_PHRASE
from gta6fx.summarize.units import GAME_LABEL, SummaryUnit
from gta6fx_contracts import Verdict

PROMPT_VERSION = "2026-11-21.1"

SYSTEM_PROMPT = """\
You write short, neutral, plain-English summaries of statistical estimates for a public \
website that measures whether reported crime in US cities changed after a video game \
launch, compared with a modeled counterfactual. The change can be up, down, or not \
detectable; do not assume a direction.

Rules:
- Use only numbers that appear in the input JSON. Do not compute, convert, or round new \
numbers. Write percentages with one decimal and a sign, e.g. "+1.5%" or "-3.8%".
- Always state the 95% interval next to the estimate.
- Always state the data-through date, e.g. "Data through Dec 14, 2026."
- Use the exact verdict phrase given in the instructions, and no wording that suggests a \
different verdict.
- Say "estimated change", "associated with", "no detectable change". Never say "caused", \
"causes", "cause", "proves", "proof", "because of", or that the game makes people commit \
crimes. Do not speculate about reasons or behavior.
- 1 to 3 sentences, at most 50 words.
- Respond with JSON: {"summary": "<text>"}.
"""

RESPONSE_SCHEMA: dict[str, object] = {
    "type": "object",
    "properties": {"summary": {"type": "string"}},
    "required": ["summary"],
    "additionalProperties": False,
}

_KIND_TEXT = {
    "headline": "the national headline: reported crime pooled across {area}",
    "city": "one city: reported crime in {area}",
    "gtav": "the historical analog: reported crime pooled across {area} after {game} (2013)",
}

_VERDICT_INSTRUCTION = {
    **{v: f'The verdict is "{p}"; use that phrase.' for v, p in VERDICT_PHRASE.items()},
    Verdict.insufficient_data: (
        'The verdict is "not enough data": say there is not enough complete data for an '
        "estimate yet, and give no effect numbers."
    ),
}


def user_prompt(unit: SummaryUnit) -> str:
    what = _KIND_TEXT[unit.kind].format(area=unit.area, game=GAME_LABEL[unit.game])
    if unit.status.value == "pre_launch":
        task = (
            "The game has not launched yet. Say when it launches and that estimates appear "
            "after min_days_required complete days. Use no verdict words (increase, "
            "decrease, no detectable change)."
        )
    elif unit.status.value == "collecting":
        task = (
            "Post-launch data are still being collected. Say how many of the "
            "min_days_required days are complete and that estimates appear afterwards. "
            "Give no estimate and no verdict words (increase, decrease, no detectable change)."
        )
    else:
        assert unit.verdict is not None
        task = "Summarize the estimate. " + _VERDICT_INSTRUCTION[unit.verdict]
    return (
        f"Summarize {what}. {task}\n"
        "Field notes: effect_pct, ci_low, ci_high are percent changes vs the counterfactual "
        "(95% interval); q_value and placebo_p are significance checks (you may omit them); "
        "methods_agree says whether two models agree.\n"
        f"Input JSON:\n{unit.canonical_json()}"
    )
