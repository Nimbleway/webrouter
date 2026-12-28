"""Policy validation errors with every caller-written value left out: only where each error sits and why."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ValidationError
from pydantic_core import PydanticCustomError

from web_router.constants_governance import MSG_UNKNOWN_FIELD

UNKNOWN_FIELD = "<unknown field>"
_UNKNOWN_TYPE = "unknown_field"
"""An unknown field already rewritten by the model it was given to, which an enclosing model leaves alone."""


def redacted(error: ValidationError, model: type[BaseModel]) -> ValidationError:
    """``error`` with each rejected input dropped, which may be a URL with a credential: only paths and reasons.

    An unknown field's name, which the caller wrote, is hidden too; its error names the fields ``model`` takes.
    """
    lines = [_line(line, model) for line in error.errors()]
    return ValidationError.from_exception_data(error.title, lines, hide_input=True)  # type: ignore[arg-type]


def _line(error: Any, model: type[BaseModel]) -> dict[str, Any]:
    loc: tuple[int | str, ...] = error["loc"]
    if error["type"] == "extra_forbidden":
        fields = ", ".join(sorted(model.model_fields))
        unknown = PydanticCustomError(_UNKNOWN_TYPE, MSG_UNKNOWN_FIELD.format(fields=fields))
        return {"type": unknown, "loc": (*loc[:-1], UNKNOWN_FIELD), "input": None}
    return {"type": PydanticCustomError(error["type"], error["msg"]), "loc": loc, "input": None}
