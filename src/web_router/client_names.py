"""The keywords every routed method takes beside its own options: the vendor names, and the call's goal."""

from __future__ import annotations

from typing import Any, Generic, TypeVar, cast

from web_router.constants import PROVIDER_AUTO
from web_router.routing.contract import OptimizeFor
from web_router.routing.goal import checked_goal
from web_router.types_vendor import VendorNames, vendor_names

_BackendT = TypeVar("_BackendT")


class CallNames(VendorNames[_BackendT], Generic[_BackendT], total=False):
    """The vendor names, and the goal, a routed method takes."""

    optimize_for: OptimizeFor | None
    """What this call puts first: ``balanced``, ``cost``, ``speed`` or ``quality``. It wins over the router's goal."""


def call_names(
    provider: str | _BackendT | None, provider_options: dict[str, Any] | None, names: CallNames[_BackendT]
) -> tuple[str | _BackendT | None, dict[str, Any] | None, OptimizeFor | None]:
    """A routed method's provider and options, as :func:`~.types_vendor.vendor_names` reads them, and its goal.

    Raises:
        TypeError: for both names of one option, or a keyword the method does not take.
        InvalidParameterError: for an ``optimize_for`` that is not one of the four goals.
    """
    vendor = cast("VendorNames[_BackendT]", {name: value for name, value in names.items() if name != "optimize_for"})
    return *vendor_names(provider, provider_options, vendor), checked_goal(names.get("optimize_for"))


def _goal_keyed(params: dict[str, Any], goal: OptimizeFor | None, chain: Any) -> dict[str, Any]:
    """``params``, and on ``auto`` the call's own goal: only there does a goal order anything.

    No key spec knows ``optimize_for``, so such a call bypasses the cache: its goal picks the vendor, and it must
    neither be served nor leave an entry another choice made. A named vendor leaves nothing to order, and ``max``
    asks every member."""
    return {**params, "optimize_for": goal if getattr(chain, "name", None) == PROVIDER_AUTO else None}
