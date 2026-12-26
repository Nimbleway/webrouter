"""What a person typed is replaced in what the agent reads, however it is written there."""

from __future__ import annotations

import asyncio
import html
import json
import time
import unicodedata
from types import SimpleNamespace
from typing import Any
from urllib.parse import quote, quote_plus

import pytest
from playwright.async_api import Error

from web_router.exceptions import BrowserActionError
from web_router.types_page import PageState
from web_router_gateway.browser_worker import texts as texts_module
from web_router_gateway.browser_worker import typed as typed_module
from web_router_gateway.browser_worker.texts import Texts
from web_router_gateway.browser_worker.typed import Typed

MAIL = 'Joe  O\'Neil & "Söhne" 1 + 2 <joe@example.com/a>'


def knowing(*texts: str) -> Typed:
    typed = Typed()
    typed._note([str(field), text] for field, text in enumerate(texts))
    return typed


def one_by_one(text: str) -> list[str]:
    return [text[:end] for end in range(1, len(text) + 1)]


@pytest.mark.parametrize(
    "written",
    [
        MAIL,
        MAIL.upper(),
        MAIL.replace(" ", "\n  "),
        MAIL.replace("  ", " "),
        quote(MAIL, safe=""),
        quote(MAIL, safe="").lower(),
        quote_plus(MAIL),
        quote(quote(MAIL, safe=""), safe=""),
        html.escape(MAIL),
        html.escape(MAIL).replace("ö", "&ouml;"),
        json.dumps(MAIL, ensure_ascii=False)[1:-1],
        json.dumps(MAIL)[1:-1].replace("<", "\\u003C").replace("/", "\\/"),
        unicodedata.normalize("NFD", MAIL),
        MAIL.replace("'", "''"),
        "".join(char if char in " +" else f"&#{ord(char)};" for char in MAIL),
    ],
)
def test_it_is_replaced_however_a_page_or_an_address_writes_it(written: str) -> None:
    assert knowing(MAIL).texts.hide(f"<{written}>") == "<(hidden)>"


@pytest.mark.parametrize(
    ("typed", "text", "shown"),
    [
        (["12345"], "code 12345", "code 12345"),
        (["123456"], "code 123456", "code (hidden)"),
        (["secret", "secret-longer"], "secret-longer", "(hidden)"),
        (["first line\nno\nlast line"], "first line, no, last line", "(hidden), no, (hidden)"),
        (["x" * 1206], "a" + "x" * 1206 + "b", "a(hidden)(hidden)(hidden)b"),
        (["x" * 1000 + "e"], "a" + "x" * 1000 + "e [ref=e2]", "a(hidden)(hidden) [ref=e2]"),
        ([], "as it is", "as it is"),
    ],
)
def test_only_lines_long_enough_to_be_nobody_elses_words_are_replaced(typed: list[str], text: str, shown: str) -> None:
    assert knowing(*typed).texts.hide(text) == shown


@pytest.mark.parametrize(
    ("held", "known"),
    [
        (one_by_one("password-one"), ["password-one"]),
        ([*one_by_one("password-one"), ""], ["password-one"]),
        ([*one_by_one("password-one"), "password-one", "", "other"], ["password-one"]),
        ([*one_by_one("password-one"), *one_by_one("password-two")], ["password-one", "password-two"]),
        ([*one_by_one("password-one"), "password-on", "password-o", "password-", "password-2"], ["password-one"]),
        (["pass-one", "password-one"], ["password-one"]),
        ([*one_by_one("password-onee"), "password-one", ""], ["password-one", "password-onee"]),
        (
            [*one_by_one("password-onee"), "password-one", "password-one!", "password-one"],
            ["password-one", "password-onee", "password-one!"],
        ),
    ],
)
def test_every_text_a_field_held_is_known_and_not_each_key_of_it(held: list[str], known: list[str]) -> None:
    texts = Texts()
    for text in held:
        texts.note("a", text)

    assert [text for text in dict.fromkeys(held) if texts.holds(text) and len(text) > 10] == known
    assert not texts.holds("passw") and not texts.holds("")


