"""``SummaryService.summarize(unit) -> Summary``: cached, budget-capped, always non-empty.

Order of checks for each unit (PRD §6):

1. AI disabled (``--no-ai``), no API key, no model, or a model missing from the price
   table -> template.
2. Cache hit on ``sha256(PROMPT_VERSION + model + canonical input JSON)`` that still
   passes the validator -> cached AI text, no call.
3. Month-to-date spend plus this call's worst-case cost would exceed
   ``OPENAI_MONTHLY_BUDGET_USD`` -> template (and no call for the rest of the month).
4. Call the model; record tokens and cost in ``ai_usage`` whether or not the reply is
   usable; on any error or validator failure -> template; otherwise cache and return.
"""

import datetime as dt
import hashlib
import logging
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field

from gta6fx.db.records import AiSummaryRecord, AiUsageRecord
from gta6fx.db.repositories import AiSummaryRepo, AiUsageRepo
from gta6fx.summarize.config import SummaryConfig, default_summary_config
from gta6fx.summarize.openai_client import LlmError, OpenAIClient, SummaryLLM
from gta6fx.summarize.prompts import PROMPT_VERSION, SYSTEM_PROMPT, user_prompt
from gta6fx.summarize.templates import template_text
from gta6fx.summarize.units import SummaryUnit
from gta6fx.summarize.validator import validate_summary
from gta6fx_contracts import Summary, SummarySource

log = logging.getLogger(__name__)


def cache_key(model: str, unit: SummaryUnit) -> str:
    blob = "\n".join((PROMPT_VERSION, model, unit.canonical_json()))
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


def _utcnow() -> dt.datetime:
    return dt.datetime.now(dt.UTC)


@dataclass
class SummaryService:
    summaries: AiSummaryRepo
    usage: AiUsageRepo
    llm: SummaryLLM | None
    budget_usd: float
    config: SummaryConfig = field(default_factory=default_summary_config)
    run_id: str | None = None
    use_ai: bool = True
    clock: Callable[[], dt.datetime] = _utcnow
    #: Outcome counts for the run log: template_*, cache_hit, ai, invalid, error.
    stats: Counter[str] = field(default_factory=Counter)
    #: USD spent by this service instance.
    spent_usd: float = 0.0

    def template(self, unit: SummaryUnit, reason: str) -> Summary:
        self.stats[f"template_{reason}"] += 1
        return Summary(text=template_text(unit), source=SummarySource.template)

    def _valid(self, text: str, unit: SummaryUnit) -> list[str]:
        res = validate_summary(
            text, unit, banned_terms=self.config.banned_terms, max_words=self.config.max_words
        )
        return list(res.errors)

    def summarize(self, unit: SummaryUnit) -> Summary:
        if not self.use_ai:
            return self.template(unit, "no_ai")
        if self.llm is None:
            return self.template(unit, "unconfigured")
        model = self.llm.model
        price = self.config.price(model)
        if price is None:
            return self.template(unit, "unpriced_model")

        key = cache_key(model, unit)
        cached = self.summaries.get(key)
        if cached is not None and not self._valid(cached.text, unit):
            self.stats["cache_hit"] += 1
            return Summary(text=cached.text, source=SummarySource.ai)

        system, user = SYSTEM_PROMPT, user_prompt(unit)
        now = self.clock()
        worst_case = price.cost(len(system + user) // 2 + 64, self.config.max_completion_tokens)
        if self.usage.month_to_date(now) + worst_case > self.budget_usd:
            return self.template(unit, "budget")

        try:
            reply = self.llm.complete(system, user)
            tokens_in, tokens_out, text = reply.tokens_in, reply.tokens_out, reply.text
        except LlmError as exc:
            self._record(price.cost(exc.tokens_in, exc.tokens_out), exc.tokens_in, exc.tokens_out)
            log.warning("summary call unusable for %s: %s", unit.unit_id, exc)
            return self.template(unit, "error")
        except Exception as exc:  # network, auth, rate limit after retries
            log.warning("summary call failed for %s: %s", unit.unit_id, type(exc).__name__)
            return self.template(unit, "error")
        self._record(price.cost(tokens_in, tokens_out), tokens_in, tokens_out)

        errors = self._valid(text, unit)
        if errors:
            log.info("summary rejected for %s: %s", unit.unit_id, "; ".join(errors))
            return self.template(unit, "invalid")
        self.summaries.put(AiSummaryRecord(key, model, text, self.clock()))
        self.stats["ai"] += 1
        return Summary(text=text, source=SummarySource.ai)

    def _record(self, cost: float, tokens_in: int, tokens_out: int) -> None:
        self.spent_usd += cost
        self.usage.record(AiUsageRecord(self.run_id, tokens_in, tokens_out, cost, self.clock()))


def build_service(
    *,
    summaries: AiSummaryRepo,
    usage: AiUsageRepo,
    api_key: str | None,
    model: str | None,
    budget_usd: float,
    run_id: str | None = None,
    no_ai: bool = False,
    config: SummaryConfig | None = None,
) -> SummaryService:
    """Service from settings values. Without a key or model the service only uses templates."""
    config = config or default_summary_config()
    llm: SummaryLLM | None = None
    price = config.price(model) if model else None
    if not no_ai and api_key and model and price is not None:
        llm = OpenAIClient(
            api_key, model, price, max_completion_tokens=config.max_completion_tokens
        )
    elif not no_ai and api_key and model:
        log.warning("OPENAI_MODEL %s is not in the price table; using templates", model)
    return SummaryService(
        summaries=summaries, usage=usage, llm=llm, budget_usd=budget_usd, config=config,
        run_id=run_id, use_ai=not no_ai,
    )  # fmt: skip
