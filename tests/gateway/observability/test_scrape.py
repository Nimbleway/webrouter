"""GET /metrics takes the scrape token and nothing else; no Gateway key reads it, and the token opens nothing else."""

from __future__ import annotations

import asyncio
import logging
from pathlib import Path

import pytest

from tests.gateway.observability.conftest import Inner, Reply, Switch, call, stall
from web_router_gateway.auth import Plane, generate
from web_router_gateway.observability import (
    GatewayMetrics,
    MetricsEndpoint,
    Readiness,
    ScrapeAuth,
    scrape,
    with_metrics,
)
from web_router_gateway.observability.metrics import Registry

TOKEN = "scrape-token-for-tests-only"
OTHER = "next-scrape-token-for-tests"
ENVIRON = {"SCRAPE": TOKEN, "SCRAPE_NEXT": OTHER}


def _endpoint(references: tuple[str, ...] = ("env:SCRAPE",), *, enabled: bool = True) -> MetricsEndpoint:
    readiness = Readiness([Switch(up=False).dependency()])
    readiness.mark_ready()
    registry = Registry()
    GatewayMetrics(registry, readiness)
    return MetricsEndpoint(registry, readiness, ScrapeAuth(references, environ=ENVIRON), enabled=enabled)


async def _scrape(endpoint: MetricsEndpoint, *headers: tuple[str, str], inner: Inner | None = None) -> Reply:
    return await call(with_metrics(inner or Inner(), endpoint), "/metrics", headers=headers)


def _refused(reply: Reply) -> None:
    assert reply.status == 401
    assert reply.headers["www-authenticate"].startswith("Bearer")
    assert reply.json()["error"]["code"] == "unauthorized"
    assert reply.headers["x-webrouter-request-id"] == reply.json()["error"]["request_id"]
    assert reply.headers["cache-control"] == "no-store"
    assert b"webrouter_gateway_" not in reply.body


async def test_scrape_token_reads_metrics() -> None:
    reply = await _scrape(_endpoint(), ("Authorization", f"Bearer {TOKEN}"))
    assert reply.status == 200
    assert reply.headers["content-type"].startswith("text/plain; version=0.0.4")
    assert 'webrouter_gateway_phase{phase="ready"} 1' in reply.body.decode()


async def test_a_scrape_refreshes_dependency_state() -> None:
    reply = await _scrape(_endpoint(), ("Authorization", f"bearer {TOKEN}"))
    assert 'webrouter_gateway_dependency_up{dependency="database"} 0' in reply.body.decode()


@pytest.mark.parametrize(
    "headers",
    [
        (),
        (("Authorization", "Bearer wrong-token"),),
        (("Authorization", f"Digest {TOKEN}"),),
        (("Authorization", "Bearer "),),
        (("Authorization", f"Bearer {TOKEN}"), ("Authorization", f"Bearer {TOKEN}")),
        (("Authorization", f"Bearer {TOKEN} "),),
    ],
    ids=["none", "wrong", "other-scheme", "empty", "two-headers", "padded"],
)
async def test_unauthorized_scrapes_are_refused(headers: tuple[tuple[str, str], ...]) -> None:
    _refused(await _scrape(_endpoint(), *headers))


@pytest.mark.parametrize("plane", [Plane.DATA, Plane.ADMIN])
async def test_gateway_keys_never_read_metrics(plane: Plane) -> None:
    _refused(await _scrape(_endpoint(), ("Authorization", f"Bearer {generate(plane).token}")))


async def test_no_token_configured_serves_nothing() -> None:
    reply = await _scrape(_endpoint(()), ("Authorization", f"Bearer {TOKEN}"))
    assert (reply.status, reply.json()["error"]["code"]) == (404, "not_found")


async def test_prometheus_off_serves_nothing() -> None:
    reply = await _scrape(_endpoint(enabled=False), ("Authorization", f"Bearer {TOKEN}"))
    assert reply.status == 404


async def test_two_tokens_rotate_without_a_gap() -> None:
    endpoint = _endpoint(("env:SCRAPE", "env:SCRAPE_NEXT"))
    for token in (TOKEN, OTHER):
        assert (await _scrape(endpoint, ("Authorization", f"Bearer {token}"))).status == 200


