"""Prompt 15: grounded, cached, budget-capped summaries. No network: the SDK is mocked."""

import datetime as dt
import re
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from gta6fx.db.memory import InMemoryAiSummaryRepo, InMemoryAiUsageRepo
from gta6fx.db.records import AiUsageRecord, ResultRecord
from gta6fx.summarize import (
    PROMPT_VERSION,
    LlmError,
    LlmReply,
    OpenAIClient,
    SummaryService,
    SummaryUnit,
    build_service,
    cache_key,
    load_summary_config,
    template_text,
    units_from_results,
    validate_summary,
)
from gta6fx.summarize.config import ModelPrice, default_summary_config
from gta6fx.summarize.prompts import SYSTEM_PROMPT, user_prompt
from gta6fx.summarize.validator import extract_numbers
from gta6fx_contracts import AppStatus, Effect, Game, SummarySource, Verdict

NOW = dt.datetime(2026, 12, 22, 9, 0, tzinfo=dt.UTC)
CFG = default_summary_config()
REPO_ROOT = Path(__file__).resolve().parents[3]


def effect(pct: float, low: float, high: float, verdict: Verdict, **kw: Any) -> Effect:
    base: dict[str, Any] = {
        "effect_pct": pct, "ci_low": low, "ci_high": high, "verdict": verdict,
        "placebo_p": 0.41, "q_value": 0.62, "methods_agree": True, "window_days": 26,
        "data_through": dt.date(2026, 12, 14),
    }  # fmt: skip
    base.update(kw)
    return Effect.model_validate(base)


def unit(
    verdict: Verdict = Verdict.no_detectable_change,
    pct: float = -1.2,
    low: float = -3.8,
    high: float = 1.5,
    kind: str = "headline",
) -> SummaryUnit:
    if verdict is Verdict.insufficient_data:
        e = Effect(
            effect_pct=None, ci_low=None, ci_high=None, verdict=verdict, placebo_p=None,
            q_value=None, methods_agree=None, window_days=0, data_through=dt.date(2026, 12, 14),
        )  # fmt: skip
    else:
        sig = (
            {"placebo_p": 0.01, "q_value": 0.02}
            if verdict in (Verdict.increase, Verdict.decrease)
            else {}
        )
        e = effect(pct, low, high, verdict, **sig)
    area = "Chicago" if kind == "city" else "21 US cities"
    return SummaryUnit.from_effect(
        kind, Game.GTA6, area, 1 if kind == "city" else 21, e,  # type: ignore[arg-type]
        launch_date=dt.date(2026, 11, 19), days_post_launch=33, min_days_required=28,
    )  # fmt: skip


def status_unit(status: AppStatus, days: int = 0, game: Game = Game.GTA6) -> SummaryUnit:
    return SummaryUnit(
        kind="headline", game=game, status=status, area="21 US cities", n_cities=21,
        launch_date=dt.date(2026, 11, 19), data_through=dt.date(2026, 12, 1),
        days_post_launch=days, min_days_required=28,
    )  # fmt: skip


GOOD_NDC = (
    "Reported crime across 21 US cities changed by an estimated \u22121.2% compared with the "
    "modeled counterfactual (95% interval \u22123.8% to +1.5%): no detectable change. "
    "Data through Dec 14, 2026."
)


class FakeLLM:
    def __init__(self, text: str = GOOD_NDC, *, model: str = "gpt-5-nano",
                 fail: Exception | None = None) -> None:  # fmt: skip
        self._model = model
        self.text = text
        self.fail = fail
        self.calls: list[tuple[str, str]] = []

    @property
    def model(self) -> str:
        return self._model

    def complete(self, system: str, user: str) -> LlmReply:
        self.calls.append((system, user))
        if self.fail is not None:
            raise self.fail
        return LlmReply(text=self.text, tokens_in=900, tokens_out=120)


