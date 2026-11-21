"""On-demand ISR webhook and Healthchecks.io pings. Both are best-effort: never fatal.

The secret travels only in the ``x-revalidate-secret`` header and is never logged;
log lines carry the status code or the exception type, not the message (which could
echo request details).
"""

import logging
from collections.abc import Callable
from dataclasses import dataclass
from typing import Literal

import httpx

log = logging.getLogger(__name__)

SECRET_HEADER = "x-revalidate-secret"
REVALIDATE_TAG = "bundle"
TIMEOUT_S = 10.0

ClientFactory = Callable[[], httpx.Client]


def _default_client() -> httpx.Client:
    return httpx.Client(timeout=TIMEOUT_S, headers={"User-Agent": "gta6-effect-tracker"})


def revalidate(url: str, secret: str, *, client_factory: ClientFactory = _default_client) -> bool:
    """POST ``{"tag": "bundle"}`` to the web app. Returns True on a 2xx response."""
    try:
        with client_factory() as client:
            resp = client.post(url, json={"tag": REVALIDATE_TAG}, headers={SECRET_HEADER: secret})
    except Exception as exc:
        log.warning("revalidate request failed: %s", type(exc).__name__)
        return False
    if resp.is_success:
        log.info("revalidate ok (%s)", resp.status_code)
        return True
    log.warning("revalidate rejected with HTTP %s", resp.status_code)
    return False


PingKind = Literal["start", "success", "fail"]


@dataclass(frozen=True)
class Healthcheck:
    """Healthchecks.io-style pings: ``{url}/start``, ``{url}``, ``{url}/fail``."""

    url: str
    client_factory: ClientFactory = _default_client

    def ping(self, kind: PingKind) -> bool:
        target = self.url.rstrip("/") + {"start": "/start", "success": "", "fail": "/fail"}[kind]
        try:
            with self.client_factory() as client:
                return client.get(target).is_success
        except Exception as exc:
            log.warning("healthcheck %s ping failed: %s", kind, type(exc).__name__)
            return False
