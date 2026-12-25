"""Deprecated spelling of the ``optimize_for`` router, retained for one release."""

from __future__ import annotations

from typing import cast, get_args

from web_router.constants_prefer import MSG_PREFER_NEEDED, PREFERRED_ROUTER_NAME
from web_router.exceptions import ConfigurationError
from web_router.routing.accuracy import AccuracyLike
from web_router.routing.contract import OptimizeFor, Prefer
from web_router.routing.optimize_for import OptimizeForRouter, ordered
from web_router.routing.prefer_compat import warn_preferred_router
from web_router.routing.route_tools import checked_prefer
from web_router.types_decision import GOAL_OF

__all__ = ["PreferredRouter", "ordered"]


class PreferredRouter(OptimizeForRouter):
    """Orders as :class:`~web_router.OptimizeForRouter` does, warning about the deprecated spelling when built."""

    def __init__(
        self,
        prefer: Prefer | None = None,
        accuracy: AccuracyLike | None = None,
        route_modes: bool | None = None,
        *,
        optimize_for: OptimizeFor | None = None,
    ) -> None:
        """
        Args:
            prefer: ``"cheap"``, ``"fast"`` or ``"accurate"``: the older name of ``optimize_for``.
            accuracy: As :class:`~web_router.OptimizeForRouter` takes it.
            route_modes: As :class:`~web_router.OptimizeForRouter` takes it.
            optimize_for: ``"balanced"``, ``"cost"``, ``"speed"`` or ``"quality"``; it wins over ``prefer``.

        Raises:
            ConfigurationError: for neither goal nor preference, or whatever
                :class:`~web_router.OptimizeForRouter` refuses.
        """
        if optimize_for is None and prefer not in get_args(Prefer):
            raise ConfigurationError(MSG_PREFER_NEEDED.format(got=prefer))
        older = checked_prefer(prefer)  # a misspelled one is refused beside a goal too
        goal = GOAL_OF[older] if optimize_for is None and older is not None else optimize_for
        super().__init__(cast("OptimizeFor", goal), accuracy, route_modes)  # which refuses an unknown one
        self.router_name = PREFERRED_ROUTER_NAME
        warn_preferred_router(self.optimize_for)
