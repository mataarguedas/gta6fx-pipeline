"""Grounded, cached, budget-capped plain-English summaries (PRD §6).

Batch only: called from the nightly pipeline, never from the web app or per visitor.
"""

from gta6fx.summarize.config import ModelPrice, SummaryConfig, load_summary_config
from gta6fx.summarize.openai_client import LlmError, LlmReply, OpenAIClient, SummaryLLM
from gta6fx.summarize.prompts import PROMPT_VERSION
from gta6fx.summarize.service import SummaryService, build_service, cache_key
from gta6fx.summarize.templates import template_text
from gta6fx.summarize.units import SummaryUnit, units_from_results
from gta6fx.summarize.validator import ValidationResult, validate_summary

__all__ = [
    "PROMPT_VERSION",
    "LlmError",
    "LlmReply",
    "ModelPrice",
    "OpenAIClient",
    "SummaryConfig",
    "SummaryLLM",
    "SummaryService",
    "SummaryUnit",
    "ValidationResult",
    "build_service",
    "cache_key",
    "load_summary_config",
    "template_text",
    "units_from_results",
    "validate_summary",
]
