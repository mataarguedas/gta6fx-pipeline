"""Thin wrapper over the official OpenAI SDK for batch summaries (PRD §6).

Only the nightly pipeline uses this; the web app never calls an LLM (CLAUDE.md §1).
Structured outputs (JSON schema ``{"summary": string}``), 30 s timeout, 2 retries.
"""

import json
from typing import Any, Protocol

from pydantic import BaseModel, ConfigDict, ValidationError

from gta6fx.summarize.config import ModelPrice
from gta6fx.summarize.prompts import RESPONSE_SCHEMA

DEFAULT_TIMEOUT_S = 30.0
DEFAULT_MAX_RETRIES = 2


class LlmError(RuntimeError):
    """The model returned nothing usable (refusal, truncation, bad JSON).

    Carries the token usage of the failed call so it still counts toward the budget."""

    def __init__(self, message: str, tokens_in: int = 0, tokens_out: int = 0) -> None:
        super().__init__(message)
        self.tokens_in = tokens_in
        self.tokens_out = tokens_out


class LlmReply(BaseModel):
    model_config = ConfigDict(frozen=True)

    text: str
    tokens_in: int
    tokens_out: int


class SummaryLLM(Protocol):
    @property
    def model(self) -> str: ...

    def complete(self, system: str, user: str) -> LlmReply: ...


class _Payload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    summary: str


class OpenAIClient:
    """``SummaryLLM`` over ``client.chat.completions.create`` with a JSON-schema format."""

    def __init__(
        self,
        api_key: str,
        model: str,
        price: ModelPrice,
        *,
        max_completion_tokens: int = 1000,
        timeout: float = DEFAULT_TIMEOUT_S,
        max_retries: int = DEFAULT_MAX_RETRIES,
        client: Any = None,
    ) -> None:
        if client is None:
            from openai import OpenAI

            client = OpenAI(api_key=api_key, timeout=timeout, max_retries=max_retries)
        self._client = client
        self._model = model
        self._price = price
        self._max_completion_tokens = max_completion_tokens

    @property
    def model(self) -> str:
        return self._model

    def complete(self, system: str, user: str) -> LlmReply:
        kwargs: dict[str, Any] = {
            "model": self._model,
            "messages": [
                {"role": "system", "content": system},
                {"role": "user", "content": user},
            ],
            "response_format": {
                "type": "json_schema",
                "json_schema": {"name": "summary", "strict": True, "schema": RESPONSE_SCHEMA},
            },
            "max_completion_tokens": self._max_completion_tokens,
        }
        if self._price.reasoning_effort is not None:
            kwargs["reasoning_effort"] = self._price.reasoning_effort
        resp = self._client.chat.completions.create(**kwargs)

        usage = getattr(resp, "usage", None)
        tokens_in = int(getattr(usage, "prompt_tokens", 0) or 0)
        tokens_out = int(getattr(usage, "completion_tokens", 0) or 0)
        if not resp.choices:
            raise LlmError("no choices", tokens_in, tokens_out)
        message = resp.choices[0].message
        if getattr(message, "refusal", None):
            raise LlmError("model refused", tokens_in, tokens_out)
        content = message.content or ""
        try:
            text = _Payload.model_validate(json.loads(content)).summary.strip()
        except (json.JSONDecodeError, ValidationError) as exc:
            reason = resp.choices[0].finish_reason
            raise LlmError(
                f"unparseable response (finish_reason={reason})", tokens_in, tokens_out
            ) from exc
        return LlmReply(text=text, tokens_in=tokens_in, tokens_out=tokens_out)
