"""A call's answer with the credentials its router holds masked, wherever gateway.yaml read them from."""

from __future__ import annotations

from typing import Any

from pydantic import ValidationError

from web_router import AsyncWebRouter
from web_router.mcp.masking import mask_configured, masking_too


def masked(response: Any, router: AsyncWebRouter) -> Any:
    """``response``, raw payload included, with every credential value ``router`` holds masked, as written and encoded.

    ``router`` is the one this call leased, so its keys are the ones the call used: another caller's, or a key
    replaced since, play no part. It masks the JSON the caller is served, so a tuple or an object in a payload
    is masked too. A field with fixed choices keeps its value -- a ``zone`` named ``news`` is no secret there.
    """
    with masking_too(router._config, router._vendor_credentials):
        served = response.model_dump(mode="json")
        cleaned = mask_configured(served)
    if cleaned == served:
        return response
    try:
        return type(response).model_validate(cleaned)
    except ValidationError as error:
        for problem in error.errors():
            _restore(cleaned, served, problem["loc"])
        return type(response).model_validate(cleaned)


def _restore(cleaned: Any, served: Any, loc: tuple[int | str, ...]) -> None:
    """Put ``served``'s value back at ``loc`` in ``cleaned``: only a field that would not validate masked."""
    for step in loc[:-1]:
        cleaned, served = cleaned[step], served[step]
    cleaned[loc[-1]] = served[loc[-1]]