def service(llm: FakeLLM | None, **kw: Any) -> SummaryService:
    return SummaryService(
        summaries=kw.pop("summaries", InMemoryAiSummaryRepo()),
        usage=kw.pop("usage", InMemoryAiUsageRepo()),
        llm=llm, budget_usd=kw.pop("budget_usd", 0.50), clock=lambda: NOW, **kw,
    )  # fmt: skip


# --------------------------------------------------------------------------------------
# validator
# --------------------------------------------------------------------------------------


def validate(text: str, u: SummaryUnit) -> list[str]:
    return list(validate_summary(text, u, banned_terms=CFG.banned_terms).errors)


def test_validator_accepts_correct_summary() -> None:
    assert validate(GOOD_NDC, unit()) == []


def test_validator_accepts_ascii_minus_and_unsigned_magnitude() -> None:
    text = (
        "Reported crime across 21 US cities shows no detectable change: an estimated -1.2% "
        "(95% interval 3.8% lower to 1.5% higher). Data through Dec 14, 2026."
    )
    assert validate(text, unit()) == []


def test_validator_rejects_invented_number() -> None:
    errs = validate(GOOD_NDC.replace("\u22121.2%", "\u22122.4%"), unit())
    assert any("number not in input: -2.4" in e for e in errs)


def test_validator_rejects_wrong_sign() -> None:
    errs = validate(GOOD_NDC.replace("\u22121.2%", "+1.2%"), unit())
    assert any("+1.2" in e for e in errs)


def test_validator_rounds_to_one_decimal() -> None:
    assert extract_numbers("\u22121.23% and 2,664,452 people") == [("-", 1.2), ("", 2664452.0)]
    assert validate(GOOD_NDC.replace("\u22121.2%", "\u22121.24%"), unit()) == []


def test_validator_ignores_game_name_digits() -> None:
    text = GOOD_NDC.replace("Reported crime", "Since GTA 6 launched, reported crime")
    assert validate(text, unit()) == []


@pytest.mark.parametrize("term", ["caused", "proves", "because of GTA", "GTA 6 is making"])
def test_validator_rejects_banned_terms(term: str) -> None:
    errs = validate(GOOD_NDC + f" The launch {term} it.", unit())
    assert any("banned term" in e for e in errs)


def test_banned_terms_respect_word_boundaries() -> None:
    assert validate(GOOD_NDC.replace("Data through", "Because data run through"), unit()) == []


@pytest.mark.parametrize(
    ("verdict", "text"),
    [
        (Verdict.no_detectable_change, GOOD_NDC.replace("no detectable change", "a decrease")),
        (Verdict.increase, GOOD_NDC.replace("no detectable change", "a decrease")),
        (Verdict.decrease, GOOD_NDC),  # says "no detectable change" for a decrease
        (Verdict.no_detectable_change, GOOD_NDC + " Crime increased."),
    ],
)
def test_validator_rejects_verdict_mismatch(verdict: Verdict, text: str) -> None:
    errs = validate(text, unit(verdict, -1.2, -3.8, -0.5) if verdict is Verdict.decrease
                    else unit(verdict, 2.0, 0.5, 3.5) if verdict is Verdict.increase
                    else unit())  # fmt: skip
    assert any("verdict" in e for e in errs)


def test_validator_rejects_verdict_words_before_estimating() -> None:
    u = status_unit(AppStatus.collecting, days=9)
    errs = validate(
        "Collecting data: 9 of 28 days. No detectable change. Data through Dec 1, 2026.", u
    )
    assert any("contradicts" in e for e in errs)


def test_validator_rejects_over_60_words() -> None:
    errs = validate(GOOD_NDC + " More words here" * 15, unit())
    assert any("too long" in e for e in errs)


def test_validator_rejects_empty() -> None:
    assert "empty summary" in validate("  ", unit())


# --------------------------------------------------------------------------------------
# templates
# --------------------------------------------------------------------------------------

