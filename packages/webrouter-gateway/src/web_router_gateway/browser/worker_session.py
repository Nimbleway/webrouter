"""One session on a browser worker, driven over the worker's HTTPS API as the library drives a vendor's browser."""

from __future__ import annotations

import asyncio
import json
import logging
import secrets
import ssl
from collections.abc import Callable
from typing import Any, TypeVar

import httpx
from pydantic import BaseModel, SecretStr, ValidationError

from web_router import BrowserSession
from web_router.exceptions import (
    BrowserActionError,
    BrowserActionTimeoutError,
    ElementNotFoundError,
    NavigationError,
    PageClosedError,
    StaleElementError,
    WebRouterError,
)
from web_router.types import ExtractedDocument
from web_router.types_page import PageSnapshot, PageState, Screenshot
from web_router_gateway.browser import constants as c
from web_router_gateway.browser_worker.actions import ACTIONS
from web_router_gateway.browser_worker.constants import ERROR_BAD_REQUEST, ERROR_REFUSED, WORKER_PORT
from web_router_gateway.config.schema_browser import WORKERS

log = logging.getLogger(__name__)

_Result = TypeVar("_Result", bound=BaseModel)
_KINDS = (
    BrowserActionError,
    BrowserActionTimeoutError,
    ElementNotFoundError,
    NavigationError,
    PageClosedError,
    StaleElementError,
)
_FAILURES: dict[str, type[BrowserActionError]] = {kind.__name__: kind for kind in _KINDS}


class NotTaken(Exception):
    """The worker did not open the session, and says why; another may."""


class _TooLarge(Exception):
    """The answer is longer than any page's should be."""


