"""Summary settings from ``config/summaries.yaml``: price table, token cap, guardrails."""

from functools import lru_cache
from importlib import resources
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field

ReasoningEffort = Literal["minimal", "low", "medium", "high"]


class ModelPrice(BaseModel):
    """USD per 1M tokens (standard tier) plus per-model request options."""

    model_config = ConfigDict(extra="forbid", frozen=True)

    input_per_mtok: float = Field(ge=0)
    output_per_mtok: float = Field(ge=0)
    reasoning_effort: ReasoningEffort | None = None

    def cost(self, tokens_in: int, tokens_out: int) -> float:
        return (tokens_in * self.input_per_mtok + tokens_out * self.output_per_mtok) / 1_000_000


class SummaryConfig(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    prices: dict[str, ModelPrice]
    max_completion_tokens: int = Field(default=1000, gt=0)
    banned_terms: tuple[str, ...]
    max_words: int = Field(default=60, gt=0)

    def price(self, model: str) -> ModelPrice | None:
        return self.prices.get(model)


def load_summary_config(path: Path | None = None) -> SummaryConfig:
    if path is None:
        text = resources.files("gta6fx.config").joinpath("summaries.yaml").read_text("utf-8")
    else:
        text = path.read_text("utf-8")
    return SummaryConfig.model_validate(yaml.safe_load(text))


@lru_cache(maxsize=1)
def default_summary_config() -> SummaryConfig:
    return load_summary_config()
