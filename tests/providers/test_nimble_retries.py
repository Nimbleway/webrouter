"""When the Nimble client tries again and how long it waits, its default limits, and what ``auto`` reads as refused."""

from __future__ import annotations

import email.utils
import time

import httpx
import pytest

from tests.providers._nimble_http_helpers import answers, record_sleeps, search
from web_router.exceptions import ProviderError
from web_router.providers import _nimble_errors
from web_router.providers._chain import nothing_started
from web_router.providers._nimble_base import DEFAULT_TIMEOUT
from web_router.providers._nimble_errors import NimbleConnectionError, NimbleStatusError, retry_delay
from web_router.providers._nimble_http import AsyncNimbleClient, NimbleClient

KINDS = pytest.mark.parametrize("kind", ["sync", "async"])


@pytest.fixture
def slept(monkeypatch: pytest.MonkeyPatch) -> list[float]:
    return record_sleeps(monkeypatch)


@KINDS
@pytest.mark.parametrize("status", [408, 409, 429, 500, 503])
def test_a_retryable_status_is_tried_again(kind: str, status: int, slept: list[float]) -> None:
    handler, seen = answers(httpx.Response(status), httpx.Response(200, json={"ok": True}))

    assert search(kind, handler) == {"ok": True}
    assert (len(seen), len(slept)) == (2, 1)


@KINDS
@pytest.mark.parametrize(("status", "told", "tries"), [(400, None, 1), (503, "false", 1), (400, "true", 3)])
def test_the_should_retry_header_wins_over_the_status(
    kind: str, status: int, told: str | None, tries: int, slept: list[float]
) -> None:
    headers = {"x-should-retry": told} if told else {}
    handler, seen = answers(*[httpx.Response(status, headers=headers) for _ in range(3)])

    with pytest.raises(NimbleStatusError):
        search(kind, handler)

    assert len(seen) == tries


@KINDS
def test_a_dropped_connection_is_tried_again_and_a_retry_after_is_waited(kind: str, slept: list[float]) -> None:
    handler, _ = answers(
        httpx.ConnectError("reset"),
        httpx.Response(429, headers={"retry-after-ms": "1500"}),
        httpx.Response(200, json={}),
    )

    search(kind, handler)

    assert len(slept) == 2
    assert 0.375 <= slept[0] <= 0.5
    assert slept[1] == 1.5


@pytest.mark.parametrize(
    ("asked", "waits"),
    [("0", None), ("-3", None), ("60", 60.0), ("61", None), ("7", 7.0)],
)
def test_a_retry_after_is_waited_only_between_zero_and_sixty_seconds(asked: str, waits: float | None) -> None:
    waited = retry_delay(3, httpx.Headers({"retry-after": asked}))

    assert (waited == waits) if waits is not None else (3.0 <= waited <= 4.0)


def test_a_retry_after_date_is_waited_until_then() -> None:
    date = email.utils.formatdate(time.time() + 10, usegmt=True)

    assert 8.0 <= retry_delay(0, httpx.Headers({"retry-after": date})) <= 10.0


@pytest.mark.parametrize(
    ("retries_taken", "jitter", "waits"), [(0, 0.0, 0.5), (0, 1.0, 0.375), (2, 0.0, 2.0), (9, 0.0, 8.0)]
)
def test_the_backoff_doubles_up_to_eight_seconds_less_a_quarter_of_jitter(
    monkeypatch: pytest.MonkeyPatch, retries_taken: int, jitter: float, waits: float
) -> None:
    monkeypatch.setattr(_nimble_errors, "random", lambda: jitter)

    assert retry_delay(retries_taken, None) == waits


@pytest.mark.parametrize("client_class", [NimbleClient, AsyncNimbleClient])
def test_a_client_s_own_pool_waits_three_minutes_five_to_connect_and_never_follows_a_redirect(
    client_class: type[NimbleClient] | type[AsyncNimbleClient],
) -> None:
    client = client_class()

    assert client.timeout == DEFAULT_TIMEOUT == httpx.Timeout(180, connect=5)
    assert not client._http.follow_redirects


@pytest.mark.parametrize(
    ("pool", "expected"),
    [(httpx.AsyncClient(), DEFAULT_TIMEOUT), (httpx.AsyncClient(timeout=9), httpx.Timeout(9))],
)
def test_a_given_pool_keeps_its_own_timeout_and_one_left_at_httpx_s_default_gets_nimble_s(
    pool: httpx.AsyncClient, expected: httpx.Timeout
) -> None:
    assert AsyncNimbleClient(http_client=pool).timeout == expected


@pytest.mark.parametrize("location", ["/moved", "https://sdk.nimbleway.com/other", "https://www.example.com/"])
async def test_nimble_does_not_follow_redirects_even_if_the_callers_pool_does(location: str) -> None:
    handler, seen = answers(httpx.Response(307, headers={"Location": location}), httpx.Response(200, json={}))
    transport = httpx.MockTransport(handler)

    with httpx.Client(transport=transport, follow_redirects=True) as pool:
        with pytest.raises(NimbleStatusError) as sync_error:
            NimbleClient(api_key="test-key", http_client=pool).search(query="q")
        assert (sync_error.value.status_code, len(seen), pool.follow_redirects) == (307, 1, True)

    handler, seen = answers(httpx.Response(307, headers={"Location": location}), httpx.Response(200, json={}))
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler), follow_redirects=True) as async_pool:
        with pytest.raises(NimbleStatusError) as async_error:
            await AsyncNimbleClient(api_key="test-key", http_client=async_pool).search(query="q")
        assert (async_error.value.status_code, len(seen), async_pool.follow_redirects) == (307, 1, True)


def _failure(original: BaseException) -> ProviderError:
    return ProviderError("nimble", "failed", original=original)


def _status(code: int) -> NimbleStatusError:
    return NimbleStatusError("x", response=httpx.Response(code, request=httpx.Request("POST", "https://x")), body=None)


def _unanswered(cause: Exception) -> NimbleConnectionError:
    error = NimbleConnectionError(httpx.Request("POST", "https://x"))
    error.__cause__ = cause
    return error


@pytest.mark.parametrize(
    ("original", "refused"),
    [
        (_status(401), True),
        (_status(429), True),
        (_status(502), False),
        (_unanswered(httpx.ConnectError("refused")), True),
        (_unanswered(httpx.ConnectTimeout("slow")), True),
        (_unanswered(httpx.ReadError("dropped")), False),
    ],
)
def test_auto_moves_on_only_past_a_nimble_refusal_or_a_request_that_never_left(
    original: BaseException, refused: bool
) -> None:
    assert nothing_started(_failure(original)) is refused
