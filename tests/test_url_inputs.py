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
        (
            {"url": "http://example.com @10.0.0.1/"},
            ["http://example.com", "http://10.0.0.1"],
        ),
        (
            {"q": "see HTTP://example.com @10.0.0.1/ (http://example.org @10.0.0.2/)"},
            ["HTTP://example.com", "http://10.0.0.1", "http://example.org", "http://10.0.0.2"],
        ),
        (
            {
                "q": "http:// @10.0.0.1/ or http: @10.0.0.2/ or // @10.0.0.3/",
                "r": "http:\\\\ @10.0.0.4/ http://' @10.0.0.5/",
            },
            [
                "http://",
                "http://10.0.0.1",
                "http://10.0.0.2",
                "//",
                "//10.0.0.3",
                "http:\\\\",
                "http://10.0.0.4",
                "http://",
                "http://10.0.0.5",
                "http:\\\\ @10.0.0.4/ http://' @10.0.0.5/",
            ],
        ),
        (
            {"q": "how to type http:// in python, or /a @b", "r": "// http://a.example/x @10.0.0.1/"},
            ["http://", "//", "http://a.example/x", "// http://a.example/x @10.0.0.1/"],
        ),
        ({"url": "http://user@10.0.0.1/"}, ["http://user@10.0.0.1/"]),
        (
            {"q": "https://example.com/ see\nhttps://example.org/"},
            ["https://example.com/", "https://example.org/"],
        ),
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
            ["http://10.0.0.1/a", "//10.0.0.2/b", "app://x"],
        ),
        (
            {"u": ["\\/10.0.0.1/a", "/\\10.0.0.1/a", "ht\ttp:\n//10.0.0.1/"]},
            ["\\/10.0.0.1/a", "/\\10.0.0.1/a", "//10.0.0.1/", "http://10.0.0.1/"],
        ),
        (
            {"q": "read \u201chttps://10.0.0.1/a\u201d, (//10.0.0.2/b)), (http://10.0.0.3/c_(d)) http://10.0.0.4/e)("},
            ["https://10.0.0.1/a", "//10.0.0.2/b", "http://10.0.0.3/c_(d)", "http://10.0.0.4/e"],
        ),
        (
            {"u": ["file:/", "file://", "file:/.", "file:\\\\", "FILE:/", "see file:."]},
            ["file:/", "file://", "file:/", "file:/.", "file:\\\\", "FILE:/", "file:."],
        ),
        (
            {"q": "see dict:/10.0.0.1/x, ldap:/x and smb:\t/x", "p": "page:/2", "d": "C:/Users"},
            ["dict:/10.0.0.1/x", "ldap:/x", "smb:/x", "page:/2", "C:/Users"],
        ),
        (
            {"q": '[docs](https://example.com/a) url=https://example.org/b <a href="https://example.net/c">'},
            ["https://example.com/a", "https://example.org/b", "https://example.net/c"],
        ),
        ({"u": " http: 404 ", "v": "\x01data:,x"}, ["http: 404", "data:,x"]),
        ({"q": "10.0.0.1:\thttps://example.com/"}, ["https://example.com/", "10.0.0.1:https://example.com/"]),
        ({"q": "fi\tle: /etc/passwd"}, ["file: /etc/passwd"]),
        ({"a": "http:", "b": " https: ", "c": "file:/", "d": "http: 404"}, ["file:/", "http: 404"]),
        (
            {"q": "w=https://e.net/;s3:/b,http: (https://e.org/,ftp:/f)"},
            ["https://e.net/;s3:/b,http", "s3:/b,http", "https://e.org/,ftp:/f", "ftp:/f"],
        ),
        (
            {"q": "go=https://e.com/a&next=javascript:x v=https://e.com:80/x|//e.org/"},
            ["https://e.com/a&next=javascript:x", "javascript:x", "https://e.com:80/x|//e.org/", "//e.org/"],
        ),
        ({"q": "localhost\\https://example.com/"}, ["localhost\\https://example.com/"]),
        (
            {
                "q": "see https://example.com and ping @bob or bob@example.org later",
                "r": "http://e.com x@10.0.0.1 more",
            },
            ["https://example.com", "https://example.org", "http://e.com", "http://10.0.0.1"],
        ),
        ({"q": "see \\\\server\\share or \\\\d+"}, ["\\\\server\\share", "\\\\d+"]),
        (
            {"q": "a@b=https://e.com/ a/b=https://e.com/ a.b=https://e.com/ a#b=https://e.com/ a%b=https://e.com/"},
            [
                "a@b=https://e.com/",
                "a/b=https://e.com/",
                "a.b=https://e.com/",
                "a#b=https://e.com/",
                "a%b=https://e.com/",
            ],
        ),
        ({"q": "a\\b=https://e.com/ a:b=https://e.com/"}, ["a\\b=https://e.com/", "a:b=https://e.com/"]),
        ({"q": "https://example.com is useful"}, ["https://example.com"]),
        (
            {"q": "x 10.0.0.1/\nhttps://example.com end.\nhttps://example.org"},
            ["https://example.com", "https://example.org", "10.0.0.1/https://example.com"],
        ),
        (
            {
                "q": "127.0.0.1/x?u=https://example.com/ localhost?next=https://example.com a@10.0.0.1/https://example.com"
            },
            [
                "127.0.0.1/x?u=https://example.com/",
                "localhost?next=https://example.com",
                "a@10.0.0.1/https://example.com",
            ],
        ),
        (
            {"q": "=file:https://example.com/ url=+https://example.org/ //10.0.0.1/https://example.net/"},
            ["=file:https://example.com/", "https://example.org/", "//10.0.0.1/https://example.net/"],
        ),
        (
            {"q": "url=http://10.0.0.1/ url:https://example.com/ ftp:http://example.com/"},
            ["http://10.0.0.1/", "https://example.com/", "ftp:http://example.com/"],
        ),
        (
            {"q": '{"url":"https://example.com/a","b":"http://10.0.0.1/"}'},
            ['https://example.com/a","b":"http://10.0.0.1/', "http://10.0.0.1/"],
        ),
        (
            {
                "q": "a=https://example.com&b=http://10.0.0.1/ x=https://example.com;https://example.org;http://10.0.0.2/"
            },
            [
                "https://example.com&b=http://10.0.0.1/",
                "http://10.0.0.1/",
                "https://example.com;https://example.org;http://10.0.0.2/",
                "https://example.org",
                "http://10.0.0.2/",
            ],
        ),
        (
            {"q": "[a](https://web.archive.org/web/2020/https://example.org/)", "r": "https://a.org/https://b.org/"},
            [
                "https://web.archive.org/web/2020/https://example.org/",
                "https://example.org/",
                "https://a.org/https://b.org/",
            ],
        ),
        (
            {"q": "http: 404, en-US", "r": "a // b", "s": "how to type http:// in python"},
            ["http: 404, en-US", "//", "http://"],
        ),
        (
            {
                "asin": "B0:12",
                "path": "/books/1",
                "root": "/",
                "q": "reviews of http: 404",
                "w": "C:\\Users\\a\\file.txt",
            },
            [],
        ),
    ],
)
def test_the_urls_in_free_form_inputs_are_found(inputs: object, found: list[str]) -> None:
    assert input_urls(inputs) == found


def test_long_inputs_are_read_in_about_one_pass() -> None:
    started = time.perf_counter()
    assert input_urls({"q": "see http://10.0.0.1/" + ")" * 200_000}) == ["http://10.0.0.1/"]
    assert (
        len(input_urls({"q": "see " + "".join(f"http://a{n} " for n in range(30_000)) + "?" + "b" * 200_000})) == 30_000
    )
    assert input_urls({"q": "see " + "http: " * 30_000 + "@" + "a" * 200_000}) == ["http://" + "a" * 200_000]
    assert time.perf_counter() - started < 1
