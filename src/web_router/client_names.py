"""The keywords every routed method takes beside its own options: vendor names, its goal and its retry key."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Generic, TypeVar

from web_router.constants import PROVIDER_AUTO
from web_router.constants_gateway import MSG_RETRY_KEY_NEEDS_GATEWAY, RETRY_KEY
from web_router.exceptions import ConfigurationError
from web_router.routing.contract import OptimizeFor
from web_router.routing.goal import checked_goal
from web_router.types_vendor import VendorNames, vendor_names

_BackendT = TypeVar("_BackendT")


class CallNames(VendorNames[_BackendT], Generic[_BackendT], total=False):
    """The vendor names, and the goal, a routed method takes."""

    optimize_for: OptimizeFor | None
    """What this call puts first: ``balanced``, ``cost``, ``speed`` or ``quality``. It wins over the router's goal."""


class WebCallNames(CallNames[_BackendT], Generic[_BackendT], total=False):
    """The :class:`CallNames`, and the retry key of a call a Gateway can serve."""

    idempotency_key: str | None
    """In Gateway mode, sent as ``Idempotency-Key``: the Gateway never pays twice for a call whose key it remembers."""


class LiveDataNames(VendorNames[_BackendT], Generic[_BackendT], total=False):
    """The vendor names, and the retry key, ``live_data`` takes."""

    idempotency_key: str | None
    """As for :class:`WebCallNames`."""


def without_retry_key(names: Mapping[str, Any]) -> Any:
    """A direct call's ``names`` without its retry key, which only a Gateway can honour.

    Raises:
        ConfigurationError: for a key: ignored, it would leave the caller to think a repeat is free.
    """
    if names.get(RETRY_KEY) is not None:
        raise ConfigurationError(MSG_RETRY_KEY_NEEDS_GATEWAY)
    return {name: value for name, value in names.items() if name != RETRY_KEY}


def call_names(
    provider: str | _BackendT | None, provider_options: dict[str, Any] | None, names: CallNames[_BackendT]
) -> tuple[str | _BackendT | None, dict[str, Any] | None, OptimizeFor | None]:
    """A routed method's provider and options, as :func:`~.types_vendor.vendor_names` reads them, and its goal.

    Raises:
        TypeError: for both names of one option, or a keyword the method does not take.
        ConfigurationError: for a retry key, on this router that calls no Gateway.
        InvalidParameterError: for an ``optimize_for`` that is not one of the four goals.
    """
    vendor = without_retry_key(names)
    goal = vendor.pop("optimize_for", None)
    return *vendor_names(provider, provider_options, vendor), checked_goal(goal)


def _goal_keyed(params: dict[str, Any], goal: OptimizeFor | None, chain: Any) -> dict[str, Any]:
    """``params``, and on ``auto`` the call's own goal: only there does a goal order anything.

    No key spec knows ``optimize_for``, so such a call bypasses the cache: its goal picks the vendor, and it must
    neither be served nor leave an entry another choice made. A named vendor leaves nothing to order, and ``max``
    asks every member."""
    return {**params, "optimize_for": goal if getattr(chain, "name", None) == PROVIDER_AUTO else None}