ALL_TEMPLATE_UNITS = [
    status_unit(AppStatus.pre_launch),
    status_unit(AppStatus.collecting, days=9),
    unit(Verdict.no_detectable_change),
    unit(Verdict.increase, 4.2, 1.1, 7.4),
    unit(Verdict.decrease, -5.5, -9.0, -2.0),
    unit(Verdict.insufficient_data),
    unit(Verdict.no_detectable_change, kind="city"),
    unit(Verdict.increase, 4.2, 1.1, 7.4, kind="city"),
    unit(Verdict.decrease, -5.5, -9.0, -2.0, kind="city"),
    unit(Verdict.insufficient_data, kind="city"),
    unit(Verdict.no_detectable_change, kind="gtav").model_copy(update={"game": Game.GTAV}),
]


@pytest.mark.parametrize("u", ALL_TEMPLATE_UNITS, ids=lambda u: f"{u.kind}-{u.status}-{u.verdict}")
def test_templates_cover_every_status_and_verdict_and_pass_validator(u: SummaryUnit) -> None:
    text = template_text(u)
    assert text
    assert validate(text, u) == []


def test_template_matches_fixture_wording() -> None:
    assert template_text(unit()) == GOOD_NDC


def test_template_never_shows_bare_estimate() -> None:
    for u in ALL_TEMPLATE_UNITS:
        text = template_text(u)
        assert "Data through" in text
        if u.has_estimate:
            assert "95% interval" in text


# --------------------------------------------------------------------------------------
# service: cache, budget, fallbacks
# --------------------------------------------------------------------------------------


def test_ai_summary_is_returned_and_cached() -> None:
    llm = FakeLLM()
    svc = service(llm)
    s = svc.summarize(unit())
    assert (s.source, s.text) == (SummarySource.ai, GOOD_NDC)
    assert len(llm.calls) == 1


def test_cache_hit_avoids_call() -> None:
    llm = FakeLLM()
    summaries, usage = InMemoryAiSummaryRepo(), InMemoryAiUsageRepo()
    service(llm, summaries=summaries, usage=usage).summarize(unit())
    again = service(llm, summaries=summaries, usage=usage)
    s = again.summarize(unit())
    assert s.source is SummarySource.ai
    assert len(llm.calls) == 1
    assert again.stats["cache_hit"] == 1


def test_changed_input_makes_new_call() -> None:
    llm = FakeLLM()
    svc = service(llm)
    svc.summarize(unit())
    llm.text = GOOD_NDC.replace("\u22121.2%", "\u22121.3%")
    s = svc.summarize(unit(pct=-1.3))
    assert len(llm.calls) == 2
    assert s.source is SummarySource.ai


def test_cache_key_depends_on_prompt_version_model_and_input() -> None:
    k = cache_key("gpt-5-nano", unit())
    assert k == cache_key("gpt-5-nano", unit())
    assert k != cache_key("gpt-4o-mini", unit())
    assert k != cache_key("gpt-5-nano", unit(pct=-1.3))
    assert len(k) == 64
    assert PROMPT_VERSION


def test_budget_cap_blocks_calls_once_reached() -> None:
    usage = InMemoryAiUsageRepo()
    usage.record(AiUsageRecord(None, 1, 1, 0.50, NOW - dt.timedelta(days=1)))
    llm = FakeLLM()
    svc = service(llm, usage=usage)
    for _ in range(3):
        assert svc.summarize(unit()).source is SummarySource.template
    assert llm.calls == []
    assert svc.stats["template_budget"] == 3


def test_last_month_spend_does_not_count() -> None:
    usage = InMemoryAiUsageRepo()
    usage.record(AiUsageRecord(None, 1, 1, 5.0, dt.datetime(2026, 11, 30, tzinfo=dt.UTC)))
    assert service(FakeLLM(), usage=usage).summarize(unit()).source is SummarySource.ai


