"""What a session answers once the proxy refused a page, over a page that only says what it met."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import pytest

from tests.gateway.browser_worker.conftest import HERE, Worker
from web_router.exceptions import PageClosedError
from web_router_gateway.browser_worker.constants import MSG_PROXY_REFUSED

URL = "https://example.com/"


class _Page:
    """The page of a session, and its context."""

    url = URL

    def __init__(self) -> None:
        self.context, self.main_frame, self.frames = self, object(), ()
        self.watching: dict[str, list[Any]] = {}
        self.closed = False

    def on(self, event: str, watch: Any) -> None:
        self.watching.setdefault(event, []).append(watch)

    async def route(self, *_: Any) -> None:
        """Nothing: this page asks for nothing."""

    route_web_socket = goto = route

    def is_closed(self) -> bool:
        return self.closed

    def meets(self, status: int, **headers: str) -> None:
        """Have a navigation of the page answered with ``status``."""
        request = SimpleNamespace(is_navigation_request=lambda: True, frame=self.main_frame)
        named = {name.replace("_", "-"): value for name, value in headers.items()}
        for watch in self.watching.get("response", []):
            watch(SimpleNamespace(status=status, headers=named, request=request))


async def _started(worker: Worker) -> _Page:
    page = _Page()
    await worker.start()
    assert worker.handle.connected is not None
    await worker.handle.connected(page)
    return page


@pytest.mark.parametrize(
    ("headers", "status"), [({"x_smokescreen_error": "denied by rule"}, 403), ({}, 200)], ids=["the proxy", "a site"]
)
async def test_a_page_the_proxy_refused_is_answered_with_the_fixed_message(
    worker: Worker, headers: dict[str, str], status: int
) -> None:
    page = await _started(worker)
    page.meets(407, **headers)
    answer = await worker.post(f"{HERE}/click", {"ref": "e1"})
    assert answer.status_code == status
    if status == 403:
        assert answer.json()["error"] == {"type": "AddressRefused", "detail": MSG_PROXY_REFUSED}


async def test_a_refusal_since_the_last_action_stops_the_next_one_before_it_runs(worker: Worker) -> None:
    page = await _started(worker)
    form = {"text": "hi", "ref": "e1", "submit": True}
    page.meets(407, x_smokescreen_error="denied by rule")
    first = await worker.post(f"{HERE}/type", form)
    assert (first.status_code, worker.handle.calls) == (403, [])
    assert (await worker.post(f"{HERE}/type", form)).status_code == 200, "a refusal is told once"
    page.meets(407, x_smokescreen_error="denied by rule")
    assert (await worker.post(f"{HERE}/goto", {"url": URL})).status_code == 200, "it replaces the refused page"


async def test_a_page_that_was_refused_and_then_closed_is_told_as_closed(worker: Worker) -> None:
    page = await _started(worker)
    page.meets(407, x_smokescreen_error="denied by rule")
    page.closed, worker.handle.raises = True, PageClosedError("local", "session", "click", "it is gone")
    answer = await worker.post(f"{HERE}/click", {"ref": "e1"})
    assert (answer.status_code, answer.json()["error"]["type"]) == (422, "PageClosedError")
