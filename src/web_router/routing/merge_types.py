"""What the merge rule answers: :class:`Merged`, its :class:`MergeNotes`, and why a decision was set aside.

Experimental. Apart from :mod:`.merge` so each stays small.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any, Literal

from web_router._urls import shown
from web_router.constants_merge import MSG_UNKNOWN_ID, ROUTER_EMPTY, ROUTER_TIMEOUT
from web_router.constants_params import PARAMS_SOURCE_ROUTER
from web_router.routing.attempt_hooks import refused
from web_router.routing.contract import ToolName, candidate_id
from web_router.routing.merge_urls import hide_urls

FallbackReason = Literal["router_timeout", "router_error", "router_invalid"]
"""Why the static order was used instead of a decision."""


@dataclass(frozen=True, kw_only=True)
class MergeNotes:
    """How a decision was merged: what the decision record carries, and what of the decision was set aside."""

    ranked: tuple[str, ...] = ()
    """The router's ranking for the method, as candidate ids, unknown ones left out."""

    merged: tuple[str, ...] = ()
    """The order to try, as candidate ids."""

    excluded: Mapping[str, str] = field(default_factory=dict)
    """The candidates the router excluded, each with its reason."""

    ignored: Mapping[str, str] = field(default_factory=dict)
    """What of the decision was set aside, and why: an unknown id, an option as ``tool.key``, the exclusions."""

    fallback: FallbackReason | None = None
    """Why the static order was used instead of the decision; ``None`` when the decision was merged."""

    empty: bool = False
    """The router answered with a well-formed decision that decides nothing: the static order, and no failure."""

    reason: str | None = None
    """The router's own reason. Here, as in ``excluded``, any URL in a router's words shows as its scheme and host."""


@dataclass(frozen=True, kw_only=True)
class Merged:
    """A decision merged: the method to call, the backends to try in order, and the options a router set."""

    tool: ToolName
    providers: tuple[str, ...]
    """Backend names, in the order to try them."""

    params: Mapping[str, Any]
    """The router's options that passed every check. Empty, the caller's options and the budget's mapping apply.

    URLs are kept whole here, to be called with; the record and the ``repr`` show only their scheme and host."""

    notes: MergeNotes

    def __repr__(self) -> str:
        params = self.record()["params"] or {}
        return f"Merged(tool={self.tool!r}, providers={self.providers!r}, params={params!r}, notes={self.notes!r})"

    def record(self) -> dict[str, Any]:
        """The :class:`~web_router.DecisionRecord` fields the merge fills."""
        notes = self.notes
        return {
            "ranked": list(notes.ranked) or None,
            "merged": list(notes.merged),
            "excluded": dict(notes.excluded) or None,
            "ignored": dict(notes.ignored) or None,
            "reason": notes.fallback or (ROUTER_EMPTY if notes.empty else notes.reason),
            "router_timeout": True if notes.fallback == ROUTER_TIMEOUT else None,
            "params": shown(self.params) or None,
            "params_source": PARAMS_SOURCE_ROUTER if self.params else None,
        }


def settled(
    tool: ToolName,
    ranked: Sequence[str],
    providers: tuple[str, ...],
    excluded: Mapping[str, str],
    params: Mapping[str, Any],
    ignored: Mapping[str, str],
    reason: str | None,
) -> Merged:
    """The merged decision, its notes in candidate ids, and every URL in what the router wrote cut to its host."""
    notes = MergeNotes(
        ranked=tuple(candidate_id(tool, p) for p in ranked),
        merged=tuple(candidate_id(tool, p) for p in providers),
        excluded=excluded,
        ignored={hide_urls(key): hide_urls(why) for key, why in ignored.items() if not _unoffered(key, why)},
        reason=hide_urls(reason),
    )
    return Merged(tool=tool, providers=providers, params=params, notes=notes)


def _unoffered(key: str, why: str) -> bool:
    """Whether ``key`` is an id the router named that an ``admit`` refused (:mod:`.attempt_hooks`), so the record,
    which names it nowhere, leaves it out; any other id outside the candidates is still noted."""
    return why == MSG_UNKNOWN_ID.format(id=key) and refused(key)