def test_a_page_that_makes_fields_or_texts_up_does_not_fill_the_worker(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(texts_module, "MOST_TYPED_FIELDS", 2)
    monkeypatch.setattr(texts_module, "MOST_TYPED_CHARS", 30)
    typed = knowing("the first", "the second", "the third")
    typed._note([["1", "z" * 25], ["0", None], "no field", None])

    assert typed.texts.hide("the first; the second; the third; " + "z" * 25) == (
        "the first; (hidden); (hidden); " + "z" * 25
    )
    typed._note([["f" * 1000, "of a long name"]])
    assert max(map(len, typed.texts._fields)) < 20


def test_text_with_many_spaces_or_many_fields_is_looked_for_in_no_time() -> None:
    typed = knowing("name" + " +" * 40 + " value", *(f"{at:03}-typed-text" for at in range(400)))
    started = time.monotonic()

    assert "(hidden)" in typed.texts.hide(("name" + " " * 200 + "+other ") * 500 + "399-typed-text")
    assert knowing("x" * 500 + " " + "y" * 30).texts.hide(" " * 40_000 + "y" * 30) == " " * 40_000 + "(hidden)"
    assert time.monotonic() - started < 5


@pytest.mark.parametrize(
    ("typed", "written"),
    [
        (unicodedata.normalize("NFD", "Söhne-1"), "Söhne-1"),
        ("smile-\U0001f600", "smile-\\ud83d\\ude00"),
        ("broken-\ud83d", "broken-\\ud83d"),
    ],
)
def test_a_character_of_more_than_one_part_is_known_by_all_of_them(typed: str, written: str) -> None:
    assert knowing(typed).texts.hide(f"<{written}>") == "<(hidden)>"


class Frame:
    """A frame that holds one field, and stops answering, or is gone, once it was asked for ``last``."""

    url = "https://example.com/"

    def __init__(self, last: str, gone: bool) -> None:
        self._last, self._gone, self._ends, self.disposed = last, gone, last == "", 0

    async def evaluate(self, script: str, argument: Any = None) -> Any:
        if self._ends and self._gone:
            raise Error("Frame was detached")
        if self._ends:
            await asyncio.Event().wait()
        self._ends = script == self._last
        return ["a text"]

    async def evaluate_handle(self, script: str) -> Any:
        await self.evaluate(script)
        return self

    async def dispose(self) -> None:
        self.disposed += 1


@pytest.mark.parametrize("gone", [False, True])
async def test_a_frame_that_is_gone_or_does_not_answer_holds_nothing_up(
    monkeypatch: pytest.MonkeyPatch, gone: bool
) -> None:
    monkeypatch.setattr(typed_module, "STOP_SECONDS", 0.05)
    monkeypatch.setattr(typed_module, "MARK_SECONDS", 0.05)

    def page(last: str) -> Any:
        one = SimpleNamespace(frames=[Frame(last, gone)])
        one.context = SimpleNamespace(pages=[one])
        return one

    async with asyncio.timeout(5):
        await Typed().unwatch(page(""))
        await Typed().mark(page(""))
        async with Typed().covered(page(typed_module.COVER_JS)):
            pass


async def test_a_page_need_not_keep_the_fields_it_was_asked_about() -> None:
    frame = Frame("nothing", gone=False)
    await Typed().mark(SimpleNamespace(frames=[frame]))  # type: ignore[arg-type]
    assert frame.disposed == 1


async def test_it_is_kept_out_of_results_and_errors() -> None:
    typed = knowing("joe@example.com")

    async def fails() -> Any:
        raise BrowserActionError("local", "id", "goto", "no answer from /?u=joe%40example.com")

    async def works() -> PageState:
        return PageState(url="https://example.com/?u=joe%40example.com", title="Hello joe@example.com", status_code=200)

    with pytest.raises(BrowserActionError) as raised:
        await typed.hiding(fails())
    result = await typed.hiding(works())

    assert raised.value.detail == "no answer from /?u=(hidden)"
    assert result == PageState(url="https://example.com/?u=(hidden)", title="Hello (hidden)", status_code=200)
