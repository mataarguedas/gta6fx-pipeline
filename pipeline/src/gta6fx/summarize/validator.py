"""Grounding validator for AI summaries (PRD §6). A summary is published only if it passes.

1. Every number in the summary appears in the input, after normalization: the true
   minus sign "\u2212" equals "-", thousands separators are dropped, and both sides are
   rounded to 1 decimal. A number written with an explicit sign must match in sign;
   an unsigned number may match either sign ("fell 1.2%" for -1.2). Dates in the input
   contribute their year, month, and day; "95" (the interval level) is always allowed;
   game names ("GTA 6") are not numbers.
2. No banned term (case-insensitive, word boundaries).
3. Verdict wording matches the computed verdict, and no other verdict's wording appears.
   Status units (pre_launch / collecting) must not use any verdict wording.
4. At most ``max_words`` words.
"""

import datetime as dt
import json
import re
from collections.abc import Iterator, Sequence
from dataclasses import dataclass

from gta6fx.summarize.units import SummaryUnit
from gta6fx_contracts import Verdict

MINUS = "\u2212"
ALWAYS_ALLOWED = frozenset({95.0})

_GAME_NAMES = re.compile(r"\b(?:GTA\s*(?:6|VI|V|5)|Grand Theft Auto\s+(?:VI|V))\b", re.IGNORECASE)
_NUMBER = re.compile(r"(?<![\w.])([+\-]?)(\d{1,3}(?:,\d{3})+|\d+)(\.\d+)?")
_ISO_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")

VERDICT_PATTERNS: dict[Verdict, re.Pattern[str]] = {
    Verdict.increase: re.compile(r"\bincreas(?:e|ed|es|ing)\b", re.IGNORECASE),
    Verdict.decrease: re.compile(r"\bdecreas(?:e|ed|es|ing)\b", re.IGNORECASE),
    Verdict.no_detectable_change: re.compile(
        r"\bno (?:statistically )?detectable change\b", re.IGNORECASE
    ),
    Verdict.insufficient_data: re.compile(
        r"\b(?:insufficient|not enough)(?: complete)? data\b", re.IGNORECASE
    ),
}


@dataclass(frozen=True)
class ValidationResult:
    errors: tuple[str, ...]

    @property
    def ok(self) -> bool:
        return not self.errors


def _norm(text: str) -> str:
    return text.replace(MINUS, "-").replace("\u2013", "-").replace("\u2014", " ")


def extract_numbers(text: str) -> list[tuple[str, float]]:
    """``(sign, value)`` pairs; sign is "+", "-", or "" (unsigned)."""
    text = _GAME_NAMES.sub(" ", _norm(text))
    out = []
    for m in _NUMBER.finditer(text):
        sign, whole, frac = m.group(1), m.group(2).replace(",", ""), m.group(3) or ""
        out.append((sign, round(float(whole + frac), 1)))
    return out


def _walk(obj: object) -> Iterator[float]:
    if isinstance(obj, bool) or obj is None:
        return
    if isinstance(obj, int | float):
        yield round(float(obj), 1)
    elif isinstance(obj, str):
        if _ISO_DATE.match(obj):
            d = dt.date.fromisoformat(obj)
            yield from (float(d.year), float(d.month), float(d.day))
        else:
            for sign, v in extract_numbers(obj):
                yield -v if sign == "-" else v
    elif isinstance(obj, dict):
        for v in obj.values():
            yield from _walk(v)
    elif isinstance(obj, list | tuple):
        for v in obj:
            yield from _walk(v)


def allowed_numbers(unit: SummaryUnit) -> frozenset[float]:
    return frozenset(_walk(json.loads(unit.canonical_json()))) | ALWAYS_ALLOWED


def _number_errors(text: str, allowed: frozenset[float]) -> list[str]:
    magnitudes = {abs(v) for v in allowed}
    errors = []
    for sign, value in extract_numbers(text):
        if sign == "-":
            ok = -value in allowed
        elif sign == "+":
            ok = value in allowed
        else:
            ok = value in magnitudes
        if not ok:
            errors.append(f"number not in input: {sign}{value:g}")
    return errors


def find_banned(text: str, banned_terms: Sequence[str]) -> list[str]:
    hits = []
    for term in banned_terms:
        if re.search(rf"\b{re.escape(term)}\b", _norm(text), re.IGNORECASE):
            hits.append(term)
    return hits


def _verdict_errors(text: str, verdict: Verdict | None) -> list[str]:
    errors = []
    if verdict is not None and not VERDICT_PATTERNS[verdict].search(text):
        errors.append(f"missing verdict wording for {verdict.value}")
    for other, pattern in VERDICT_PATTERNS.items():
        if other is not verdict and pattern.search(text):
            errors.append(f"wording for {other.value} contradicts the computed verdict")
    return errors


def word_count(text: str) -> int:
    return len(text.split())


def validate_summary(
    text: str, unit: SummaryUnit, *, banned_terms: Sequence[str], max_words: int = 60
) -> ValidationResult:
    errors: list[str] = []
    if not text.strip():
        errors.append("empty summary")
    errors += _number_errors(text, allowed_numbers(unit))
    errors += [f"banned term: {t}" for t in find_banned(text, banned_terms)]
    verdict = unit.verdict if unit.status.value == "estimating" else None
    errors += _verdict_errors(text, verdict)
    if word_count(text) > max_words:
        errors.append(f"too long: {word_count(text)} words > {max_words}")
    return ValidationResult(tuple(errors))
