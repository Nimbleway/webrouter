"""The URLs an agent hands the direct tools, screened before anything is sent.

``web_run``'s plans hold to ``url_policy="public_only"`` in the library; the
direct ``extract``, ``browse`` and ``live_data`` tools hold their own URLs to
the same check here, so a page that steers the model cannot have the user's
keyed account hand a vendor a ``file:``, loopback, private or metadata URL.
"""

from __future__ import annotations

import asyncio
import warnings
from collections.abc import Iterable

from web_router._urls import host_of
from web_router.constants_mcp import MCP_MSG_URL_REFUSED
from web_router.constants_urls import MCP_MSG_URL_VALUES_MOVED
from web_router.routing.url_inputs import input_urls
from web_router.routing.url_policy import public_only


def screen(tool: str, urls: object) -> object:
    """``urls`` as the call should send it, once every URL in it is a public http(s) one.

    A string is one URL -- the library takes ``urls="https://..."`` as a list
    of one -- and any other iterable is read once, as the library reads it (a
    mapping by its keys), and handed back as a list so a one-shot iterator is
    not read empty a second time. A value that is not a string is left for the
    library's validation.

    Raises:
        ValueError: naming each refused host and why, before anything is sent.
    """
    if isinstance(urls, str):
        candidates: list[object] = [urls]
    elif isinstance(urls, Iterable):
        urls = candidates = list(urls)
    else:
        candidates = []
    refused = [f"{host_of(url)} ({why})" for url in candidates if isinstance(url, str) and (why := public_only(url))]
    if refused:
        raise ValueError(MCP_MSG_URL_REFUSED.format(tool=tool, refused="; ".join(refused)))
    return urls


async def ascreen(tool: str, urls: object) -> object:
    """:func:`screen` on a worker thread: screening resolves names, which can take seconds."""
    return await asyncio.to_thread(screen, tool, urls)


async def ascreen_inputs(tool: str, inputs: object) -> None:
    """:func:`screen` of every URL among ``inputs`` (:func:`input_urls`), found and screened on a worker thread:
    reading a large input takes a while, and screening resolves names."""
    await asyncio.to_thread(lambda: screen(tool, input_urls(inputs)))


def url_values(inputs: object) -> list[str]:
    """Deprecated: :func:`web_router.routing.url_inputs.input_urls`, which this calls."""
    warnings.warn(MCP_MSG_URL_VALUES_MOVED, DeprecationWarning, stacklevel=2)
    return input_urls(inputs)