async def test_an_unreadable_reference_does_not_block_the_other(caplog: pytest.LogCaptureFixture) -> None:
    endpoint = _endpoint(("env:UNSET_SCRAPE", "env:SCRAPE_NEXT"))
    with caplog.at_level(logging.WARNING):
        assert (await _scrape(endpoint, ("Authorization", f"Bearer {OTHER}"))).status == 200
        _refused(await _scrape(endpoint, ("Authorization", "Bearer guess")))
    assert caplog.text.count("env:UNSET_SCRAPE cannot be read") == 1
    _refused(await _scrape(endpoint, ("Authorization", "Bearer ")))


async def test_a_rewritten_file_secret_rotates_without_a_restart(tmp_path: Path) -> None:
    secret = tmp_path / "scrape"
    secret.write_text(f"{TOKEN}\n", encoding="utf-8")
    endpoint = _endpoint((f"file:{secret}",))
    assert (await _scrape(endpoint, ("Authorization", f"Bearer {TOKEN}"))).status == 200
    secret.write_text(OTHER, encoding="utf-8")
    _refused(await _scrape(endpoint, ("Authorization", f"Bearer {TOKEN}")))
    assert (await _scrape(endpoint, ("Authorization", f"Bearer {OTHER}"))).status == 200


async def test_a_secret_lost_again_is_reported_again(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    secret = tmp_path / "scrape"
    endpoint = _endpoint((f"file:{secret}",))
    with caplog.at_level(logging.WARNING):
        for present in (False, True, False):
            if present:
                secret.write_text(TOKEN, encoding="utf-8")
            else:
                secret.unlink(missing_ok=True)
            await _scrape(endpoint, ("Authorization", f"Bearer {TOKEN}"))
    assert caplog.text.count("cannot be read") == 2


async def test_other_routes_reach_the_listener_app_untouched() -> None:
    inner = Inner()
    app = with_metrics(inner, _endpoint())
    reply = await call(app, "/admin/v1/system", headers=(("Authorization", f"Bearer {TOKEN}"),))
    assert (reply.status, inner.paths) == (299, ["/admin/v1/system"])  # the admin app's own key check decides


async def test_writes_to_metrics_are_refused() -> None:
    reply = await call(
        with_metrics(Inner(), _endpoint()), "/metrics", method="POST", headers=(("Authorization", f"Bearer {TOKEN}"),)
    )
    assert reply.status == 405


async def test_head_on_metrics_sends_headers_only() -> None:
    reply = await call(
        with_metrics(Inner(), _endpoint()), "/metrics", method="HEAD", headers=(("Authorization", f"Bearer {TOKEN}"),)
    )
    assert (reply.status, reply.body) == (200, b"")
    assert int(reply.headers["content-length"]) > 0
    refused = await call(with_metrics(Inner(), _endpoint()), "/metrics", method="HEAD")
    assert (refused.status, refused.body) == (401, b"")


async def test_a_websocket_on_the_metrics_path_reaches_the_listener_app() -> None:
    seen: list[str] = []

    async def inner(scope: dict[str, object], receive: object, send: object) -> None:
        seen.append(str(scope["type"]))

    async def nothing() -> dict[str, object]:
        return {}

    async def ignore(message: object) -> None:
        raise AssertionError(message)

    await with_metrics(inner, _endpoint())({"type": "websocket", "path": "/metrics"}, nothing, ignore)
    assert seen == ["websocket"]


async def test_scrapes_during_a_read_share_it_and_a_valid_token_is_never_refused() -> None:
    auth = ScrapeAuth(("env:SCRAPE",), environ=ENVIRON)
    started, release, daemon = stall(auth)
    first = asyncio.ensure_future(auth.check(f"Bearer {TOKEN}"))
    await asyncio.to_thread(started.wait, 5)
    second = asyncio.ensure_future(auth.check(f"Bearer {TOKEN}"))
    wrong = asyncio.ensure_future(auth.check("Bearer wrong"))
    await asyncio.sleep(0)
    release.set()
    assert (await first, await second, await wrong, daemon) == (True, True, False, [True])


async def test_a_stalled_token_read_answers_503_not_401(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(scrape, "TOKEN_READ_TIMEOUT_SECONDS", 0.05)
    endpoint = _endpoint()
    _, release, _ = stall(endpoint.scrape)
    reply = await call(with_metrics(Inner(), endpoint), "/metrics", headers=(("Authorization", f"Bearer {TOKEN}"),))
    release.set()
    assert (reply.status, reply.json()["error"]["code"], reply.headers["retry-after"]) == (503, "not_ready", "1")
