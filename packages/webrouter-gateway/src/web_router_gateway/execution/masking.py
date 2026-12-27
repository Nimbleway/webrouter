"""A call's answer with the credentials its router holds masked, wherever gateway.yaml read them from."""

from __future__ import annotations

import functools
import types
import typing
from collections.abc import Callable
from typing import Annotated, Any, Literal

from pydantic import BaseModel, TypeAdapter, ValidationError
from pydantic_core import PydanticUndefined, to_jsonable_python

from web_router import AsyncWebRouter
from web_router.mcp.masking import configured_masker, masking_too

_Mask = Callable[[Any], Any]


def masked(response: Any, router: AsyncWebRouter) -> Any:
    """``response``, raw payload included, with every credential value ``router`` holds masked, as written and encoded.

    ``router`` is the one this call leased, so its keys are the ones the call used: another caller's, or a key
    replaced since, play no part. The answer's own field names are never masked; every value is, and so is every
    key inside a free-form payload (``raw``, ``extra``, a record), at any depth, as the caller is served it. A
    value that no longer fits its field once masked keeps it only when it is one of the field's fixed choices (a
    ``zone`` named ``news`` is no secret there); any other, a date say, takes the field's default, never itself.
    """
    with masking_too(router._config, router._vendor_credentials):
        return _model(response, configured_masker())


def _model(model: BaseModel, mask: _Mask) -> BaseModel:
    updates = {}
    for name in type(model).model_fields:
        value = getattr(model, name)
        cleaned = _value(type(model), name, value, mask)
        if cleaned is not value:
            updates[name] = cleaned
    return model.model_copy(update=updates) if updates else model


def _value(owner: type[BaseModel], name: str, value: Any, mask: _Mask) -> Any:
    """``value`` masked: a model the field declares is walked; anything else, a model in ``raw`` too, is payload."""
    declared = _models(owner.model_fields[name].annotation)
    if isinstance(value, declared):
        return _model(value, mask)
    if isinstance(value, list | tuple) and declared and all(isinstance(item, declared) for item in value):
        items = [_model(item, mask) for item in value]
        return value if all(a is b for a, b in zip(items, value, strict=True)) else type(value)(items)
    served = to_jsonable_python(value)
    cleaned = mask(served)
    if cleaned == served:
        return value
    try:
        return _adapter(owner, name).validate_python(cleaned)
    except ValidationError:
        return _unfit(owner, name, value)


def _unfit(owner: type[BaseModel], name: str, value: Any) -> Any:
    """What a field holds when its masked value no longer fits it: its value only if a fixed choice, else empty."""
    field = owner.model_fields[name]
    if any(value == choice for choice in _choices(field.annotation)):  # a payload need not hash
        return value
    if field.default is PydanticUndefined and field.default_factory is None:  # a required str, list or dict fits
        raise ValueError(f"{owner.__name__}.{name} has no empty value")  # any mask, so no response model gets here
    return field.get_default(call_default_factory=True, validated_data={})


def _choices(annotation: Any) -> set[Any]:
    """The fixed values ``annotation`` allows: its ``Literal`` values, the only fixed choices an answer has."""
    origin = typing.get_origin(annotation)
    if origin is Annotated:
        return _choices(typing.get_args(annotation)[0])
    if origin in (typing.Union, types.UnionType):
        return set().union(*(_choices(arg) for arg in typing.get_args(annotation)))
    return set(typing.get_args(annotation)) if origin is Literal else set()


def _models(annotation: Any) -> tuple[type[BaseModel], ...]:
    """The models ``annotation`` names, in unions and lists at any depth; ``Any`` names none."""
    if isinstance(annotation, type) and issubclass(annotation, BaseModel):
        return (annotation,)
    return tuple(model for arg in typing.get_args(annotation) for model in _models(arg))


@functools.cache
def _adapter(owner: type[BaseModel], name: str) -> TypeAdapter[Any]:
    annotation: Any = owner.model_fields[name].annotation
    return TypeAdapter(annotation)
