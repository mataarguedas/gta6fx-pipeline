"""Shared HTTP client (CLAUDE.md §4, PRD §9 Politeness).

- timeouts on every request
- retries with exponential backoff + full jitter on 429, 5xx, and transport errors
  (honouring ``Retry-After`` when the server sends one)
- at most ``per_host_concurrency`` (default 2) in-flight requests per host
- a ``User-Agent`` that names the project and its contact URL

Secrets passed as headers (e.g. a Socrata app token) are never logged or put in
exception messages.
"""

import random
import threading
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from email.utils import parsedate_to_datetime
from typing import Any
from urllib.parse import urlsplit

import httpx

#: Placeholder until the public repository exists; override with REPO_URL.
DEFAULT_REPO_URL = "https://example.invalid/gta6-effect-tracker"

RETRYABLE_STATUS = frozenset({429, 500, 502, 503, 504})


def user_agent(repo_url: str = DEFAULT_REPO_URL) -> str:
    return f"gta6-effect-tracker (+{repo_url})"


class HttpError(RuntimeError):
    """Base class for HTTP failures. Messages never include headers or tokens."""

    def __init__(self, message: str, *, url: str, status: int | None) -> None:
        super().__init__(message)
        self.url = url
        self.status = status


class HttpStatusError(HttpError):
    """A non-retryable response (e.g. 400, 403, 404)."""


class HttpRetryError(HttpError):
    """Retries exhausted on a retryable status or transport error."""

    def __init__(self, *, url: str, status: int | None, attempts: int) -> None:
        what = f"HTTP {status}" if status is not None else "transport error"
        super().__init__(
            f"gave up after {attempts} attempts ({what}): {url}", url=url, status=status
        )
        self.attempts = attempts


@dataclass(frozen=True)
class HttpConfig:
    timeout_s: float = 60.0
    max_retries: int = 5  # retries after the first attempt
    backoff_base_s: float = 1.0
    backoff_max_s: float = 60.0
    per_host_concurrency: int = 2
    repo_url: str = DEFAULT_REPO_URL


def _strip_query(url: str) -> str:
    parts = urlsplit(url)
    return f"{parts.scheme}://{parts.netloc}{parts.path}"


def _retry_after_seconds(response: httpx.Response) -> float | None:
    value = response.headers.get("Retry-After")
    if not value:
        return None
    try:
        return max(0.0, float(value))
    except ValueError:
        pass
    try:
        when = parsedate_to_datetime(value)
    except (TypeError, ValueError):
        return None
    return max(0.0, when.timestamp() - time.time())


class HttpClient:
    """Thin, polite wrapper over ``httpx.Client``. Thread-safe for concurrent ``get`` calls."""

    def __init__(
        self,
        config: HttpConfig | None = None,
        *,
        transport: httpx.BaseTransport | None = None,
        sleep: Callable[[float], None] = time.sleep,
        rng: random.Random | None = None,
    ) -> None:
        self.config = config or HttpConfig()
        self._sleep = sleep
        self._rng = rng or random.Random()
        self._client = httpx.Client(
            timeout=self.config.timeout_s,
            headers={"User-Agent": user_agent(self.config.repo_url), "Accept": "application/json"},
            transport=transport,
            follow_redirects=True,
        )
        self._host_locks: dict[str, threading.BoundedSemaphore] = {}
        self._locks_guard = threading.Lock()

    # -- context management ---------------------------------------------------------
    def close(self) -> None:
        self._client.close()

    def __enter__(self) -> "HttpClient":
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    # -- internals ------------------------------------------------------------------
    def _semaphore(self, host: str) -> threading.BoundedSemaphore:
        with self._locks_guard:
            sem = self._host_locks.get(host)
            if sem is None:
                sem = threading.BoundedSemaphore(self.config.per_host_concurrency)
                self._host_locks[host] = sem
            return sem

    def backoff_delay(self, attempt: int, retry_after: float | None = None) -> float:
        """Full-jitter exponential backoff; ``Retry-After`` sets a floor (capped)."""
        ceiling = min(self.config.backoff_max_s, self.config.backoff_base_s * (2**attempt))
        delay = self._rng.uniform(0, ceiling)
        if retry_after is not None:
            delay = max(delay, min(retry_after, self.config.backoff_max_s))
        return delay

    # -- public ---------------------------------------------------------------------
    def get(
        self,
        url: str,
        *,
        params: Mapping[str, str | int] | None = None,
        headers: Mapping[str, str] | None = None,
        retry_if: Callable[[httpx.Response], bool] | None = None,
    ) -> httpx.Response:
        """GET with retries. ``retry_if`` marks extra responses as transient (e.g. a
        portal that reports query timeouts as HTTP 400)."""
        host = urlsplit(url).netloc
        safe_url = _strip_query(url)
        last_status: int | None = None
        attempts = 0
        for attempt in range(self.config.max_retries + 1):
            attempts = attempt + 1
            retry_after: float | None = None
            with self._semaphore(host):
                try:
                    response = self._client.get(url, params=params, headers=headers)
                except httpx.TransportError:
                    last_status = None
                else:
                    if response.status_code < 400:
                        return response
                    last_status = response.status_code
                    transient = retry_if is not None and retry_if(response)
                    if last_status not in RETRYABLE_STATUS and not transient:
                        raise HttpStatusError(
                            f"HTTP {last_status} from {safe_url}", url=safe_url, status=last_status
                        )
                    retry_after = _retry_after_seconds(response)
            if attempt < self.config.max_retries:
                self._sleep(self.backoff_delay(attempt, retry_after))
        raise HttpRetryError(url=safe_url, status=last_status, attempts=attempts)

    def get_json(
        self,
        url: str,
        *,
        params: Mapping[str, str | int] | None = None,
        headers: Mapping[str, str] | None = None,
        retry_if: Callable[[httpx.Response], bool] | None = None,
    ) -> Any:
        response = self.get(url, params=params, headers=headers, retry_if=retry_if)
        try:
            return response.json()
        except ValueError as exc:
            raise HttpStatusError(
                f"invalid JSON from {_strip_query(url)}",
                url=_strip_query(url),
                status=response.status_code,
            ) from exc


def make_http_client(repo_url: str | None = None, **overrides: Any) -> HttpClient:
    """Factory used by the pipeline; tests construct ``HttpClient`` with a mock transport."""
    config = HttpConfig(repo_url=repo_url or DEFAULT_REPO_URL, **overrides)
    return HttpClient(config)
