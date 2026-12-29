"""The Gateway's name for a backend is ``vendor``: renamed here, where an answer, a schema or a refusal leaves it.

The library's models and the Gateway's own records still say ``provider``, so nothing stored or signed changes.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from web_router_gateway.api import constants as c
from web_router_gateway.api.registry import ApiCode, ApiError

SOURCES_FIELD = "sources"


def vendor_named(body: dict[str, Any]) -> dict[str, Any]:
    """A copy of ``body`` whose ``provider`` key, and that of each entry in ``sources``, is named ``vendor``."""
    renamed = {c.VENDOR_FIELD if key == c.OLD_VENDOR_FIELD else key: value for key, value in body.items()}
    sources = renamed.get(SOURCES_FIELD)
    if isinstance(sources, list):
        renamed[SOURCES_FIELD] = [vendor_named(one) if isinstance(one, dict) else one for one in sources]
    return renamed


def vendor_schema(schema: dict[str, Any]) -> None:
    """Rename a model schema's ``provider`` property, and its place in ``required``, to ``vendor``."""
    properties: dict[str, Any] = schema.get("properties", {})
    if c.OLD_VENDOR_FIELD not in properties:
        return
    schema["properties"] = {
        c.VENDOR_FIELD if name == c.OLD_VENDOR_FIELD else name: value for name, value in properties.items()
    }
    schema["properties"][c.VENDOR_FIELD]["title"] = c.VENDOR_FIELD.title()
    if "required" in schema:
        schema["required"] = [c.VENDOR_FIELD if name == c.OLD_VENDOR_FIELD else name for name in schema["required"]]


def refuse_old_names(names: Iterable[str]) -> None:
    """Refuse a request that sends ``provider``, saying it is named ``vendor`` now."""
    if c.OLD_VENDOR_FIELD in names:
        message = c.MSG_RENAMED.format(old=c.OLD_VENDOR_FIELD, new=c.VENDOR_FIELD)
        raise ApiError(ApiCode.UNSUPPORTED_PARAMETER, message, {"fields": [c.OLD_VENDOR_FIELD]})


__all__ = ["refuse_old_names", "vendor_named", "vendor_schema"]
