"""`gta6fx cities verify`: apply the PRD §4.3 inclusion rules to every candidate city.

A city is included only if all of these hold (checked live, once per run, using
cheap server-side aggregates; no incident rows are downloaded):

1. occurrence_date - the configured date field is the occurrence date and the
   source returns a parseable latest value for it.
2. fresh - the latest occurrence date is <= ``max_staleness_days`` before as-of.
   (A source updated less than weekly cannot pass this.)
3. history - data reaches back to ``training_start``. Minimum dates are
   unreliable (placeholder 1900/1922 values exist), so this is checked by
   volume: the training-start month must hold at least ``history_ratio`` of the
   median monthly count of the last ``recent_months`` complete months.
4. offense_coverage - at least ``min_groups`` of the six base offense groups
   have mapped rows in the last ``coverage_days`` days.

``gtav_eligible`` uses the same volume test for ``gtav_start`` (2011-01).
Rules are never loosened silently: a city that fails any rule is excluded and
the report says why.
"""

import datetime as dt
import statistics
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, ConfigDict

from gta6fx.config.registry import BASE_GROUPS, CitiesConfig, CityConfig
from gta6fx.ingest.base import AdapterError, DatasetProbe
from gta6fx.ingest.http import HttpError
from gta6fx.transform.mapping import OffenseMapper

VERIFIED_FILE = Path("pipeline/src/gta6fx/config/cities.verified.yaml")
REPORT_FILE = Path("docs/city-verification.md")
TARGET_MIN, TARGET_MAX = 15, 25


@dataclass(frozen=True)
class VerifyRules:
    max_staleness_days: int = 10
    training_start: dt.date = dt.date(2021, 7, 1)
    gtav_start: dt.date = dt.date(2011, 1, 1)
    history_ratio: float = 0.25
    recent_months: int = 3
    min_groups: int = 4
    coverage_days: int = 365


@dataclass(frozen=True)
class Check:
    name: str
    passed: bool
    detail: str


@dataclass
class CityResult:
    slug: str
    name: str
    adapter: str
    status: str
    checks: list[Check] = field(default_factory=list)
    latest: dt.date | None = None
    history_ratio: float | None = None
    gtav_ratio: float | None = None
    gtav_threshold: float = VerifyRules.history_ratio
    groups: list[str] = field(default_factory=list)
    error: str | None = None
    notes: str | None = None

    @property
    def included(self) -> bool:
        return (
            self.status == "verified"
            and self.error is None
            and all(c.passed for c in self.checks)
            and len(self.checks) == 4
        )

    @property
    def gtav_eligible(self) -> bool:
        return self.included and (self.gtav_ratio or 0.0) >= self.gtav_threshold

    @property
    def reasons(self) -> list[str]:
        if self.status != "verified":
            return [f"{self.status}: {self.notes or 'no dataset configured'}"]
        if self.error:
            return [f"probe failed: {self.error}"]
        return [f"{c.name}: {c.detail}" for c in self.checks if not c.passed]


def month_span(first_day: dt.date) -> tuple[dt.date, dt.date]:
    start = first_day.replace(day=1)
    nxt = (start + dt.timedelta(days=32)).replace(day=1)
    return start, nxt - dt.timedelta(days=1)


def recent_complete_months(
    as_of: dt.date, n: int, settle_days: int = 14
) -> list[tuple[dt.date, dt.date]]:
    """The last ``n`` calendar months that ended at least ``settle_days`` before ``as_of``."""
    months: list[tuple[dt.date, dt.date]] = []
    cursor = as_of.replace(day=1)
    while len(months) < n:
        cursor = (cursor - dt.timedelta(days=1)).replace(day=1)
        start, end = month_span(cursor)
        if end <= as_of - dt.timedelta(days=settle_days):
            months.append((start, end))
    return months


def _ratio(probe: DatasetProbe, city: CityConfig, month_start: dt.date, baseline: float) -> float:
    start, end = month_span(month_start)
    n = probe.count(city, start, end)
    return n / baseline if baseline > 0 else 0.0


