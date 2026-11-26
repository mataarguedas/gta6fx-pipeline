"""Every canonical fixture is valid, canonical, and covers the paths the UI must render."""

from collections import Counter
from pathlib import Path
from typing import Any

import jsonschema
import pytest
from contract_paths import (
    BUNDLE_FIXTURES,
    FIXTURES,
    MANIFEST_FIXTURES,
    SCHEMA_DIR,
    SERIES_FIXTURES,
    load,
)
from pydantic import BaseModel, RootModel

from gta6fx_contracts import (
    AppStatus,
    Game,
    Manifest,
    ResultsBundle,
    SeriesFile,
    Verdict,
)

ALL = (
    [(p, ResultsBundle, "results_bundle") for p in BUNDLE_FIXTURES]
    + [(p, SeriesFile, "series") for p in SERIES_FIXTURES]
    + [(p, Manifest, "manifest") for p in MANIFEST_FIXTURES]
)
IDS = [str(p.relative_to(FIXTURES)) for p, _, _ in ALL]


def test_expected_fixture_set_exists() -> None:
    names = {p.name for p in BUNDLE_FIXTURES}
    assert names == {
        "bundle.pre_launch.json",
        "bundle.collecting.json",
        "bundle.estimating.json",
        "gtav.bundle.json",
    }
    scopes = {p.parent.name for p in SERIES_FIXTURES}
    assert "national" in scopes
    assert len(scopes - {"national"}) >= 3


@pytest.mark.parametrize(("path", "model", "_schema"), ALL, ids=IDS)
def test_fixture_validates_and_round_trips(
    path: Path, model: type[BaseModel | RootModel[Any]], _schema: str
) -> None:
    raw = path.read_text(encoding="utf-8")
    parsed = model.model_validate_json(raw)
    # model -> JSON -> model is lossless
    again = model.model_validate_json(parsed.model_dump_json())
    assert again == parsed
    # fixtures are stored in canonical (serialized) form
    assert load(path) == parsed.model_dump(mode="json")


@pytest.mark.parametrize(("path", "_model", "schema"), ALL, ids=IDS)
def test_fixture_matches_committed_json_schema(path: Path, _model: object, schema: str) -> None:
    document = load(SCHEMA_DIR / f"{schema}.schema.json")
    jsonschema.Draft202012Validator(
        document, format_checker=jsonschema.Draft202012Validator.FORMAT_CHECKER
    ).validate(load(path))


@pytest.mark.parametrize(
    ("name", "status", "game"),
    [
        ("bundle.pre_launch.json", AppStatus.pre_launch, Game.GTA6),
        ("bundle.collecting.json", AppStatus.collecting, Game.GTA6),
        ("bundle.estimating.json", AppStatus.estimating, Game.GTA6),
        ("gtav.bundle.json", AppStatus.estimating, Game.GTAV),
    ],
)
def test_fixture_status_matches_name(name: str, status: AppStatus, game: Game) -> None:
    bundle = ResultsBundle.model_validate_json((FIXTURES / name).read_text())
    assert bundle.status is status
    assert bundle.game is game


def test_estimating_fixture_covers_every_ui_path() -> None:
    bundle = ResultsBundle.model_validate_json((FIXTURES / "bundle.estimating.json").read_text())
    assert bundle.headline is not None
    assert bundle.headline.verdict is Verdict.no_detectable_change

    overall = [c.overall for c in bundle.cities if c.overall is not None]
    verdicts = Counter(e.verdict for e in overall)
    assert set(verdicts) == set(Verdict), "need at least one city per verdict"
    assert any(e.methods_agree is False for e in overall), "need a methods-disagree city"
    assert any(c.stale for c in bundle.cities), "need a stale city"
    assert bundle.did is not None
    assert bundle.did.verdict is not Verdict.insufficient_data
    assert bundle.placebo is not None
    assert bundle.rtci.available


def test_fixtures_are_not_biased_toward_increases() -> None:
    """Neutral framing (CLAUDE.md §1.1): increases never outnumber decreases."""
    for path in BUNDLE_FIXTURES:
        bundle = ResultsBundle.model_validate_json(path.read_text())
        effects = [c.overall for c in bundle.cities if c.overall is not None]
        effects += [o.effect for c in bundle.cities for o in c.offenses]
        effects += [o.effect for o in bundle.offenses]
        counts = Counter(e.verdict for e in effects)
        assert counts[Verdict.increase] <= counts[Verdict.decrease], path.name
        if bundle.headline is not None:
            assert bundle.headline.verdict is Verdict.no_detectable_change, path.name


def test_every_estimate_has_interval_and_data_through() -> None:
    """CLAUDE.md §1.2: no bare point estimates anywhere."""
    for path in BUNDLE_FIXTURES:
        bundle = ResultsBundle.model_validate_json(path.read_text())
        effects = [c.overall for c in bundle.cities if c.overall is not None]
        effects += [o.effect for c in bundle.cities for o in c.offenses]
        effects += [o.effect for o in bundle.offenses]
        if bundle.headline is not None:
            effects.append(bundle.headline)
        for e in effects:
            if e.effect_pct is not None:
                assert e.ci_low is not None
                assert e.ci_high is not None
            assert e.data_through <= bundle.generated_at.date()


SERIES_BUNDLE = {
    "series": "bundle.estimating.json",
    "collecting": "bundle.collecting.json",
    "pre_launch": "bundle.pre_launch.json",
    "gtav": "gtav.bundle.json",
}


def test_series_fixtures_flag_post_and_lag_buffer() -> None:
    """Each series matches its bundle: post flags from the launch date, and the lag buffer
    is exactly the trailing days after the bundle's data_through (none for GTA V)."""
    assert len(SERIES_FIXTURES) >= 7
    for path in SERIES_FIXTURES:
        points = SeriesFile.model_validate_json(path.read_text()).root
        group = path.relative_to(FIXTURES).parts[0]
        bundle = ResultsBundle.model_validate_json((FIXTURES / SERIES_BUNDLE[group]).read_text())
        assert all(p.is_post == (p.date >= bundle.launch_date) for p in points), path
        assert all(p.is_lag_buffer == (p.date > bundle.data_through) for p in points), path
        lag = [p for p in points if p.is_lag_buffer]
        assert lag == points[len(points) - len(lag) :], f"{path}: lag buffer must be trailing"
        if group == "gtav":
            assert not lag, path
            assert points[-1].date == bundle.data_through, path
        else:
            assert lag, path
            assert points[-1].date == bundle.generated_at.date(), path
        if group == "pre_launch":
            assert not any(p.is_post for p in points), path


BANNED_TERMS = ("caused", "causes", "proves", "because of gta", "gta 6 is making")


def test_fixture_text_respects_copy_guardrails() -> None:
    """CLAUDE.md §1.1: banned causal language never appears in fixture text."""
    for path in [*BUNDLE_FIXTURES, *MANIFEST_FIXTURES]:
        text = path.read_text(encoding="utf-8").lower()
        for term in BANNED_TERMS:
            assert term not in text, f"{path.name} contains banned term {term!r}"
