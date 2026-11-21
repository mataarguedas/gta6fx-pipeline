"""Prompt 16: atomic publish + retention, revalidate webhook, healthcheck, series helpers."""

import datetime as dt
import json
import os
from pathlib import Path

import httpx
import pytest

from gta6fx.config.games import GTA6, GTAV
from gta6fx.config.registry import default_cities
from gta6fx.publish.atomic import (
    AtomicPublishError,
    latest_run,
    point_latest,
    prune_runs,
    publish,
    write_run,
)
from gta6fx.publish.bundle import national_series, portal_source, series_window
from gta6fx.publish.revalidate import SECRET_HEADER, Healthcheck, revalidate
from gta6fx_contracts import SeriesFile, SeriesPoint

FILES = {"bundle.json": "{}", "series/national/all_total.json": "[]"}


def run_ids(n: int) -> list[str]:
    return [f"2026-12-{d:02d}T09:00:00Z-abc{d:03d}" for d in range(1, n + 1)]


# ------------------------------------------------------------------ atomic


def test_publish_writes_run_and_points_latest(tmp_path: Path) -> None:
    rid = run_ids(1)[0]
    path = publish(tmp_path, rid, FILES)
    assert path == tmp_path / "runs" / rid
    assert (tmp_path / "latest").is_symlink()
    assert os.readlink(tmp_path / "latest") == f"runs/{rid}"  # relative: survives moves
    assert json.loads((tmp_path / "latest" / "series/national/all_total.json").read_text()) == []
    assert latest_run(tmp_path) == rid


def test_latest_swaps_to_the_newest_run(tmp_path: Path) -> None:
    a, b = run_ids(2)
    publish(tmp_path, a, {"bundle.json": '{"v": 1}'})
    publish(tmp_path, b, {"bundle.json": '{"v": 2}'})
    assert json.loads((tmp_path / "latest/bundle.json").read_text()) == {"v": 2}
    assert not (tmp_path / ".latest.tmp").exists()


def test_retention_keeps_exactly_seven_runs(tmp_path: Path) -> None:
    ids = run_ids(10)
    for rid in ids:
        publish(tmp_path, rid, FILES)
    kept = sorted(p.name for p in (tmp_path / "runs").iterdir())
    assert kept == ids[-7:]
    assert latest_run(tmp_path) == ids[-1]


def test_prune_never_deletes_the_run_latest_points_to(tmp_path: Path) -> None:
    ids = run_ids(4)
    for rid in ids:
        write_run(tmp_path, rid, FILES)
    point_latest(tmp_path, ids[0])  # rolled back to the oldest
    deleted = prune_runs(tmp_path, keep=2)
    assert deleted == [ids[1]]
    assert sorted(p.name for p in (tmp_path / "runs").iterdir()) == [ids[0], *ids[2:]]


def test_failed_write_leaves_no_run_and_latest_untouched(tmp_path: Path) -> None:
    a, b = run_ids(2)
    publish(tmp_path, a, FILES)
    with pytest.raises(AtomicPublishError):
        write_run(tmp_path, b, {"../escape.json": "{}"})
    assert not (tmp_path / "runs" / b).exists()
    assert not list((tmp_path / "runs").glob(".*.tmp"))
    assert latest_run(tmp_path) == a


@pytest.mark.parametrize("bad", ["", "../x", ".hidden", "a/b"])
def test_bad_run_ids_rejected(tmp_path: Path, bad: str) -> None:
    with pytest.raises(AtomicPublishError):
        write_run(tmp_path, bad, FILES)


def test_republishing_a_run_id_is_refused(tmp_path: Path) -> None:
    rid = run_ids(1)[0]
    publish(tmp_path, rid, FILES)
    with pytest.raises(AtomicPublishError):
        publish(tmp_path, rid, FILES)


# ------------------------------------------------------------------ revalidate / healthcheck