def verify_city(
    city: CityConfig, probe: DatasetProbe | None, as_of: dt.date, rules: VerifyRules
) -> CityResult:
    result = CityResult(
        slug=city.slug, name=city.name, adapter=city.adapter, status=city.status, notes=city.notes
    )
    if city.status != "verified" or probe is None:
        return result
    try:
        latest = probe.latest(city, as_of)
        result.latest = latest
        result.checks.append(
            Check(
                "occurrence_date",
                latest is not None,
                f"{city.date_field} -> {latest}" if latest else f"no parseable {city.date_field}",
            )
        )
        stale_days = None if latest is None else (as_of - latest).days
        max_days = rules.max_staleness_days
        result.checks.append(
            Check(
                "fresh",
                stale_days is not None and stale_days <= rules.max_staleness_days,
                f"latest occurrence {latest} ({stale_days} days old; max {max_days})"
                if latest
                else "no latest occurrence date",
            )
        )

        months = recent_complete_months(as_of, rules.recent_months)
        baseline = float(statistics.median(probe.count(city, s, e) for s, e in months))
        ratio = _ratio(probe, city, rules.training_start, baseline)
        result.history_ratio = round(ratio, 3)
        result.checks.append(
            Check(
                "history",
                ratio >= rules.history_ratio,
                f"{rules.training_start:%Y-%m} volume is {ratio:.0%} of recent monthly median "
                f"{baseline:.0f} (need >= {rules.history_ratio:.0%})",
            )
        )
        result.gtav_ratio = round(_ratio(probe, city, rules.gtav_start, baseline), 3)
        result.gtav_threshold = rules.history_ratio

        start = as_of - dt.timedelta(days=rules.coverage_days)
        counts = probe.offense_counts(city, start, as_of)
        mapper = OffenseMapper(city.offense_map)
        groups = sorted({g for raw, n in counts.items() if n > 0 and (g := mapper.map_value(raw))})
        result.groups = groups
        missing = [g for g in BASE_GROUPS if g not in groups]
        result.checks.append(
            Check(
                "offense_coverage",
                len(groups) >= rules.min_groups,
                f"{len(groups)} of 6 base groups mapped"
                + (f" (missing: {', '.join(missing)})" if missing else ""),
            )
        )
    except (HttpError, AdapterError) as exc:
        result.error = f"{type(exc).__name__}: {exc}"
    return result


def verify_all(
    cities: CitiesConfig,
    probe_for: Callable[[CityConfig], DatasetProbe | None],
    as_of: dt.date,
    rules: VerifyRules | None = None,
    *,
    only: Sequence[str] | None = None,
    on_result: Callable[[CityResult], None] | None = None,
) -> list[CityResult]:
    rules = rules or VerifyRules()
    out = []
    for city in cities.cities:
        if only and city.slug not in only:
            continue
        probe = probe_for(city) if city.status == "verified" else None
        res = verify_city(city, probe, as_of, rules)
        if on_result:
            on_result(res)
        out.append(res)
    return out


# --------------------------------------------------------------------------------------
# outputs
# --------------------------------------------------------------------------------------


