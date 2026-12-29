"""What an event column may hold: an identifier, a code or a registrable domain, and nothing else.

A value that fails is refused, and the refusal names the field, never the value: a prompt or a
secret passed by mistake must not reach a log through the error that turns it away. Unsalted
hashes are refused too, since one confirms a guessed prompt or URL.
"""

from __future__ import annotations

import re
from collections.abc import Callable
from typing import Any

MSG_REFUSED = "{field} must be {shape}; the value was refused and is not shown"
_NO_DIGEST = "with no run of 40 letters and digits and no mixed-case token of 40 or more characters"

IDENTIFIER = f"an identifier of at most 64 letters, digits and . _ : - characters, {_NO_DIGEST}"
CODE = f"a code of at most 64 lowercase letters, digits and _ . : - characters, {_NO_DIGEST}"
DOMAIN = "a lowercase domain name ending in a letter label, with no scheme, port, path, user or label of 40+ characters"

_IDENTIFIER = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.:-]{0,63}")
_CODE = re.compile(r"[a-z0-9][a-z0-9_.:-]{0,63}")
_LABEL = r"(?!-)[a-z0-9-]{1,63}(?<!-)"
_DOMAIN = re.compile(rf"(?=.{{1,253}}$)({_LABEL}\.)+(?=[a-z]){_LABEL}")
# A SHA-1 in hex and longer, or a base64 digest: 40 letters and digits with no separator between them.
_DIGEST = re.compile(r"[A-Za-z0-9]{40,}")
# A base64url token: 40 or more of its characters, mixing cases and digits, with a 16-character
# stretch free of - and _. A long name stays an identifier, its words short and set apart.
_TOKEN_RUN = re.compile(r"[A-Za-z0-9_-]{40,}")
_TOKEN_STRETCH = re.compile(r"[A-Za-z0-9]{16,}")
# A domain label of 40 or more characters, which a hash or token in a subdomain would need.
_LONG_LABEL = re.compile(r"[a-z0-9-]{40,}")
BIGINT_MAX = 2**63 - 1
INTEGER_MAX = 2**31 - 1

Check = Callable[[Any, str], object]


def _holds_digest(value: str) -> bool:
    """A digest or token anywhere in the value; a UUID, with or without a prefix, is neither."""
    return bool(_DIGEST.search(value)) or any(_is_token(run) for run in _TOKEN_RUN.findall(value))


def _is_token(run: str) -> bool:
    mixed = any(c.isupper() for c in run) and any(c.islower() for c in run) and any(c.isdigit() for c in run)
    return mixed and bool(_TOKEN_STRETCH.search(run))


def refused(field: str, shape: str) -> ValueError:
    return ValueError(MSG_REFUSED.format(field=field, shape=shape))


def identifier(value: str | None, field: str) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str) or not _IDENTIFIER.fullmatch(value) or _holds_digest(value):
        raise refused(field, IDENTIFIER)
    return value


def code(value: str | None, field: str) -> str | None:
    if value is None:
        return None
    if not isinstance(value, str) or not _CODE.fullmatch(value) or _holds_digest(value):
        raise refused(field, CODE)
    return value


def domain(value: str, field: str = "domain") -> str:
    """Check the shape only: the caller reduces a host to its registrable domain with a public-suffix list."""
    if not _DOMAIN.fullmatch(value) or _LONG_LABEL.search(value):
        raise refused(field, DOMAIN)
    return value


def micros(value: int | None, field: str) -> int | None:
    """A cost or a duration: a whole, non-negative number, or ``None`` when unknown."""
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= BIGINT_MAX:
        raise refused(field, "a whole number from 0 to 2**63 - 1, or None when unknown")
    return value


def position(value: int | None, field: str) -> int | None:
    """An index into the attempts, which an ``INTEGER`` column holds: 0 to 2**31 - 1, or ``None``."""
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value <= INTEGER_MAX:
        raise refused(field, "a whole number from 0 to 2**31 - 1, or None")
    return value


def required(check: Check) -> Check:
    """``check``, refusing ``None`` too: for a field whose column is ``NOT NULL``."""

    def checked(value: Any, field: str) -> object:
        if value is None:
            raise refused(field, "given; it may not be None")
        return check(value, field)

    return checked
