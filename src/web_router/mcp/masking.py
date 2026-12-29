"""Masking every configured credential's value out of what the server hands a model.

:func:`~web_router.mcp.redaction.redact` finds a secret by where it sits -- a
field named for one, a key-bearing URL -- so a backend that echoes a key as
``invalid key <KEY>`` or ``Bearer <KEY>`` in plain text would slip past it.
This masks by value instead: every credential set in this process, wherever
it appears, as :func:`~web_router.vendors.masking.mask_answer` masks a
vendor's own, and in the encodings :mod:`~web_router.mcp.masking_forms` covers.
"""

from __future__ import annotations

import json
import os
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any

from pydantic import SecretStr

from web_router.constants import ENV_AGENTCORE_GATEWAY_URL
from web_router.constants_captcha import SOLVER_KEY_VARIABLES
from web_router.constants_mcp_identity import MCP_CALLER_KEYS_CONTEXT
from web_router.constants_vendors import VENDOR_MASK, VENDOR_MASK_INSIDE_MIN
from web_router.exceptions import WebRouterError
from web_router.mcp.env_credentials import credential_variables
from web_router.mcp.hooks_config import HOOK_SECRETS
from web_router.mcp.masking_forms import encoded_pattern, mask_encoded
from web_router.mcp.redaction import secret_field
from web_router.mcp.shaping_fit import render
from web_router.types_captcha import CaptchaSolver
from web_router.vendors.catalog import get_catalog
from web_router.vendors.masking import answer_masker, map_strings, mask

_NOT_SECRET = frozenset({ENV_AGENTCORE_GATEWAY_URL})
"""Variables a file may set that are no secret: AgentCore's gateway URL is an address, signed for with the AWS
credential, and an error about a malformed one must show it."""

CREDENTIAL_SETTINGS = frozenset({"username", "zone"})
"""Provider settings read from a credential variable whose name marks no secret (``OXYLABS_USERNAME``,
``BRIGHTDATA_ZONE``): the server masks those from its environment, so a caller's own are masked too."""

_CALLER_SECRETS: ContextVar[tuple[str, ...]] = ContextVar(MCP_CALLER_KEYS_CONTEXT, default=())


def configured_secrets() -> list[str]:
    """The value of every credential variable set here, less a vendor's settings -- a region like ``us5`` is no secret.

    A setting in :data:`_NOT_SECRET` is not masked, so an error can still show it. Inside :func:`masking_too`,
    the keys a router was given in code are added. Each is listed as set and stripped, since every reader strips it
    before use: a key with the newline of the file it came from is echoed without it.
    """
    names = (credential_variables(secrets_only=True) | SOLVER_KEY_VARIABLES) - _NOT_SECRET | set(HOOK_SECRETS)
    values = (*(os.environ.get(name, "") for name in sorted(names)), *_CALLER_SECRETS.get())
    return [form for value in values if value.strip() for form in dict.fromkeys((value, value.strip()))]


@contextmanager
def masking_too(config: Mapping[str, Mapping[str, Any]], data_api: object = None) -> Iterator[None]:
    """Run the block masking, besides the environment's, every credential field's value in a router's ``config``,
    and every secret in the ``data_api_credentials`` mapping it was given: base64-encoded too, as in a ``Basic`` header.
    """
    token = _CALLER_SECRETS.set((*_secret_values(config), *_data_api_secrets(data_api)))
    try:
        yield
    finally:
        _CALLER_SECRETS.reset(token)


def _secret_values(value: Any, secret: bool = False) -> Iterator[str]:
    """Every non-empty string wrapped as a secret or under a credential field, at any depth.

    ``auto``'s ``members_config`` and ``chain`` nest a provider's own.
    """
    if isinstance(value, Mapping):
        for field, each in value.items():
            yield from _secret_values(each, secret or secret_field(str(field)) or field in CREDENTIAL_SETTINGS)
    elif isinstance(value, list | tuple):
        for each in value:
            yield from _secret_values(each, secret)
    elif isinstance(value, CaptchaSolver):
        yield from _secret_values(value.api_key, True)
    elif isinstance(value, SecretStr):
        yield from _secret_values(value.get_secret_value(), True)  # secret whatever its field is called
    elif secret and isinstance(value, str) and value.strip():  # a blank one is no key, and would mask every space
        yield value


def _data_api_secrets(credentials: object) -> Iterator[str]:
    """Each secret credential in a ``{vendor: {name: value}}`` mapping, as the catalog marks it, not its settings.

    A vendor the catalog lacks has every value masked. A credential source object is not listed: the vendor call
    masks what it reads from one, as written.
    """
    if not isinstance(credentials, Mapping):
        return
    for vendor, values in credentials.items():
        secret = _secret_names(str(vendor))
        for name, value in values.items() if isinstance(values, Mapping) else ():
            if (secret is None or name in secret) and isinstance(value, str) and value.strip():
                yield value


def _secret_names(vendor: str) -> set[str] | None:
    """The credentials the catalog's ``vendor`` masks, or ``None`` for a vendor it lacks."""
    try:
        return get_catalog().vendor(vendor).auth.secret_names()
    except WebRouterError:  # an unknown vendor, or a catalog that cannot load
        return None


def configured_stamp() -> int:
    """What the configured credentials hash to: text masked under the same stamp needs no second pass."""
    return hash(tuple(configured_secrets()))


def mask_configured_text(text: str) -> str:
    """``text`` -- a failure's message -- with every configured credential masked anywhere, however short."""
    secrets = configured_secrets()
    return mask_encoded(mask(text, secrets), encoded_pattern(secrets), VENDOR_MASK)


def mask_configured(value: Any) -> Any:
    """A copy of a payload with every configured credential's value masked, in its values and its keys alike.

    As written and URL-encoded, a short value only as a whole word, as a vendor's answer is masked, so data is
    not mangled; base64-encoded or ``\\u``-escaped only a value long enough not to match ordinary text.
    """
    return configured_masker()(value)


def configured_masker() -> Callable[[Any], Any]:
    """:func:`mask_configured` over the credentials set now, for one answer masked in many parts.

    Listing the credentials reads several hundred variables, so an answer lists them once and not for each part.
    Never keep it for the next answer: a key set, changed or given by another caller since would show.
    """
    secrets = configured_secrets()
    if not secrets:
        return lambda value: value
    plain = answer_masker(secrets)
    encoded = encoded_pattern([secret for secret in secrets if len(secret) >= VENDOR_MASK_INSIDE_MIN])

    def text(item: str) -> str:
        return mask_encoded(plain(item), encoded, VENDOR_MASK)

    return lambda value: map_strings(value, text, keys=True)


def render_masked(payload: Any) -> str:
    """``payload`` as the tool returns it, every configured credential masked.

    A result can carry a failure's text too -- an extract's per-URL error, a job's status detail -- and an object
    renders as its ``str``, so the rendered JSON is what gets masked.
    """
    text = render(payload)
    return render(mask_configured(json.loads(text))) if configured_secrets() else text