class VerifiedCity(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    slug: str
    name: str
    adapter: str
    latest_occurrence: dt.date
    history_ratio: float
    groups: list[str]
    gtav_eligible: bool


class ExcludedCity(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    slug: str
    name: str
    reasons: list[str]


class VerifiedCities(BaseModel):
    """Schema of ``cities.verified.yaml`` (committed; read by ingest)."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    as_of: dt.date
    rules: dict[str, Any]
    included: list[VerifiedCity]
    excluded: list[ExcludedCity]

    @property
    def included_slugs(self) -> list[str]:
        return [c.slug for c in self.included]


def build_verified(
    results: Sequence[CityResult], as_of: dt.date, rules: VerifyRules
) -> VerifiedCities:
    included = [
        VerifiedCity(
            slug=r.slug,
            name=r.name,
            adapter=r.adapter,
            latest_occurrence=r.latest,  # type: ignore[arg-type]  # set when included
            history_ratio=r.history_ratio or 0.0,
            groups=r.groups,
            gtav_eligible=r.gtav_eligible,
        )
        for r in results
        if r.included
    ]
    excluded = [
        ExcludedCity(slug=r.slug, name=r.name, reasons=r.reasons) for r in results if not r.included
    ]
    return VerifiedCities(
        as_of=as_of,
        rules={
            k: (v.isoformat() if isinstance(v, dt.date) else v) for k, v in rules.__dict__.items()
        },
        included=included,
        excluded=excluded,
    )


def dump_verified(verified: VerifiedCities) -> str:
    header = (
        "# GENERATED by `gta6fx cities verify` - do not edit by hand.\n"
        "# Inclusion rules: PRD §4.3. Human-readable report: docs/city-verification.md\n"
    )
    body = yaml.safe_dump(verified.model_dump(mode="json"), sort_keys=False, allow_unicode=True)
    return header + body


def load_verified(path: Path) -> VerifiedCities:
    return VerifiedCities.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")))


def _rule_rows(rules: dict[str, Any]) -> list[tuple[str, str]]:
    return [
        ("Occurrence date", "date field is the occurrence date and returns a parseable value"),
        ("Freshness", f"latest occurrence <= {rules['max_staleness_days']} days before the check"),
        (
            "History",
            f"{rules['training_start'][:7]} monthly volume >= {rules['history_ratio']:.0%} of "
            f"the median of the last {rules['recent_months']} complete months",
        ),
        (
            "Offense coverage",
            f">= {rules['min_groups']} of 6 base groups mapped in the last "
            f"{rules['coverage_days']} days",
        ),
        ("GTA V eligible (flag)", f"{rules['gtav_start'][:7]} volume passes the history test"),
    ]


def render_report(results: Sequence[CityResult], verified: VerifiedCities) -> str:
    rules = verified.rules
    inc = [r for r in results if r.included]
    exc = [r for r in results if not r.included]
    lines = [
        "# City verification report",
        "",
        f"Generated by `gta6fx cities verify` on **{verified.as_of}** (live check of each portal).",
        "Inclusion rules are PRD §4.3; they were not loosened.",
        "",
        "| Rule | Threshold |",
        "|------|-----------|",
        *[f"| {name} | {text} |" for name, text in _rule_rows(rules)],
        "",
        f"**Included: {len(inc)} cities** (target {TARGET_MIN}-{TARGET_MAX}). "
        f"Excluded: {len(exc)}. GTA V eligible: {sum(r.gtav_eligible for r in inc)}.",
        "",
        "## Included",
        "",
        "| City | Adapter | Latest occurrence | History ratio | Groups mapped | GTA V |",
        "|------|---------|-------------------|---------------|---------------|-------|",
    ]
    for r in inc:
        lines.append(
            f"| {r.name} | {r.adapter} | {r.latest} | {r.history_ratio:.2f} | "
            f"{len(r.groups)}/6 | {'yes' if r.gtav_eligible else 'no'} |"
        )
    lines += ["", "## Excluded", "", "| City | Reasons |", "|------|---------|"]
    for r in exc:
        reasons = "<br>".join(x.replace("|", "\\|") for x in r.reasons)
        lines.append(f"| {r.name} | {reasons} |")
    if len(inc) < TARGET_MIN:
        misses = sorted(
            (r for r in exc if r.status == "verified" and not r.error),
            key=lambda r: sum(not c.passed for c in r.checks),
        )
        lines += ["", f"## Closest misses (fewer than {TARGET_MIN} cities included)", ""]
        lines += [f"- **{r.name}**: {'; '.join(r.reasons)}" for r in misses[:5]]
    lines += [
        "",
        "## Notes",
        "",
        "- Missing offense groups are omitted for that city, not filled (PRD §4.2).",
        "- Cities with yearly datasets (Kansas City, Washington DC) need the new year's "
        "dataset added to `cities.yaml` each January.",
        "",
    ]
    return "\n".join(lines)
