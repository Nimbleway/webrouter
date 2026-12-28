"""Bay as a policy hook: each call's input and its results posted to Bay, and Bay's answer obeyed.

Turn it on in code with ``WebRouter(hooks=[BayHook.from_env()])``. The MCP server turns it on itself when
``BAY_URL`` and ``BAY_API_KEY`` are set. Each check is one POST on the ``remote`` router's rules
(:mod:`.routing.decider_http`). A check Bay does not decide refuses the call, or lets it through with a warning
when ``fail_open`` is true; a 401, 403 or 404 stops it either way.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from web_router._environment import env_value
from web_router._urls import host_of
from web_router.constants_bay import (
    BAY_CALLER_LIBRARY,
    BAY_DENY,
    BAY_NO_DECISION,
    BAY_PRODUCT,
    BAY_PRODUCT_OTHER,
    BAY_TIMEOUT_S,
    ENV_BAY_API_KEY,
    ENV_BAY_URL,
    MSG_BAY_BOTH,
    MSG_BAY_KEY,
    MSG_BAY_URL,
)
from web_router.exceptions import ConfigurationError
from web_router.exceptions_policy import PolicyError
from web_router.hooks import PolicyCall, no_decision
from web_router.hooks_bay_http import ask
from web_router.hooks_bay_results import checked_data
from web_router.routing.decider_http import Endpoint
from web_router.routing.remote_config import load_httpx, request_headers, visible_ascii
from web_router.routing.remote_url import checked_url


@dataclass(frozen=True)
class BayHook:
    """Where checks go, the key they carry, the caller every check names, and whether no decision lets a call by."""

    target: Endpoint
    key: str = field(repr=False)
    caller: dict[str, str]
    fail_open: bool

    @classmethod
    def from_env(cls, caller: dict[str, str] | None = None, *, fail_open: bool = False) -> BayHook:
        """The hook ``BAY_URL`` and ``BAY_API_KEY`` describe.

        Raises:
            ConfigurationError: for either one unset, a URL :func:`.checked_url` refuses, or a key no header can
                carry. No message echoes either value.
        """
        url, key = env_value(ENV_BAY_URL), env_value(ENV_BAY_API_KEY)
        if not url or not key:
            raise ConfigurationError(MSG_BAY_BOTH)
        httpx = load_httpx()
        try:
            url = checked_url(url, httpx, field=ENV_BAY_URL)
        except ConfigurationError:
            raise ConfigurationError(MSG_BAY_URL) from None
        if not visible_ascii(key):
            raise ConfigurationError(MSG_BAY_KEY)
        target = Endpoint(url, host_of(url), httpx.URL(url).host, BAY_TIMEOUT_S, request_headers(key), httpx)
        return cls(target, key, caller or dict(BAY_CALLER_LIBRARY), fail_open)

    async def before_call(self, call: PolicyCall) -> None:
        """Ask Bay about the call's input; its results check sends the same request id."""
        verdicts = await ask(self, "query", _product(call.method), call.id, {"input": call.data})
        refused = [item for item in verdicts if isinstance(item, dict) and item.get("decision") == BAY_DENY]
        if refused:
            raise PolicyError(refused[0].get("reason"))  # an explicit deny holds, even on an item
        if verdicts:
            no_decision(self, BAY_NO_DECISION)  # other item verdicts are not a decision on a query

    async def after_call(self, call: PolicyCall, response: dict[str, Any]) -> dict[str, Any] | None:
        """``response`` without the items Bay denied, or ``None`` when it denied none."""
        return await checked_data(self, _product(call.method), call.id, response)


def _product(method: str) -> str:
    return BAY_PRODUCT.get(method, BAY_PRODUCT_OTHER)


__all__ = ["BayHook"]
