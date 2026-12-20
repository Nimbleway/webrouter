"""/healthz and /readyz through startup and drain: liveness never depends on readiness."""

from __future__ import annotations

from tests.gateway.observability.conftest import Inner, Switch, call
from web_router_gateway.observability import Phase, Readiness, with_probes


async def test_startup_is_live_but_not_ready_until_marked() -> None:
    readiness = Readiness([Switch().dependency()])
    app = with_probes(None, readiness)
    assert (await call(app, "/healthz")).json() == {"status": "ok"}
    starting = await call(app, "/readyz")
    assert (starting.status, starting.json()) == (503, {"status": "starting"})

    readiness.mark_ready()
    ready = await call(app, "/readyz")
    assert (ready.status, ready.json()) == (200, {"status": "ready"})


async def test_startup_runs_no_dependency_check() -> None:
    switch = Switch()
    await call(with_probes(None, Readiness([switch.dependency()])), "/readyz")
    assert switch.runs == 0


async def test_drain_fails_readiness_and_keeps_liveness() -> None:
    readiness = Readiness([Switch().dependency()])
    readiness.mark_ready()
    app = with_probes(None, readiness)
    readiness.drain()
    readiness.drain()  # preStop, then SIGTERM
    draining = await call(app, "/readyz")
    assert (draining.status, draining.json()) == (503, {"status": "draining"})
    assert (await call(app, "/healthz")).status == 200


async def test_drain_is_final() -> None:
    readiness = Readiness()
    readiness.drain()
    readiness.mark_ready()
    assert readiness.phase is Phase.DRAINING
    assert (await call(with_probes(None, readiness), "/readyz")).status == 503


async def test_drain_before_ready_reports_draining() -> None:
    readiness = Readiness()
    readiness.drain()
    assert (await call(with_probes(None, readiness), "/readyz")).json() == {"status": "draining"}


async def test_probes_answer_head_and_refuse_writes() -> None:
    readiness = Readiness()
    readiness.mark_ready()
    app = with_probes(None, readiness)
    head = await call(app, "/readyz", method="HEAD")
    assert (head.status, head.body) == (200, b"")
    refused = await call(app, "/healthz", method="POST")
    assert (refused.status, refused.headers["allow"]) == (405, "GET, HEAD")


async def test_other_paths_reach_the_listener_app() -> None:
    inner = Inner()
    app = with_probes(inner, Readiness())
    assert (await call(app, "/v1/search")).status == 299
    assert (await call(app, "/healthz")).status == 200
    assert inner.paths == ["/v1/search"]


async def test_alone_it_answers_404_for_other_paths() -> None:
    reply = await call(with_probes(None, Readiness()), "/v1/search")
    assert (reply.status, reply.json()["error"]["code"]) == (404, "not_found")


async def test_probe_bodies_say_one_word_and_are_not_cached() -> None:
    readiness = Readiness()
    readiness.mark_ready()
    reply = await call(with_probes(None, readiness), "/readyz")
    assert list(reply.json()) == ["status"]
    assert reply.headers["cache-control"] == "no-store"
    assert reply.headers["content-type"] == "application/json"