def mock_factory(**kw: object):  # type: ignore[no-untyped-def]
    calls: list[httpx.Request] = []

    def handle(req: httpx.Request) -> httpx.Response:
        calls.append(req)
        if kw.get("raise"):
            raise httpx.ConnectError("down", request=req)
        return httpx.Response(int(kw.get("status", 200)))  # type: ignore[call-overload]

    def factory() -> httpx.Client:
        return httpx.Client(transport=httpx.MockTransport(handle))

    return factory, calls


def test_revalidate_sends_secret_header_and_tag() -> None:
    factory, calls = mock_factory()
    assert revalidate("https://web.test/api/revalidate", "s3cret", client_factory=factory)
    [req] = calls
    assert req.method == "POST"
    assert req.headers[SECRET_HEADER] == "s3cret"
    assert json.loads(req.content) == {"tag": "bundle"}


@pytest.mark.parametrize("kw", [{"status": 401}, {"status": 500}, {"raise": True}])
def test_revalidate_failure_returns_false_and_never_logs_secret(
    kw: dict[str, object], caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level("DEBUG")
    factory, _ = mock_factory(**kw)
    assert not revalidate("https://web.test/api/revalidate", "s3cret-xyz", client_factory=factory)
    assert "s3cret-xyz" not in caplog.text
    assert caplog.records  # the failure is logged


def test_healthcheck_ping_urls() -> None:
    factory, calls = mock_factory()
    hc = Healthcheck("https://hc-ping.test/uuid/", client_factory=factory)
    assert all(hc.ping(k) for k in ("start", "success", "fail"))  # type: ignore[arg-type]
    assert [str(c.url) for c in calls] == [
        "https://hc-ping.test/uuid/start",
        "https://hc-ping.test/uuid",
        "https://hc-ping.test/uuid/fail",
    ]


def test_healthcheck_failure_is_not_fatal() -> None:
    factory, _ = mock_factory(**{"raise": True})
    assert Healthcheck("https://hc-ping.test/x", client_factory=factory).ping("start") is False


# ------------------------------------------------------------------ bundle helpers


def pt(d: int, obs: float, cf: tuple[float, float, float] | None, lag: bool = False) -> SeriesPoint:
    lo, mean, hi = cf if cf else (None, None, None)
    return SeriesPoint(
        date=dt.date(2026, 12, d), observed=obs, cf_low=lo, cf_mean=mean, cf_high=hi,
        is_post=True, is_lag_buffer=lag,
    )  # fmt: skip


def test_national_series_sums_and_combines_bands_in_quadrature() -> None:
    a = SeriesFile([pt(1, 10, (7, 10, 13)), pt(2, 12, (9, 11, 13)), pt(3, 5, None, lag=True)])
    b = SeriesFile([pt(1, 20, (16, 20, 24)), pt(3, 6, None, lag=True)])
    nat = national_series([a, b])
    assert nat is not None
    p1, p3 = nat.root  # only dates every city has
    assert (p1.observed, p1.cf_mean, p1.cf_low, p1.cf_high) == (30, 30, 25, 35)  # sqrt(9+16)=5
    assert (p3.observed, p3.cf_mean, p3.is_lag_buffer) == (11, None, True)
    assert national_series([]) is None


def test_series_window_live_and_historical() -> None:
    live = series_window(GTA6, dt.date(2026, 12, 22), 182)
    assert live.start == dt.date(2026, 5, 21)
    assert live.end == dt.date(2026, 12, 21)  # through yesterday
    assert live.analysis_end == dt.date(2026, 12, 14)  # 7-day lag buffer after this
    hist = series_window(GTAV, dt.date(2026, 12, 22), 182)
    assert hist.end == hist.analysis_end == GTAV.max_end


def test_portal_source_urls() -> None:
    reg = default_cities()
    src = portal_source(reg.get("chicago"))
    assert src is not None
    assert src.url == "https://data.cityofchicago.org/d/ijzp-q8t2"
    for c in reg.cities:
        if c.dataset_ref:
            s = portal_source(c)
            assert s is not None
            assert s.url.startswith("https://")
