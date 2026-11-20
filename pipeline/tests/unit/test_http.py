import random
import threading
import time

import httpx
import pytest
import respx

from gta6fx.ingest.http import (
    DEFAULT_REPO_URL,
    HttpClient,
    HttpConfig,
    HttpRetryError,
    HttpStatusError,
    user_agent,
)

URL = "https://data.example.gov/resource/abcd-1234.json"


class Sleeps:
    def __init__(self) -> None:
        self.calls: list[float] = []

    def __call__(self, seconds: float) -> None:
        self.calls.append(seconds)


def client(sleeps: Sleeps, **cfg: float | int | str) -> HttpClient:
    return HttpClient(HttpConfig(**cfg), sleep=sleeps, rng=random.Random(0))  # type: ignore[arg-type]


@respx.mock
def test_success_sends_user_agent() -> None:
    route = respx.get(URL).mock(return_value=httpx.Response(200, json=[{"a": 1}]))
    sleeps = Sleeps()
    with client(sleeps) as c:
        assert c.get_json(URL, params={"$limit": 1}) == [{"a": 1}]
    sent = route.calls.last.request
    assert sent.headers["User-Agent"] == user_agent(DEFAULT_REPO_URL)
    assert sent.headers["User-Agent"].startswith("gta6-effect-tracker (+")
    assert sleeps.calls == []


@respx.mock
def test_retries_429_then_succeeds_and_honours_retry_after() -> None:
    route = respx.get(URL).mock(
        side_effect=[
            httpx.Response(429, headers={"Retry-After": "7"}),
            httpx.Response(503),
            httpx.Response(200, json=[]),
        ]
    )
    sleeps = Sleeps()
    with client(sleeps, backoff_base_s=1.0, backoff_max_s=30.0) as c:
        assert c.get_json(URL) == []
    assert route.call_count == 3
    assert len(sleeps.calls) == 2
    assert sleeps.calls[0] >= 7.0, "Retry-After sets a floor on the delay"
    assert 0.0 <= sleeps.calls[1] <= 2.0, "second backoff is within base * 2**1"


@respx.mock
def test_gives_up_after_max_retries_with_typed_error() -> None:
    route = respx.get(URL).mock(return_value=httpx.Response(503))
    sleeps = Sleeps()
    with client(sleeps, max_retries=3) as c, pytest.raises(HttpRetryError) as err:
        c.get(URL, params={"$where": "x"})
    assert route.call_count == 4
    assert len(sleeps.calls) == 3
    assert err.value.status == 503
    assert err.value.attempts == 4
    assert "$where" not in str(err.value), "query strings stay out of error messages"


@respx.mock
def test_transport_errors_are_retried() -> None:
    respx.get(URL).mock(side_effect=[httpx.ConnectError("boom"), httpx.Response(200, json={})])
    with client(Sleeps()) as c:
        assert c.get_json(URL) == {}


@respx.mock
def test_transport_errors_exhaust_to_retry_error() -> None:
    respx.get(URL).mock(side_effect=httpx.ReadTimeout("slow"))
    with client(Sleeps(), max_retries=1) as c, pytest.raises(HttpRetryError) as err:
        c.get(URL)
    assert err.value.status is None


@pytest.mark.parametrize("status", [400, 403, 404])
@respx.mock
def test_client_errors_are_not_retried(status: int) -> None:
    route = respx.get(URL).mock(return_value=httpx.Response(status))
    sleeps = Sleeps()
    with client(sleeps) as c, pytest.raises(HttpStatusError) as err:
        c.get(URL)
    assert route.call_count == 1
    assert sleeps.calls == []
    assert err.value.status == status


@respx.mock
def test_secret_headers_never_appear_in_errors() -> None:
    respx.get(URL).mock(return_value=httpx.Response(403))
    with client(Sleeps()) as c, pytest.raises(HttpStatusError) as err:
        c.get(URL, headers={"X-App-Token": "tok-test-secret"})
    assert "tok-test-secret" not in str(err.value)
    assert "tok-test-secret" not in repr(err.value)


@respx.mock
def test_invalid_json_is_a_typed_error() -> None:
    respx.get(URL).mock(return_value=httpx.Response(200, text="<html>"))
    with client(Sleeps()) as c, pytest.raises(HttpStatusError, match="invalid JSON"):
        c.get_json(URL)


def test_backoff_is_bounded_full_jitter() -> None:
    c = HttpClient(HttpConfig(backoff_base_s=1.0, backoff_max_s=10.0), rng=random.Random(1))
    for attempt in range(8):
        for _ in range(50):
            d = c.backoff_delay(attempt)
            assert 0.0 <= d <= min(10.0, 2**attempt)
    assert c.backoff_delay(0, retry_after=1000) == 10.0, "Retry-After is capped"
    c.close()


@respx.mock
def test_per_host_concurrency_is_limited_to_two() -> None:
    lock = threading.Lock()
    state = {"now": 0, "peak": 0}

    def slow(request: httpx.Request) -> httpx.Response:
        with lock:
            state["now"] += 1
            state["peak"] = max(state["peak"], state["now"])
        time.sleep(0.05)
        with lock:
            state["now"] -= 1
        return httpx.Response(200, json=[])

    respx.get(URL).mock(side_effect=slow)
    other = "https://other.example.gov/x.json"
    respx.get(other).mock(side_effect=slow)
    with client(Sleeps(), per_host_concurrency=2) as c:
        threads = [threading.Thread(target=c.get, args=(URL,)) for _ in range(6)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
    assert state["peak"] == 2


@respx.mock
def test_retry_if_marks_extra_responses_transient() -> None:
    route = respx.get(URL).mock(
        side_effect=[httpx.Response(400, text="query_wait_timeout"), httpx.Response(200, json=[])]
    )
    with client(Sleeps()) as c:
        assert c.get_json(URL, retry_if=lambda r: b"timeout" in r.content) == []
    assert route.call_count == 2
