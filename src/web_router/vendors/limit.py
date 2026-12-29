"""The limit on the endpoints a catalog search returns: one rule, read by the library and by the MCP tool."""

from __future__ import annotations

from web_router.constants_vendors import MSG_VENDOR_FIND_LIMIT, MSG_VENDOR_FIND_LIMIT_KIND
from web_router.exceptions_typed import InvalidParameterError


def is_find_limit(value: object) -> bool:
    """Whether ``value`` is a count of endpoints to return: a whole number of 1 or more, and not a bool."""
    return isinstance(value, int) and not isinstance(value, bool) and value >= 1


def refused_limit(value: object) -> str:
    """A refused limit as the error names it: a number as written, anything else by its type alone.

    The type is matched exactly, so a subclass with a ``repr`` of its own is named by type too.
    """
    if type(value) in (int, float, bool):
        return repr(value)
    return MSG_VENDOR_FIND_LIMIT_KIND.format(kind=type(value).__name__)


def check_find_limit(limit: int | None) -> None:
    """Refuse a ``limit`` that is neither ``None`` nor a count, before the catalog is searched.

    Raises:
        InvalidParameterError: naming ``limit``, for a value that is not a whole number of 1 or more.
    """
    if limit is not None and not is_find_limit(limit):
        raise InvalidParameterError("limit", MSG_VENDOR_FIND_LIMIT.format(got=refused_limit(limit)))
