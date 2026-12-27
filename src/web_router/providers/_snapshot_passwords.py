"""A page's snapshot tree without what its password fields hold.

The tree is read first and the page asked afterwards what its fields hold. A
field shows its text only when the page gave that text for a field that is no
password, so a field that changed in between is hidden. Where the page or a frame
does not answer, nothing is known about its fields, so all its text is hidden.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import math
import re
import time
from collections.abc import Iterator
from typing import TYPE_CHECKING

from web_router.constants import BROWSER_HTML_SELECTOR, BROWSER_REF_PATTERN, MS_PER_SECOND
from web_router.constants_snapshot import (
    BROWSER_FIELD_ROLES,
    BROWSER_FIELDS_JS,
    BROWSER_FRAME_SECONDS,
    BROWSER_FRAME_SELECTOR,
    BROWSER_HIDDEN_VALUE,
    BROWSER_LEAST_SECONDS,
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
_FRAME = re.compile(rf"\s*- iframe .*{BROWSER_REF_PATTERN}.*:")
_ESCAPE = re.compile(r"\\x([0-9a-f]{2})|\\.")
_DROPPED = re.compile(r"[\u200b\u00ad]")  # Playwright prints a name without these
_UNNAMED = re.compile(r"^(\s*- (?:/[a-z]+: )?).+")
_BLANK = re.compile(r"[\s\u200b\u00ad\ufeff]+")


def deadline(seconds: float) -> float:
    """When a call that starts now and may take ``seconds`` has to end, for the functions below."""
    return time.monotonic() + seconds


def hide_passwords(page: Page, tree: str, until: float) -> str:
    """``tree``, just read from ``page``, without what its password fields hold.

    The page and the frames in it have until ``until``, a :func:`deadline`, to answer, and always a moment.
    """
    fields: Fields = []
    silent: set[str] = set()
    for selector, seconds in _to_ask(tree):
        with _hidden_if_silent(selector, silent):
            fields += page.locator(selector).evaluate(BROWSER_FIELDS_JS, timeout=_left(seconds, until))
    return _hide_silent(_hide(tree, fields), silent)


async def ahide_passwords(page: AsyncPage, tree: str, until: float) -> str:
    """:func:`hide_passwords` over Playwright's async API, asking the page and then its frames together."""
    fields: Fields = []
    silent: set[str] = set()

    async def ask(selector: str, seconds: float) -> None:
        with _hidden_if_silent(selector, silent):
            left = _left(seconds, until)
            fields.extend(await page.locator(selector).evaluate(BROWSER_FIELDS_JS, timeout=left))

    page_itself, *frames = _to_ask(tree)
    await ask(*page_itself)  # a page that is busy would use up the frames' time too
    await asyncio.gather(*(ask(*frame) for frame in frames))
    return _hide_silent(await asyncio.to_thread(_hide, tree, fields), silent)


def _left(seconds: float, until: float) -> float:
    """At most ``seconds`` of the time to ``until``, in milliseconds, but enough for a page that is not stuck."""
    return max(BROWSER_LEAST_SECONDS, min(seconds, until - time.monotonic())) * MS_PER_SECOND


@contextlib.contextmanager
def _hidden_if_silent(selector: str, silent: set[str]) -> Iterator[None]:
    """Let the page or a frame fail to answer, and add it to ``silent``: all its text is then hidden."""
    try:
        yield
    except Exception as error:
        _LOG.debug(LOG_SNAPSHOT_FRAME_SILENT, type(error).__name__)
        silent.add(selector)


def _to_ask(tree: str) -> list[tuple[str, float]]:
    """The page itself, then each frame that ``tree`` prints anything of: a selector, and the seconds it may take."""
    frames = [_FRAME.match(line) for line in tree.split("\n")]
    asked = [(BROWSER_FRAME_SELECTOR.format(ref=frame[1]), BROWSER_FRAME_SECONDS) for frame in frames if frame]
    return [(BROWSER_HTML_SELECTOR, math.inf), *asked]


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


def _hide_silent(tree: str, silent: set[str]) -> str:
    """``tree`` without any name or text of the page, or of the frames, that did not answer."""
    lines, inside = [], -1 if BROWSER_HTML_SELECTOR in silent else None  # the indent of the iframe that is silent
    for line in tree.split("\n"):
        indent = len(line) - len(line.lstrip())
        if inside is not None and indent <= inside:
            inside = None
        lines.append(line if inside is None else _wordless(line))
        frame = _FRAME.match(line)
        if inside is None and frame and BROWSER_FRAME_SELECTOR.format(ref=frame[1]) in silent:
            inside = indent
    return "\n".join(lines)


def _wordless(line: str) -> str:
    """``line`` with its role, ref and states only."""
    found = _LINE.match(line)
    if not found:
        return _UNNAMED.sub(rf"\1{BROWSER_HIDDEN_VALUE}", line)
    name = f'"{BROWSER_HIDDEN_VALUE}"' if found["name"] else ""
    text = f" {BROWSER_HIDDEN_VALUE}" if found["text"] else ""
    return f"{found['start']}{name}{found['attributes']}{text}"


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