def test_spend_within_run_reaches_cap() -> None:
    llm = FakeLLM()
    # 900 in + 120 out on gpt-5-nano = $0.000093; worst case per call ~$0.0004.
    svc = service(llm, budget_usd=0.0008)
    sources = [svc.summarize(unit(pct=p)).source for p in (-1.2, -1.1, -1.0, -0.9, -0.8)]
    assert SummarySource.template in sources
    assert svc.usage.month_to_date(NOW) <= 0.0008


def test_usage_recorded_with_cost() -> None:
    usage = InMemoryAiUsageRepo()
    svc = service(FakeLLM(), usage=usage, run_id="r1")
    svc.summarize(unit())
    expected = ModelPrice(input_per_mtok=0.05, output_per_mtok=0.40).cost(900, 120)
    assert usage.month_to_date(NOW) == pytest.approx(expected)
    assert svc.spent_usd == pytest.approx(expected)


def test_validator_failure_falls_back_to_template_and_is_not_cached() -> None:
    summaries = InMemoryAiSummaryRepo()
    llm = FakeLLM(GOOD_NDC + " The launch caused it.")
    svc = service(llm, summaries=summaries)
    s = svc.summarize(unit())
    assert s.source is SummarySource.template
    assert s.text == template_text(unit())
    assert summaries.get(cache_key("gpt-5-nano", unit())) is None
    assert svc.usage.month_to_date(NOW) > 0  # the call still costs money


@pytest.mark.parametrize("exc", [RuntimeError("boom"), LlmError("refused", 50, 0)])
def test_errors_fall_back_to_template(exc: Exception) -> None:
    svc = service(FakeLLM(fail=exc))
    s = svc.summarize(unit())
    assert s.source is SummarySource.template
    assert svc.stats["template_error"] == 1


def test_no_ai_flag_and_missing_client_and_unpriced_model_use_templates() -> None:
    llm = FakeLLM()
    assert service(llm, use_ai=False).summarize(unit()).source is SummarySource.template
    assert service(None).summarize(unit()).source is SummarySource.template
    unpriced = FakeLLM(model="some-unknown-model")
    assert service(unpriced).summarize(unit()).source is SummarySource.template
    assert llm.calls == []
    assert unpriced.calls == []


def test_build_service_without_key_or_with_no_ai_has_no_client() -> None:
    kw: dict[str, Any] = {"summaries": InMemoryAiSummaryRepo(), "usage": InMemoryAiUsageRepo(),
                          "budget_usd": 0.5}  # fmt: skip
    assert build_service(api_key=None, model="gpt-5-nano", **kw).llm is None
    assert build_service(api_key="sk-test", model="gpt-5-nano", no_ai=True, **kw).llm is None
    assert build_service(api_key="sk-test", model="not-priced", **kw).llm is None
    svc = build_service(api_key="sk-test", model="gpt-5-nano", **kw)
    assert svc.llm is not None
    assert svc.llm.model == "gpt-5-nano"


