"""Names and messages for a router's preference and its accuracy scores (:mod:`web_router.routing.accuracy`)."""

from __future__ import annotations

OPTIMIZE_FOR_ROUTER_NAME = "optimize_for"
"""The built-in router that orders every call's backends by its goal: cost, speed or quality."""

PREFERRED_ROUTER_NAME = "preferred"
"""The deprecated name of the ``optimize_for`` router, retained for one release."""

MSG_PREFERRED_DEPRECATED = (
    "the preferred router is deprecated and will be removed in the following release: "
    "use OptimizeForRouter({goal!r}), or router='optimize_for' with router_config={{'optimize_for': {goal!r}}}."
)

MSG_PREFER_DEPRECATED = "prefer={old!r} is deprecated and will be removed: use optimize_for={new!r}."

WHY_OPTIMIZE_FOR = "takes {known}; got {got!r}"
MSG_OPTIMIZE_FOR = f"optimize_for {WHY_OPTIMIZE_FOR}."

PREFERRED_TIMEOUT_S = 1.0
"""How long the ``optimize_for`` router may take: it only sorts, in this process, so the default 50 ms would run out
only on a machine too busy to start it, and the call would lose the goal it asked for."""

PREFERRED_REASON = "{goal} first"
"""The ``optimize_for`` router's reason, by its goal: ``"cost first"``."""

BALANCED_REASON = "balanced: the default order"
"""The ``optimize_for`` router's reason at ``optimize_for="balanced"``, which ranks no backend."""

MSG_PREFER_NEEDED = (
    "the preferred router takes optimize_for='balanced', 'cost', 'speed' or 'quality' "
    "(or prefer='cheap', 'fast' or 'accurate'); got {got!r}."
)

MSG_ACCURATE_NEEDS_SCORES = (
    "accuracy= holds no scores, and a call at optimize_for='quality' ranks by them: pass a mapping of method to "
    "{vendor: score}, or a path to that JSON, or leave accuracy= unset for the shipped scores."
)

MSG_SCORES_UNUSED = (
    "the preferred router at prefer={prefer!r} never reads accuracy scores: pass accuracy= only with prefer='accurate'."
)
"""No longer raised: the router takes scores at any goal. Kept because it was public."""

MSG_ACCURACY_FILE = "accuracy= could not read {path!r} as JSON: {why}."

MSG_ACCURACY_SHAPE = "accuracy= takes {{method: {{vendor or vendor:mode: score}}}}; got {got!r} at {where}."

MSG_ACCURACY_METHOD = "accuracy= names {got!r}, not a routed method; known: {known}."

MSG_ACCURACY_PROVIDER = "accuracy= names {got!r} for {method}, not one of its backends."

MSG_ACCURACY_MODE = "accuracy= names mode {got!r} for {provider}, which {why}."

MSG_ACCURACY_MODE_SPELLING = "is spelled {canonical!r}"

MSG_ACCURACY_MODE_UNKNOWN = "it does not offer"

MSG_ACCURACY_SCORE = "accuracy= scores {key!r} for {method} at {got!r}: a score is a finite number from 0 to 1."

RENAMED_ROUTER_MESSAGES = r"prefer=|the preferred router is deprecated|cheapest_first is deprecated"
"""Matches the start of each warning about an older name of a router or its goal."""
