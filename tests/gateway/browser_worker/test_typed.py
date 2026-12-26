"""What a person typed is replaced in what the agent reads, however it is written there."""

from __future__ import annotations

import html
import json
from typing import Any
from urllib.parse import quote, quote_plus

import pytest

from web_router.exceptions import BrowserActionError
from web_router.types_page import PageState
from web_router_gateway.browser_worker import typed as typed_module
from web_router_gateway.browser_worker.typed import Typed

MAIL = 'Joe O\'Neil & "Söhne" <joe@example.com>'


def knowing(*texts: str) -> Typed:
    typed = Typed()
    typed._note((str(field), text) for field, text in enumerate(texts))
    return typed


@pytest.mark.parametrize(
    "written",
    [
        MAIL,
        MAIL.upper(),
        MAIL.replace(" ", "\n  "),
        quote(MAIL, safe=""),
        quote(MAIL, safe="").lower(),
        quote_plus(MAIL),
        quote(quote(MAIL, safe=""), safe=""),
        html.escape(MAIL),
        json.dumps(MAIL, ensure_ascii=False)[1:-1],
        MAIL.replace("'", "''"),
    ],
)
def test_it_is_replaced_however_a_page_or_an_address_writes_it(written: str) -> None:
    assert knowing(MAIL).hide(f"<{written}>") == "<(hidden)>"


@pytest.mark.parametrize(
    ("typed", "text", "shown"),
    [
        (["12345"], "code 12345", "code 12345"),
        (["123456"], "code 123456", "code (hidden)"),
        (["secret", "secret-longer"], "secret-longer", "(hidden)"),
        (["first line\nno\nlast line"], "first line, no, last line", "(hidden), no, (hidden)"),
        (["x" * 1203], "a" + "x" * 1203 + "b", "a(hidden)(hidden)(hidden)b"),
        ([], "as it is", "as it is"),
    ],
)
def test_only_lines_long_enough_to_be_nobody_elses_words_are_replaced(typed: list[str], text: str, shown: str) -> None:
    assert knowing(*typed).hide(text) == shown


def test_a_field_is_known_by_what_it_last_held_and_an_emptied_one_by_what_it_held_before() -> None:
    typed = Typed()
    typed._note([["a", "passwo"], ["a", "password-1"], ["a", ""]])

    assert typed.hide("passwo password-1") == "passwo (hidden)"


def test_a_page_that_makes_fields_up_does_not_fill_the_worker(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(typed_module, "MOST_TYPED_FIELDS", 1)
    typed = knowing("the first", "the second")
    typed._note([["0", "the first, longer"]])

    assert typed.hide("the first, longer; the second") == "(hidden); the second"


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
