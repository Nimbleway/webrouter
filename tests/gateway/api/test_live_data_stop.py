"""A catalogue read a stop cuts off answers as a run does; any other cancel goes unanswered."""

from __future__ import annotations

import asyncio

import httpx
import pytest

from tests.fixtures.fake_provider.live_data import SOURCE
from tests.gateway.api.test_refusals import refusal
from web_router import AsyncWebRouter
from web_router_gateway.api import constants as c

PATHS = ["/v1/live_data/sources?provider=vendor-a", f"/v1/live_data/sources/{SOURCE}?provider=vendor-a"]


def cancelled(monkeypatch: pytest.MonkeyPatch, *args: str) -> None:
    async def read(*_: object, **__: object) -> None:
        raise asyncio.CancelledError(*args)

    monkeypatch.setattr(AsyncWebRouter, "live_data_sources", read)
    monkeypatch.setattr(AsyncWebRouter, "live_data_source", read)


@pytest.mark.parametrize("path", PATHS)
async def test_a_read_a_stop_cuts_off_answers_503(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch, path: str
) -> None:
    cancelled(monkeypatch, c.CUT_OFF_AT_STOP)
    response = await client.get(path)
    refusal(response, 503, "gateway_stopping")
    assert response.json()["error"]["message"] == c.MSG_STOPPING_READ


@pytest.mark.parametrize("args", [(), ("cancelled by something else",)], ids=["no-message", "other-message"])
async def test_a_read_cancelled_otherwise_goes_unanswered(
    client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch, args: tuple[str, ...]
) -> None:
    cancelled(monkeypatch, *args)
    with pytest.raises(asyncio.CancelledError):
        await client.get(PATHS[0])