class WorkerSession:
    """What the library's ``AsyncBrowserHandle`` is to a vendor's session, with the members its table of sessions and
    its page tools use. Each action takes that class's arguments.
    """

    provider = WORKERS
    live_view_url = None

    def __init__(self, address: str, tls: ssl.SSLContext, clock: Callable[[], float]) -> None:
        self.session_id = secrets.token_urlsafe(24)
        # The library lets no page go to it and no answer show it, as with a vendor's address for a session.
        self.cdp_url = f"https://{address}:{WORKER_PORT}"
        self.session = BrowserSession(provider=WORKERS, session_id=self.session_id, cdp_url=SecretStr(self.cdp_url))
        self.released = False
        """Whether it is over. A lost worker counts: no vendor bills for it, and its session ends by itself."""
        self._address, self._clock = address, clock
        self._began = self._answered = clock()
        self._closing: asyncio.Task[None] | None = None
        self._url, self._client = f"{self.cdp_url}/session/{self.session_id}", _client(tls)

    @property
    def lasted(self) -> float:
        """Seconds from the open to the worker's last answer, so none after it was lost."""
        return self._answered - self._began

    async def open(self) -> None:
        """Start the browser.

        Raises:
            NotTaken: it did not start. Were it to start after all, it was told to close, and ends by itself.
        """
        try:
            status, answer = await self._ask("POST", "", {"timeout": c.SESSION_SECONDS}, c.WORKER_OPEN_SECONDS)
        except (httpx.ConnectError, httpx.ConnectTimeout) as exc:
            await self._client.aclose()
            raise NotTaken(f"cannot be reached ({str(exc) or type(exc).__name__})") from exc
        except asyncio.CancelledError:
            await self.release()
            raise
        except Exception as exc:  # also an address no URL can hold
            await self.release()
            raise NotTaken(f"did not answer ({type(exc).__name__}: {str(exc)[: c.MAX_WORKER_ERROR]})") from exc
        if status != 201:
            await self._client.aclose()
            raise NotTaken(f"refused ({_error(answer)[1] or status})")

    async def goto(self, url: str, **options: Any) -> PageState:
        return await self._act("goto", PageState.model_validate_json, url=url, **options)

    async def snapshot(self, **options: Any) -> PageSnapshot:
        return await self._act("snapshot", PageSnapshot.model_validate_json, **options)

    async def click(self, **options: Any) -> PageState:
        return await self._act("click", PageState.model_validate_json, **options)

    async def type(self, text: str, **options: Any) -> PageState:
        return await self._act("type", PageState.model_validate_json, text=text, **options)

    async def press(self, key: str) -> PageState:
        return await self._act("press", PageState.model_validate_json, key=key)

    async def screenshot(self, **options: Any) -> Screenshot:
        return await self._act("screenshot", Screenshot.model_validate_json, **options)

    async def read(self, **options: Any) -> ExtractedDocument:
        return await self._act("read", ExtractedDocument.model_validate_json, **options)

    def on_connect(self, _hook: Any) -> None:
        """Nothing: the worker itself keeps its page to the allowed addresses."""

    async def release(self) -> None:
        """Have the worker close the browser and go away. It ends the session by itself when it cannot be reached."""
        if self._closing is None:
            self._closing = asyncio.create_task(self._close())
        await asyncio.shield(self._closing)

    async def _close(self) -> None:
        try:
            status, _ = await self._ask("DELETE", "", None, c.WORKER_CLOSE_SECONDS)
            if httpx.codes.is_error(status) and status != 404:  # by a 404 the session is already gone
                log.warning(c.LOG_NO_END, self._address, status)
        except httpx.InvalidURL:
            pass  # no worker was ever asked, and the refusal says so
        except Exception as exc:
            log.warning(c.LOG_NO_END, self._address, type(exc).__name__)
        finally:
            self.released = True
            await self._client.aclose()

    async def _act(self, name: str, parse: Callable[[bytes], _Result], **arguments: Any) -> _Result:
        asked = ACTIONS[name].model_construct(**arguments)  # not checked: the worker says what is wrong with it
        seconds = max(asked.seconds(), 0) + c.WORKER_GRACE_SECONDS
        try:
            status, answer = await self._ask("POST", f"/{name}", arguments, seconds)
            if status == 200:
                return parse(answer)
        except _TooLarge:
            raise BrowserActionError(WORKERS, self.session_id, name, c.MSG_LARGE_ANSWER) from None
        except (httpx.HTTPError, TimeoutError, ValidationError) as exc:
            log.warning(c.LOG_WORKER_LOST, self._address, type(exc).__name__)
            raise PageClosedError(WORKERS, self.session_id, name, c.MSG_WORKER_LOST) from None
        error, detail = _error(answer)
        if error == ERROR_REFUSED:
            raise WebRouterError(c.MSG_ADDRESS_REFUSED.format(tool=f"browser_{name}", reason=detail))
        if error == ERROR_BAD_REQUEST:
            raise ValueError(detail)
        if error in _FAILURES:
            raise _FAILURES[error](WORKERS, self.session_id, name, detail)
        raise PageClosedError(WORKERS, self.session_id, name, c.MSG_WORKER_LOST)  # it restarted, or is no worker

    async def _ask(self, method: str, path: str, body: Any, seconds: float) -> tuple[int, bytes]:
        """The worker's answer within ``seconds``, read only so far: a page may have taken the worker over."""
        content = None if body is None else json.dumps(body)
        # Only an open or a close, which have no path, may give up on a worker that is slow to connect.
        limits = httpx.Timeout(None, connect=None if path else c.WORKER_CONNECT_SECONDS)
        asking = self._client.stream(method, self._url + path, content=content, timeout=limits)
        async with asyncio.timeout(seconds), asking as response:
            answer, limit = bytearray(), c.MAX_WORKER_ANSWER if response.is_success else c.MAX_WORKER_ERROR_ANSWER
            async for chunk in response.aiter_raw():  # not unpacked, since a small answer could unpack huge
                answer += chunk
                if len(answer) > limit:
                    break
        if response.status_code != 404:  # which a worker that restarted since, and lost the session, answers
            self._answered = self._clock()
        if response.is_success and len(answer) > limit:
            raise _TooLarge
        return response.status_code, bytes(answer)


def _client(tls: ssl.SSLContext) -> httpx.AsyncClient:
    # Not through the Gateway's outbound proxy, which leads away from the workers.
    return httpx.AsyncClient(verify=tls, trust_env=False, limits=httpx.Limits(keepalive_expiry=c.WORKER_IDLE_SECONDS))


def _error(answer: bytes) -> tuple[str, str]:
    """The type and detail of a worker's error; blank when it is not one."""
    if len(answer) > c.MAX_WORKER_ERROR_ANSWER:
        return "", ""
    try:
        error = json.loads(answer)["error"]
        return str(error["type"]), str(error["detail"])[: c.MAX_WORKER_ERROR]
    except (ValueError, KeyError, TypeError, RecursionError):
        return "", ""
