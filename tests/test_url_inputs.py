"""One rule finds the URLs among free-form inputs, for the library's MCP tool and the Gateway alike."""

from __future__ import annotations

import time

import pytest

from web_router.routing.url_inputs import input_urls


@pytest.mark.parametrize(
    ("inputs", "found"),
    [
        ({"url": "http://127.0.0.1/x"}, ["http://127.0.0.1/x"]),
        ({"q": "see http://127.0.0.1/x"}, ["http://127.0.0.1/x"]),
        ({"u": "javascript:alert(1)"}, ["javascript:alert(1)"]),
        ({"http://10.0.0.1/": 1}, ["http://10.0.0.1/"]),
        ({"u": " ftp:x"}, ["ftp:x"]),
        ({"isbn": "isbn:123", "note": "see http"}, []),
        ({"url": "http://example.com @10.0.0.1/"}, ["http://example.com", "http://10.0.0.1"]),
        (
            {
                "q": "http:// @10.0.0.1/ or http: @10.0.0.2/ or // @10.0.0.3/",
                "r": "http:\\\\ @10.0.0.4/ http://' @10.0.0.5/",
            },
            ["http://10.0.0.1", "http://10.0.0.2", "//10.0.0.3", "http://10.0.0.4", "http://10.0.0.5"],
        ),
        (
            {"q": "how to type http:// in python, or /a @b", "r": "// http://a.example/x @10.0.0.1/"},
            ["http://a.example/x"],
        ),
        ({"url": "http://user@10.0.0.1/"}, ["http://user@10.0.0.1/"]),
        ({"q": "https://example.com/ see\nhttps://example.org/"}, ["https://example.com/", "https://example.org/"]),
        (
            {"q": "https://example.com/\nhttp://10.0.0.1/"},
            ["https://example.com/", "http://10.0.0.1/", "https://example.com/http://10.0.0.1/"],
        ),
        (
            {"q": "see http://example.com @10.0.0.1/ or https://a.example b?x, http://c.example mail me@d.example/"},
            ["http://example.com", "http://10.0.0.1", "https://a.example", "http://c.example", "http://d.example"],
        ),
        (
            {"q": 'read ("http://10.0.0.1/a"), then <//10.0.0.2/b>.', "app": "my_app://x"},
            ["http://10.0.0.1/a", "//10.0.0.2/b", "my_app://x"],
        ),
        (
            {"u": ["\\/10.0.0.1/a", "/\\10.0.0.1/a", "ht\ttp:\n//10.0.0.1/"]},
            ["\\/10.0.0.1/a", "/\\10.0.0.1/a", "//10.0.0.1/", "http://10.0.0.1/"],
        ),
        (
            {"q": "read \u201chttps://10.0.0.1/a\u201d, (//10.0.0.2/b)), (http://10.0.0.3/c_(d)) http://10.0.0.4/e)("},
            ["https://10.0.0.1/a", "//10.0.0.2/b", "http://10.0.0.3/c_(d)", "http://10.0.0.4/e"],
        ),
        ({"path": "C:\\Users\\a\\file.txt", "q": "a // b, how to type http:// in python", "p": "page:/2"}, []),
        ({"asin": "B0:12", "path": "/books/1", "root": "/", "q": "http: 404, en-US"}, []),
    ],
)
def test_the_urls_in_free_form_inputs_are_found(inputs: object, found: list[str]) -> None:
    assert input_urls(inputs) == found


def test_long_inputs_are_read_in_about_one_pass() -> None:
    started = time.perf_counter()
    assert input_urls({"q": "http://10.0.0.1/" + ")" * 200_000}) == ["http://10.0.0.1/"]
    assert len(input_urls({"q": "http://a " * 30_000 + "?" + "b" * 200_000})) == 30_000
    assert input_urls({"q": "http: " * 30_000 + "@" + "a" * 200_000}) == ["http://" + "a" * 200_000]
    assert time.perf_counter() - started < 1
