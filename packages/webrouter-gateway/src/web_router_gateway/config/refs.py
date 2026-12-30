"""Secret references: ``env:NAME`` or ``file:/absolute/path``, never the secret itself.

The configuration only ever holds the reference, so printing or exporting it is always safe.
:func:`resolve` reads the secret at the moment a component needs it.
"""

from __future__ import annotations

import os
import re
from collections.abc import Iterable, Mapping
from pathlib import Path
from typing import Annotated

from pydantic import AfterValidator, SecretStr

from web_router_gateway.constants import (
    MSG_BAD_ENV_NAME,
    MSG_BAD_FILE_PATH,
    MSG_ENV_UNSET,
    MSG_FILE_EMPTY,
    MSG_FILE_UNREADABLE,
    MSG_NOT_A_REFERENCE,
    MSG_SECRET_PADDED,
    REF_ENV,
    REF_FILE,
)
from web_router_gateway.errors import GatewayConfigError, read_error_reason

_ENV_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
_SURROGATE = re.compile(r"[\ud800-\udfff]")


def check_reference(text: str) -> str:
    """Accept a well-formed reference unchanged; the errors never quote the text, which may be a secret."""
    if text.startswith(REF_ENV):
        if not _ENV_NAME.fullmatch(text.removeprefix(REF_ENV)):
            raise ValueError(MSG_BAD_ENV_NAME)
    elif text.startswith(REF_FILE):
        if not Path(text.removeprefix(REF_FILE)).is_absolute():
            raise ValueError(MSG_BAD_FILE_PATH)
    else:
        raise ValueError(MSG_NOT_A_REFERENCE)
    return text


SecretRef = Annotated[str, AfterValidator(check_reference)]


def resolve(reference: str, environ: Mapping[str, str] | None = None) -> SecretStr:
    """The secret a reference points to. Raises :class:`GatewayConfigError` naming the variable or file."""
    check_reference(reference)
    if reference.startswith(REF_ENV):
        name = reference.removeprefix(REF_ENV)
        value = (os.environ if environ is None else environ).get(name, "")
        if not value.strip():
            raise GatewayConfigError(MSG_ENV_UNSET.format(name=name))
        return exact(value, name)
    path = Path(reference.removeprefix(REF_FILE))
    try:
        # One trailing newline is how editors and `echo` end a file, not part of the secret.
        value = path.read_text(encoding="utf-8-sig").removesuffix("\n")  # read_text turns CRLF into LF
    except (OSError, UnicodeDecodeError) as exc:
        raise GatewayConfigError(MSG_FILE_UNREADABLE.format(path=path, reason=read_error_reason(exc))) from None
    if not value.strip():
        raise GatewayConfigError(MSG_FILE_EMPTY.format(path=path))
    return exact(value, f"the secret file {path}")


def exact(value: str, source: str) -> SecretStr:
    """Refuse padding rather than strip it: the secret is used exactly as stored, so a stray space is an error."""
    if value != value.strip():
        raise GatewayConfigError(MSG_SECRET_PADDED.format(source=source))
    return SecretStr(value)


def all_utf8(values: Iterable[str]) -> bool:
    """Whether every value is valid UTF-8: Python holds a byte that is not as a surrogate character.

    Searched for rather than encoded, because a ``UnicodeEncodeError`` carries the whole secret.
    """
    return not any(map(_SURROGATE.search, values))
