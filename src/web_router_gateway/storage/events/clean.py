"""What an event column may hold: an identifier, a code or a registrable domain, and nothing else.

A value that fails is refused, and the refusal names the field, never the value: a prompt or a
secret passed by mistake must not reach a log through the error that turns it away. Unsalted
hashes are refused too, since one confirms a guessed prompt or URL.
"""

from __future__ import annotations

import re
from collections.abc import Callable

MSG_REFUSED = "{field} must be {shape}; the value was refused and is not shown"

IDENTIFIER = "an identifier of at most 64 letters, digits and . _ : - characters, with no digest-length run"
CODE = "a code of at most 64 lowercase letters, digits and _ . : - characters, with no digest-length run"
DOMAIN = "a lowercase domain name ending in a letter label, with no scheme, port, path or user"

_IDENTIFIER = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,63}")
_CODE = re.compile(r"[a-z0-9][a-z0-9_.:-]{0,63}")
_LABEL = r"(?!-)[a-z0-9-]{1,63}(?<!-)"
_DOMAIN = re.compile(rf"(?=.{{1,253}}$)({_LABEL}\.)+(?=[a-z]){_LABEL}")
# A SHA-1 in hex and longer, or a base64url digest or token, anywhere in the value; a UUID stays an identifier.
_DIGEST = re.compile(r"[A-Za-z0-9_-]{40,}")
BIGINT_MAX = 2**63 - 1

Check = Callable[[str | None, str], str | None]


def refused(field: str, shape: str) -> ValueError:
    return ValueError(MSG_REFUSED.format(field=field, shape=shape))


def identifier(value: str | None, field: str) -> str | None:
    if value is None:
        return None
    if not _IDENTIFIER.fullmatch(value) or _DIGEST.search(value):
        raise refused(field, IDENTIFIER)
    return value


def code(value: str | None, field: str) -> str | None:
    if value is None:
        return None
    if not _CODE.fullmatch(value) or _DIGEST.search(value):
        raise refused(field, CODE)
    return value


def domain(value: str, field: str = "domain") -> str:
    if not _DOMAIN.fullmatch(value):
        raise refused(field, DOMAIN)
    return value


def micros(value: int | None, field: str) -> int | None:
    """A cost or a duration: a whole, non-negative number, or ``None`` when unknown."""
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= BIGINT_MAX:
        raise refused(field, "a whole number from 0 to 2**63 - 1, or None when unknown")
    return value


def kept(check: Check, value: str | None) -> str | None:
    """The value when ``check`` passes it, else ``None``: for a library record, which is cleaned, never refused."""
    try:
        return check(value, "value")
    except ValueError:
        return None
