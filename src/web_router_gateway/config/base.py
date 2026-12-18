"""What every gateway.yaml section shares: unknown keys are errors and a loaded value never changes."""

from __future__ import annotations

from typing import Annotated

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, StringConstraints

from web_router_gateway.constants import MSG_NOT_A_NUMBER

# A short slug, so ids read the same in YAML, the CLI, URLs and logs.
Id = Annotated[str, StringConstraints(pattern=r"^[a-z0-9][a-z0-9_-]{0,62}$")]


def _not_bool(value: object) -> object:
    if isinstance(value, bool):  # pydantic would read YAML `true` as 1
        raise ValueError(MSG_NOT_A_NUMBER)
    return value


NotBool = BeforeValidator(_not_bool)
Count = Annotated[int, NotBool, Field(ge=1)]
Usd = Annotated[float, NotBool, Field(gt=0, allow_inf_nan=False)]
Fraction = Annotated[float, NotBool]


class ReadOnlyDict(dict[str, str]):
    """A dict no caller can change, so a frozen section stays frozen; it still copies and pickles."""

    def _refuse(self, *_: object, **__: object) -> None:
        raise TypeError("a loaded configuration cannot be changed")

    __setitem__ = __delitem__ = __ior__ = clear = pop = popitem = setdefault = update = _refuse  # type: ignore[assignment]

    def __reduce__(self) -> tuple[type[ReadOnlyDict], tuple[dict[str, str]]]:
        return ReadOnlyDict, (dict(self),)


class Section(BaseModel):
    """A frozen, strict section of gateway.yaml."""

    model_config = ConfigDict(extra="forbid", frozen=True)