def test_secret_never_logged(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level("DEBUG")
    svc = service(FakeLLM(fail=RuntimeError("auth failed for sk-secret-123")))
    svc.summarize(unit())
    assert "sk-secret-123" not in caplog.text


# --------------------------------------------------------------------------------------
# OpenAI client wrapper (SDK mocked)
# --------------------------------------------------------------------------------------


class FakeCompletions:
    def __init__(self, content: str | None, refusal: str | None = None) -> None:
        self.content = content
        self.refusal = refusal
        self.kwargs: dict[str, Any] = {}

    def create(self, **kwargs: Any) -> Any:
        self.kwargs = kwargs
        msg = SimpleNamespace(content=self.content, refusal=self.refusal)
        return SimpleNamespace(
            choices=[SimpleNamespace(message=msg, finish_reason="stop")],
            usage=SimpleNamespace(prompt_tokens=800, completion_tokens=60),
        )


def fake_sdk(completions: FakeCompletions) -> Any:
    return SimpleNamespace(chat=SimpleNamespace(completions=completions))


def test_openai_client_uses_json_schema_and_parses_reply() -> None:
    comp = FakeCompletions('{"summary": "  Hello.  "}')
    price = CFG.prices["gpt-5-nano"]
    client = OpenAIClient("sk-test", "gpt-5-nano", price, client=fake_sdk(comp))
    reply = client.complete("sys", "user")
    assert reply == LlmReply(text="Hello.", tokens_in=800, tokens_out=60)
    fmt = comp.kwargs["response_format"]
    assert fmt["type"] == "json_schema"
    assert fmt["json_schema"]["strict"] is True
    assert fmt["json_schema"]["schema"]["required"] == ["summary"]
    assert comp.kwargs["reasoning_effort"] == "minimal"
    assert comp.kwargs["max_completion_tokens"] == 1000
    assert "temperature" not in comp.kwargs


def test_openai_client_omits_reasoning_effort_for_non_reasoning_models() -> None:
    comp = FakeCompletions('{"summary": "x"}')
    OpenAIClient("k", "gpt-4o-mini", CFG.prices["gpt-4o-mini"], client=fake_sdk(comp)).complete(
        "s", "u"
    )
    assert "reasoning_effort" not in comp.kwargs


@pytest.mark.parametrize(("content", "refusal"), [("not json", None), (None, "no"), ("{}", None)])
def test_openai_client_raises_typed_error_with_usage(
    content: str | None, refusal: str | None
) -> None:
    comp = FakeCompletions(content, refusal)
    client = OpenAIClient("k", "gpt-5-nano", CFG.prices["gpt-5-nano"], client=fake_sdk(comp))
    with pytest.raises(LlmError) as info:
        client.complete("s", "u")
    assert (info.value.tokens_in, info.value.tokens_out) == (800, 60)


def test_real_sdk_client_constructs_offline() -> None:
    client = OpenAIClient("sk-test", "gpt-5-nano", CFG.prices["gpt-5-nano"])
    assert client.model == "gpt-5-nano"


# --------------------------------------------------------------------------------------
# prompts, config, units
# --------------------------------------------------------------------------------------


def test_prompt_contains_only_structured_input_and_guardrails() -> None:
    u = unit()
    text = user_prompt(u)
    assert u.canonical_json() in text
    assert '"no detectable change"' in text
    assert "caused" in SYSTEM_PROMPT  # listed as forbidden
    assert "do not assume a direction" in SYSTEM_PROMPT


@pytest.mark.parametrize("status", [AppStatus.pre_launch, AppStatus.collecting])
def test_status_prompts_forbid_verdicts(status: AppStatus) -> None:
    assert "no verdict words" in user_prompt(status_unit(status, days=9)).lower()


def test_summary_config_loads_and_prices_default_model() -> None:
    cfg = load_summary_config()
    assert "gpt-5-nano" in cfg.prices
    assert cfg.max_words == 60
    env = (REPO_ROOT / ".env.example").read_text()
    default_model = re.search(r"^OPENAI_MODEL=(.*)$", env, re.M)
    assert default_model is not None
    assert default_model.group(1) in cfg.prices


def test_units_from_results_builds_headline_and_cities() -> None:
    e_nat = effect(-1.234, -3.81, 1.52, Verdict.no_detectable_change)
    e_chi = effect(2.0, -1.0, 5.0, Verdict.no_detectable_change)
    recs = [
        ResultRecord("r", "GTAV", "_run", "all_total", "meta", {
            "status": "estimating", "launch_date": "2013-09-17", "days_post_launch": 84,
            "min_days_required": 28, "data_through": "2013-12-08",
            "cities": [{"slug": "chicago"}, {"slug": "seattle"}],
        }),
        ResultRecord("r", "GTAV", "national", "all_total", "effect", e_nat.model_dump(mode="json")),
        ResultRecord(
            "r", "GTAV", "national", "all_total", "pooled", {"cities": ["chicago", "seattle"]}
        ),
        ResultRecord("r", "GTAV", "chicago", "all_total", "effect", e_chi.model_dump(mode="json")),
        ResultRecord("r", "GTA6", "_run", "all_total", "meta", {}),  # other game ignored
    ]  # fmt: skip
    units = units_from_results(recs, Game.GTAV, {"chicago": "Chicago"})
    assert [(u.kind, u.area) for u in units] == [("gtav", "2 US cities"), ("city", "Chicago")]
    assert units[0].effect_pct == -1.2  # rounded to display precision
    text = template_text(units[0])
    assert "after the GTA V launch" in text
    assert validate(text, units[0]) == []


def test_units_from_results_collecting_returns_status_unit() -> None:
    recs = [ResultRecord("r", "GTA6", "_run", "all_total", "meta", {
        "status": "collecting", "launch_date": "2026-11-19", "days_post_launch": 9,
        "min_days_required": 28, "data_through": "2026-11-27", "cities": [{"slug": "chicago"}],
    })]  # fmt: skip
    [u] = units_from_results(recs, Game.GTA6, {})
    assert u.status is AppStatus.collecting
    assert u.verdict is None
    assert "9 of 28" in template_text(u)


def test_units_from_results_requires_meta() -> None:
    with pytest.raises(KeyError):
        units_from_results([], Game.GTA6, {})


# --------------------------------------------------------------------------------------
# CLAUDE.md §1 rule 3: no LLM in the web app
# --------------------------------------------------------------------------------------

LLM_PATTERN = re.compile(
    r"""(from\s+['"](openai|@anthropic-ai/[\w-]+|ai|@ai-sdk/[\w-]+|langchain[\w/-]*)['"])"""
    r"""|(require\(\s*['"](openai|@anthropic-ai/[\w-]+)['"]\s*\))"""
    r"""|(api\.openai\.com|api\.anthropic\.com|OPENAI_API_KEY)""",
)
SKIP_DIRS = {"node_modules", ".next", "out", "coverage", "playwright-report", "test-results"}


def _web_files() -> list[Path]:
    root = REPO_ROOT / "apps" / "web"
    out = []
    for path in root.rglob("*"):
        if any(part in SKIP_DIRS for part in path.relative_to(root).parts):
            continue
        if path.is_file() and path.suffix in {
            ".ts",
            ".tsx",
            ".js",
            ".mjs",
            ".cjs",
            ".jsx",
            ".json",
        }:
            out.append(path)
    return out


def test_web_app_has_no_llm_imports_or_dependencies() -> None:
    files = _web_files()
    assert files, "apps/web not found"
    offenders = [str(p) for p in files if LLM_PATTERN.search(p.read_text("utf-8", "ignore"))]
    assert offenders == []


def test_llm_pattern_catches_imports() -> None:
    assert LLM_PATTERN.search('import OpenAI from "openai";')
    assert LLM_PATTERN.search("import { x } from '@anthropic-ai/sdk'")
    assert LLM_PATTERN.search('fetch("https://api.openai.com/v1/chat")')
    assert not LLM_PATTERN.search('import { z } from "zod";')


# --------------------------------------------------------------------------------------
# CLI
# --------------------------------------------------------------------------------------


def test_cli_summarize_help_and_bad_game() -> None:
    from typer.testing import CliRunner

    from gta6fx.cli import app

    runner = CliRunner()
    res = runner.invoke(app, ["summarize", "--help"])
    assert res.exit_code == 0
    # Typer forces Rich colors when GITHUB_ACTIONS is set, which splits "--no-ai" with ANSI codes.
    plain = re.sub(r"\x1b\[[0-9;]*m", "", res.output)
    assert "--no-ai" in plain
    assert runner.invoke(app, ["summarize", "--game", "GTA4"]).exit_code == 2
