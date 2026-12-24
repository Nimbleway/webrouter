"""The older names of a router's goal, ``prefer``, and of the router that ranks by one, ``preferred``: each still
works, with a :class:`DeprecationWarning`."""

from __future__ import annotations

import sys
import warnings

from web_router.constants_prefer import MSG_PREFER_DEPRECATED, MSG_PREFERRED_DEPRECATED
from web_router.types_decision import GOAL_OF, OptimizeFor

_OURS = ("web_router", "contextlib")
"""The packages a router is built through: ``contextlib`` runs the block that attaches one built by name."""


def warn_prefer(prefer: object) -> None:
    """Warn, at the first line outside this package, that ``prefer`` is now ``optimize_for``, with the value to use."""
    goal = next((goal for older, goal in GOAL_OF.items() if older == prefer), None)
    if goal is not None:  # an unknown value is refused, and its error names the ones to use
        _warn(MSG_PREFER_DEPRECATED.format(old=prefer, new=goal))


def warn_preferred_router(goal: OptimizeFor) -> None:
    """Warn, as :func:`warn_prefer` does, that the ``preferred`` router is now ``optimize_for``, at ``goal``."""
    _warn(MSG_PREFERRED_DEPRECATED.format(goal=goal))


def _warn(message: str) -> None:
    warnings.warn(message, DeprecationWarning, stacklevel=_callers_level())


def _callers_level() -> int:
    """The ``stacklevel`` that points a warning raised in :func:`_warn` at the caller's own code."""
    level, frame = 1, sys._getframe(1)
    while frame.f_back is not None and frame.f_globals.get("__name__", "").partition(".")[0] in _OURS:
        level, frame = level + 1, frame.f_back
    return level
