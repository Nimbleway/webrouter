"""Reading a state a backend reports, for its jobs and its browser sessions."""

from __future__ import annotations

from collections.abc import Mapping
from typing import TypeVar

from web_router.exceptions import ProviderError

_StateT = TypeVar("_StateT")


def translate_state(provider: str, reported: str, states: Mapping[str, _StateT], message: str) -> _StateT:
    """Our state for the one ``provider`` reported.

    Raises:
        ProviderError: for a state ``states`` does not hold.
    """
    try:
        return states[reported]
    except KeyError as exc:
        raise ProviderError(provider, message.format(state=reported)) from exc
