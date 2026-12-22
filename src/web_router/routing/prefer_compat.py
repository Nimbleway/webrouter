"""``prefer``, the older name of a router's goal: it still works, with a :class:`DeprecationWarning`."""

from __future__ import annotations

import sys
import warnings

from web_router.constants_prefer import MSG_PREFER_DEPRECATED
from web_router.types_decision import GOAL_OF

_OURS = ("web_router", "contextlib")
"""The packages a router is built through: ``contextlib`` runs the block that attaches one built by name."""


def warn_prefer(prefer: object) -> None:
    """Warn, at the first line outside this package, that ``prefer`` is now ``optimize_for``, with the value to use."""
    goal = next((goal for older, goal in GOAL_OF.items() if older == prefer), None)
    if goal is not None:  # an unknown value is refused, and its error names the ones to use
        message = MSG_PREFER_DEPRECATED.format(old=prefer, new=goal)
        warnings.warn(message, DeprecationWarning, stacklevel=_callers_level())


def _callers_level() -> int:
    """The ``stacklevel`` that points a warning raised in :func:`warn_prefer` at the caller's own code."""
    level, frame = 1, sys._getframe(1)
    while frame.f_back is not None and frame.f_globals.get("__name__", "").partition(".")[0] in _OURS:
        level, frame = level + 1, frame.f_back
    return level
