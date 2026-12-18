"""The installed package's public API, as names a later change must keep: what ``check.py`` compares.

Every name in ``web_router.__all__`` maps to its members: an exception to its base classes, a pydantic model
to its fields, an enum to its members, any other class to its public methods and their parameters, a function
to its parameters. Adding a member is a note; losing one fails the check.
"""

from __future__ import annotations

import enum
import inspect
from typing import Any

from _shared import emit
from pydantic import BaseModel

import web_router

_MODEL_ATTRS = frozenset(dir(BaseModel))


def _parameters(prefix: str, function: Any) -> list[str]:
    try:
        signature = inspect.signature(function)
    except (TypeError, ValueError):
        return [prefix]
    return [prefix, *(f"{prefix}.{name}" for name in signature.parameters if name not in ("self", "cls"))]


def _class_members(cls: type) -> list[str]:
    if issubclass(cls, BaseException):
        return [f"base:{base.__name__}" for base in cls.__mro__[1:] if base is not object]
    if issubclass(cls, enum.Enum):
        return [f"member:{member.name}" for member in cls]
    members = [f"field:{name}" for name in cls.model_fields] if issubclass(cls, BaseModel) else []
    for name in dir(cls):
        if name.startswith("_") or (issubclass(cls, BaseModel) and name in _MODEL_ATTRS):
            continue
        attribute = inspect.getattr_static(cls, name)
        if isinstance(attribute, (staticmethod, classmethod)):
            attribute = attribute.__func__
        if inspect.isfunction(attribute):
            members += _parameters(f"method:{name}", attribute)
        elif isinstance(attribute, property):
            members.append(f"property:{name}")
    return members


def members(value: Any) -> list[str]:
    if inspect.isclass(value):
        return sorted(set(_class_members(value)))
    if callable(value):
        return sorted(_parameters("call", value))
    return []


def main() -> None:
    emit({"api": {name: members(getattr(web_router, name)) for name in sorted(web_router.__all__)}})


if __name__ == "__main__":
    main()
