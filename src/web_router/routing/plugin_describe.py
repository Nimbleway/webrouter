"""A router plugin's ``describe()``: its version, the wire schema it speaks, and the router attributes it declares.

Experimental. ``describe()`` answers a JSON object::

    {"schema": 1, "version": "0.3.1", "timeout_s": 0.2,
     "route_tools": [], "route_modes": false, "extra_modes": {"parallel": ["parallel-turbo+fast"]},
     "measured_costs": [{"method": "browse", "provider": "browser-use", "mode": null, "usd": 0.2}]}

Only ``schema`` and ``version`` are required. The rest are the attributes an in-process router declares
(``constants_invoke``), in their JSON form, and are checked by the same code: :mod:`.route_tools`'s checks and the
time limit's (:mod:`._forms`). ``measured_costs`` is a list, since a JSON object cannot be keyed by
``(method, backend, mode)``.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

from web_router.constants_remote import WIRE_SCHEMA_KEY, WIRE_SCHEMA_VERSION
from web_router.constants_router_plugins import (
    PLUGIN_COST_FIELDS,
    PLUGIN_DESCRIBE_COSTS_KEY,
    PLUGIN_DESCRIBE_LISTS,
    PLUGIN_DESCRIBE_TIMEOUT_KEY,
    PLUGIN_DESCRIBE_VERSION_KEY,
    PLUGIN_WHY_COST_TWICE,
    PLUGIN_WHY_COSTS,
    PLUGIN_WHY_NO_VERSION,
    PLUGIN_WHY_NOT_OBJECT,
    PLUGIN_WHY_REFUSED,
    PLUGIN_WHY_SCHEMA,
    PLUGIN_WHY_VERSION,
)
from web_router.exceptions import ConfigurationError
from web_router.routing._forms import _declared_timeout
from web_router.routing.route_tools import (
    checked_extra_modes,
    checked_measured_costs,
    checked_route_modes,
    checked_route_tools,
)


class DescribeError(ValueError):
    """A ``describe()`` answer web-router cannot use; its message completes "has a describe() that ..."."""


@dataclass(frozen=True)
class Description:
    """What a plugin's ``describe()`` declares, checked: the attributes its router carries in process."""

    version: str
    """The plugin's own version."""

    attributes: Mapping[str, Any] = field(default_factory=dict)
    """``timeout_s``, ``route_tools``, ``route_modes``, ``extra_modes`` and ``measured_costs``, those it declares,
    in the form an in-process router declares them."""


def described(answer: object) -> Description:
    """The :class:`Description` a ``describe()`` answer carries.

    Raises:
        DescribeError: for anything but a JSON object of this wire schema with a version, or extras that the
            in-process router checks refuse.
    """
    if not isinstance(answer, Mapping):
        raise DescribeError(PLUGIN_WHY_NOT_OBJECT)
    _check_schema(answer.get(WIRE_SCHEMA_KEY))
    version = answer.get(PLUGIN_DESCRIBE_VERSION_KEY)
    if not isinstance(version, str) or not version.strip():
        raise DescribeError(PLUGIN_WHY_NO_VERSION)
    keys = (PLUGIN_DESCRIBE_TIMEOUT_KEY, *PLUGIN_DESCRIBE_LISTS)
    attributes = {key: answer[key] for key in keys if answer.get(key) is not None}
    if answer.get(PLUGIN_DESCRIBE_COSTS_KEY) is not None:
        attributes[PLUGIN_DESCRIBE_COSTS_KEY] = _costs(answer[PLUGIN_DESCRIBE_COSTS_KEY])
    _check_attributes(attributes)
    return Description(version=version.strip(), attributes=attributes)


def _check_schema(schema: object) -> None:
    if isinstance(schema, bool) or not isinstance(schema, int | float):
        raise DescribeError(PLUGIN_WHY_SCHEMA.format(expected=WIRE_SCHEMA_VERSION))
    if schema != WIRE_SCHEMA_VERSION:
        raise DescribeError(PLUGIN_WHY_VERSION.format(got=schema, expected=WIRE_SCHEMA_VERSION))


def _costs(entries: object) -> dict[tuple[Any, Any, Any], Any]:
    """``measured_costs`` as a router attribute: ``(method, backend, mode)`` to US dollars; the values are checked
    by :func:`~.route_tools.checked_measured_costs`, as any router's are."""
    if not isinstance(entries, list) or not all(
        isinstance(entry, Mapping) and set(entry) == set(PLUGIN_COST_FIELDS) for entry in entries
    ):
        raise DescribeError(PLUGIN_WHY_COSTS)
    method, provider, mode, usd = PLUGIN_COST_FIELDS
    costs: dict[tuple[Any, Any, Any], Any] = {}
    for entry in entries:
        key = (entry[method], entry[provider], entry[mode])
        try:
            if key in costs:
                raise DescribeError(PLUGIN_WHY_COST_TWICE.format(key=key))
            costs[key] = entry[usd]
        except TypeError:  # a list or an object where a name belongs cannot key a cost
            raise DescribeError(PLUGIN_WHY_COSTS) from None
    return costs


class _Declared:
    """An object carrying the declared attributes, so the in-process checks read them as they read a router's."""

    def __init__(self, attributes: Mapping[str, Any]) -> None:
        self.__dict__.update(attributes)


def _check_attributes(attributes: Mapping[str, Any]) -> None:
    declared = _Declared(attributes)
    try:
        _declared_timeout(declared)
        checked_route_tools(None, declared)
        checked_route_modes(None, declared)
        checked_extra_modes(declared)
        checked_measured_costs(declared)
    except ConfigurationError as exc:
        raise DescribeError(PLUGIN_WHY_REFUSED.format(message=str(exc).rstrip("."))) from None
