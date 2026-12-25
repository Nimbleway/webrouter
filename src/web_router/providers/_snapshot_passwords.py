"""A page's snapshot tree without what its password fields hold.

The tree is read first and the page asked afterwards what its fields hold. A
field shows its text only when the page gave that text for a field that is no
password, so whatever changed or could not be asked in between is hidden.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import re
import time
from collections.abc import Iterator
from typing import TYPE_CHECKING

from web_router.constants import BROWSER_ARIA_REF_SELECTOR, BROWSER_REF_PATTERN, MS_PER_SECOND
from web_router.constants_snapshot import (
    BROWSER_FIELD_ROLES,
    BROWSER_FIELDS_JS,
    BROWSER_FRAME_SECONDS,
    BROWSER_HIDDEN_VALUE,
    BROWSER_LINE_PATTERN,
    BROWSER_PLACEHOLDER_PREFIX,
    BROWSER_SHORT_PASSWORD_CHARS,
    LOG_SNAPSHOT_FRAME_SILENT,
)

if TYPE_CHECKING:
    from playwright.async_api import Page as AsyncPage
    from playwright.sync_api import Page

    Fields = list[tuple[str, str, bool, bool]]

_LOG = logging.getLogger(__name__)
_LINE = re.compile(BROWSER_LINE_PATTERN)
_REF = re.compile(BROWSER_REF_PATTERN)
_ESCAPE = re.compile(r"\\x([0-9a-f]{2})|\\.")
_DROPPED = re.compile(r"[\u200b\u00ad]")  # Playwright prints a name without these
_BLANK = re.compile(r"[\s\u200b\u00ad\ufeff]+")


def hide_passwords(page: Page, tree: str, seconds: float) -> str:
    """``tree``, just read from ``page``, without what its password fields hold.

    The frames in the page have ``seconds`` between them to answer.
    """
    fields: Fields = []
    until = time.monotonic() + seconds
    with _hidden_if_silent():
        fields += page.evaluate(BROWSER_FIELDS_JS)
        for ref in _fields_in_frames(tree):
            frame = page.locator(BROWSER_ARIA_REF_SELECTOR.format(ref=ref))
            left = min(BROWSER_FRAME_SECONDS, until - time.monotonic()) * MS_PER_SECOND
            fields += frame.evaluate(BROWSER_FIELDS_JS, timeout=max(1, left))  # 0 would be no limit
    return _hide(tree, fields)


async def ahide_passwords(page: AsyncPage, tree: str, seconds: float) -> str:
    """:func:`hide_passwords` over Playwright's async API, asking the frames together."""
    fields: Fields = []

    async def ask(ref: str) -> None:
        with _hidden_if_silent():
            frame = page.locator(BROWSER_ARIA_REF_SELECTOR.format(ref=ref))
            left = min(BROWSER_FRAME_SECONDS, seconds) * MS_PER_SECOND
            fields.extend(await frame.evaluate(BROWSER_FIELDS_JS, timeout=left))

    with _hidden_if_silent():
        fields.extend(await page.evaluate(BROWSER_FIELDS_JS))
    await asyncio.gather(*(ask(ref) for ref in _fields_in_frames(tree)))
    return await asyncio.to_thread(_hide, tree, fields)


@contextlib.contextmanager
def _hidden_if_silent() -> Iterator[None]:
    """Let a frame fail to answer: a field nothing is known about is hidden."""
    try:
        yield
    except Exception as error:
        _LOG.debug(LOG_SNAPSHOT_FRAME_SILENT, type(error).__name__)


def _fields_in_frames(tree: str) -> list[str]:
    """The ref of one field in each frame that has any, leaving out the page itself.

    Refs in one frame share what comes before their ``e``, and a tree starts in the page itself.
    """
    first: dict[str, str] = {}
    for line in tree.split("\n"):
        if ref := _REF.search(line):
            found = _LINE.match(line)
            if not first or (found and found["role"] in BROWSER_FIELD_ROLES):
                first.setdefault(ref[1].rpartition("e")[0], ref[1])
    return list(first.values())[1:]


def _hide(tree: str, fields: Fields) -> str:
    """``tree`` without the passwords in ``fields``, and without the text of any field they do not list."""
    passwords = {_bare(text) for alone, drawn, secret, _ in fields if secret for text in (alone, drawn)}
    shown = {_bare(drawn) for _, drawn, secret, _ in fields if not secret}
    in_names = {_BLANK.sub(" ", _DROPPED.sub("", text)).strip() for text, _, _, named in fields if named}
    lines, below_placeholder = [], False
    for line in tree.split("\n"):
        found = _LINE.match(line)
        if found and found["text"] is not None:
            text = _plain(found["text"])
            unlisted = (below_placeholder or found["role"] in BROWSER_FIELD_ROLES) and _bare(text) not in shown
            if unlisted or _bare(text) in passwords:
                line = f"{line[: found.start('text')]}{BROWSER_HIDDEN_VALUE}"
            if unlisted and _bare(text) not in passwords:
                in_names.add(text)  # nothing says where else the page prints it
        lines.append(line)
        below_placeholder = line.lstrip().startswith(BROWSER_PLACEHOLDER_PREFIX)
    # The longest first: a password can begin with another one.
    names = [_in_a_name(text) for text in sorted(in_names, key=len, reverse=True) if text]
    return "\n".join(_hide_in_name(line, names) for line in lines) if names else "\n".join(lines)


def _hide_in_name(line: str, passwords: list[re.Pattern[str]]) -> str:
    found = _LINE.match(line)
    if not found or not found["name"]:
        return line
    name = found["name"]
    for password in passwords:
        name = password.sub(BROWSER_HIDDEN_VALUE, name)
    return f"{found['start']}{name}{line[found.end('name') :]}"


def _in_a_name(password: str) -> re.Pattern[str]:
    secret = re.escape(json.dumps(password, ensure_ascii=False)[1:-1])
    if len(password) < BROWSER_SHORT_PASSWORD_CHARS:
        secret = rf"(?<!\w){secret}(?!\w)"  # one digit of a code would otherwise go from every name
    # A name that needs YAML quoting has its own single quotes doubled.
    return re.compile(f"{secret}|{secret.replace(chr(39), chr(39) * 2)}")


def _bare(text: str) -> str:
    """``text`` to compare: a snapshot spaces what it prints its own way."""
    return _BLANK.sub("", text)


def _plain(printed: str) -> str:
    """The text Playwright printed: bare, or in double quotes with JSON's escapes and ``\\xNN``."""
    if not printed.startswith('"'):
        return printed
    return str(json.loads(_ESCAPE.sub(lambda found: f"\\u00{found[1]}" if found[1] else found[0], printed)))
