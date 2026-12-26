"""What a person typed is known, and replaced however it is written."""

from __future__ import annotations

import html
import json
import time
import unicodedata
from urllib.parse import quote, quote_plus

import pytest

from web_router_gateway.browser_worker import texts as texts_module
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
        (["12a45"], "code 12a45", "code 12a45"),
        (["123456"], "code 123456", "code (hidden)"),
        (["secret", "secret-longer"], "secret-longer", "(hidden)"),
        (["first line\nno\nlast line"], "first line, no, last line", "(hidden), no, (hidden)"),
        (["x" * 1206], "a" + "x" * 1206 + "b", "a(hidden)(hidden)(hidden)b"),
        (["x" * 1000 + "e"], "a" + "x" * 1000 + "e [ref=e2]", "a(hidden)(hidden) [ref=e2]"),
        (["x" * 500 + " value"], "x" * 500 + " value, a value", "(hidden), a value"),
        ([], "as it is", "as it is"),
    ],
)
def test_only_lines_long_enough_to_be_nobody_elses_words_are_replaced(typed: list[str], text: str, shown: str) -> None:
    assert knowing(*typed).texts.hide(text) == shown


@pytest.mark.parametrize(
    ("typed", "text", "shown"),
    [
        ("737", "code 737, <b>737</b>", "code (hidden), <b>(hidden)</b>"),
        ("737", "[ref=e737] a737 7370 1737 73 7", "[ref=e737] a737 7370 1737 (hidden)"),
        ("73", "code 73", "code 73"),
        ("12/29", "12/29 1229 12 / 29 12-29 12\\/29 ?to=12%2F29", "(hidden) " * 5 + "?to=(hidden)"),
        ("1234", "1\n2\n3\n4", "1\n2\n3\n4"),
        ("4000 1234 5678 9017", "4000123456789017 4000-1234-5678-9017", "(hidden) (hidden)"),
        ("5550100199", "+(555) 010-0199, 555&nbsp;010 0199", "+((hidden), (hidden)"),
        ("1234567", "1,234,567", "(hidden)"),
        (
            "1229",
            "12\u201329 12\u00a029 12\\u00a029 12&#160;29 12%C2%A029 12%252F29 12%2029",
            " ".join(["(hidden)"] * 7),
        ),
        (
            "737",
            '?a=x%3D737 x%253D737 x%25253D737 "x\\n737" a\\u00a0737',
            '?a=x%3D(hidden) x%253D(hidden) x%25253D(hidden) "x\\n(hidden)" a\\u00a0(hidden)',
        ),
    ],
)
def test_a_number_is_replaced_however_its_digits_are_grouped(typed: str, text: str, shown: str) -> None:
    assert knowing(typed).texts.hide(text) == shown


def test_a_longer_number_is_replaced_whole_when_it_begins_with_a_shorter_one() -> None:
    assert knowing("555", "5550100199").texts.hide("555 010 0199") == "(hidden)"


def test_a_field_that_groups_the_digits_anew_is_known() -> None:
    texts = knowing("123,4567", "12", "").texts

    assert texts.holds("1,234,567") and texts.holds("1234567") and texts.holds("12")
    assert not texts.holds("1,234,568") and not texts.holds("1-2") and not texts.holds("-") and not texts.holds("")


def test_many_numbers_are_looked_for_in_no_time() -> None:
    typed = knowing(*(f"{at:03}" for at in range(1000)), *("1" * at for at in range(20, 100)))
    started = time.monotonic()

    assert typed.texts.hide("1 " * 100_000 + "x")
    assert [typed.texts.hide(f"cell {at}") for at in range(20_000)]  # as of a large table's picture
    assert time.monotonic() - started < 5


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


def test_a_text_the_person_was_done_with_is_known_whatever_they_delete_next() -> None:
    texts = Texts()
    for field, text in (
        ("a", "search-wordsXY"), ("a", "search-wordsX"), ("a", "search-words"), ("a", "search-words"),
        ("a", "search-word"), ("a", "search-wor"),
        ("b", "other-text1"), ("a", "search-wo"), ("b", "other-text"), ("a", "search-w"), ("b", "other-tex"),
    ):  # fmt: skip
        texts.note(field, text)

    assert texts.holds("search-words") and not texts.holds("search-word")
    assert texts.holds("search-wo") and texts.holds("other-text")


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
