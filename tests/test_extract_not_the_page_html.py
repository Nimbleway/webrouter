"""An HTML page is screened by what a reader sees: hidden templates and comments never count, shown templates do."""

from __future__ import annotations

import pytest

from web_router.constants import MSG_EXTRACT_BAD_STATUS
from web_router.constants_extract import EXTRACT_WALL_MAX_CHARS, MSG_EXTRACT_CHALLENGE, MSG_EXTRACT_LOGIN_WALL
from web_router.providers import _error_pages
from web_router.providers._error_pages import split_error_pages
from web_router.providers._title_html import page_title
from web_router.providers._visible_html import html_parts
from web_router.types import ExtractedDocument

URL = "https://example.com/page"
ARTICLE = "A long article. " * 300
POST = "I moved every project from pip-tools to uv this month, and the lockfile alone was worth it. " * 15


def _screened(content: str) -> tuple[list[ExtractedDocument], list[str]]:
    kept, failures = split_error_pages([ExtractedDocument(url=URL, format="html", content=content)])
    return kept, [failure.error for failure in failures]


@pytest.mark.parametrize(
    "hidden_markup",
    [
        '<template id="auth-modal"><p>Log in to continue</p></template>',
        "<template><div><template><span>nested</span></template><p>Sign in to view</p></div></template>",
        "<template><!-- </template> --><p>Verify you are human</p></template>",
        "<!-- <div class='gate'><p>Log in to continue</p></div> -->",
    ],
)
def test_a_short_html_page_with_wall_phrases_in_templates_or_comments_is_kept(hidden_markup: str) -> None:
    """Inert `<template>` blocks and HTML comments do not count as visible text when screening a short page."""
    page = f"<html><body>{hidden_markup}<article><p>{POST}</p></article></body></html>"
    kept, errors = _screened(page)

    assert errors == []
    assert kept[0].warnings == []


def test_a_custom_template_element_keeps_its_visible_text() -> None:
    """A custom element whose name starts with `template` (like `<template-card>`) is still read as page text."""
    page = "<html><body><template-card><p>Sign in to continue.</p></template-card></body></html>"
    kept, errors = _screened(page)

    assert (kept, errors) == ([], [MSG_EXTRACT_LOGIN_WALL])


def test_a_short_empty_comment_does_not_swallow_the_rest_of_the_page() -> None:
    """HTML5 empty comments (`<!-->`) and self-closing `<template/>` do not hide visible wall text after them."""
    for prefix in ("<!-->", "<template/>"):
        kept, errors = _screened(f"<html><body>{prefix}<p>Log in to continue.</p></body></html>")
        assert (kept, errors) == ([], [MSG_EXTRACT_LOGIN_WALL])


@pytest.mark.parametrize(
    "padding",
    [
        f"<template>{ARTICLE}</template>",
        f"<!-- <div>{ARTICLE}</div> -->",
    ],
)
def test_an_html_wall_padded_by_templates_or_comments_is_still_caught(padding: str) -> None:
    """Hidden text in `<template>` or HTML comments does not push a short login wall past the length cutoff."""
    page = f"<html><body>{padding}<p>Sign in to continue.</p></body></html>"
    kept, errors = _screened(page)

    assert (kept, errors) == ([], [MSG_EXTRACT_LOGIN_WALL])


@pytest.mark.parametrize(
    "hidden_markup",
    [
        f"<template>{ARTICLE}<script>window._cf_chl_opt={{}};</script><title>Login</title></template>",
        "<!-- <div id='cf-browser-verification'>cf_chl_</div> -->",
        "<script/>verify you are human</script>",
    ],
)
def test_hidden_challenge_tokens_titles_and_self_closing_scripts_do_not_reject_a_page(hidden_markup: str) -> None:
    """Challenge tokens or titles in templates/comments and `<script/>...</script>` do not flag real pages."""
    page = f"<html><body>{hidden_markup}<article><p>{POST}</p></article></body></html>"
    kept, errors = _screened(page)

    assert errors == []
    assert kept[0].warnings == []


def test_a_self_closing_script_before_a_normal_script_leaves_later_text_visible() -> None:
    """`<script>` does not nest, so `<script/>` followed by `<script>...</script>` does not hide later visible text."""
    page = '<html><body><script src="a.js"/><script>ok()</script><p>Sign in to continue.</p></body></html>'
    kept, errors = _screened(page)

    assert (kept, errors) == ([], [MSG_EXTRACT_LOGIN_WALL])


DIALOG = "<div role='dialog'><p>Sign in to view more content</p></div>"


def test_an_indented_page_is_measured_with_its_whitespace() -> None:
    """A public post beside a sign-in dialog, as LinkedIn serves it: its indentation counts toward the length limit."""
    indented = f"<article>\n{' ' * EXTRACT_WALL_MAX_CHARS}<p>{POST}</p>\n</article>{DIALOG}"
    text, _ = html_parts(f"<p>Post</p>{indented}")
    assert len(" ".join(text.split())) < EXTRACT_WALL_MAX_CHARS < len(text)

    kept, errors = _screened(f"<html><body><p>Post</p>{indented}</body></html>")

    assert errors == []
    assert kept[0].warnings == []


def test_a_short_page_with_a_sign_in_dialog_is_still_a_login_wall() -> None:
    kept, errors = _screened(f"<html><body><article><p>{POST}</p></article>{DIALOG}</body></html>")

    assert (kept, errors) == ([], [MSG_EXTRACT_LOGIN_WALL])


def _component(content: str, attributes: str = ' shadowrootmode="open"') -> str:
    return f"<x-app><template{attributes}>{content}</template></x-app>"


@pytest.mark.parametrize("mode", ["open", "closed"])
def test_a_login_wall_in_a_shown_template_is_caught(mode: str) -> None:
    """A browser renders `<template shadowrootmode>` as the component's content, so its text is the page's."""
    kept, errors = _screened(_component("<p>Log in to continue</p>", f' shadowrootmode="{mode}"'))

    assert (kept, errors) == ([], [MSG_EXTRACT_LOGIN_WALL])


def test_an_article_in_a_shown_template_counts_toward_the_page_length() -> None:
    kept, errors = _screened(f"<p>Sign in to continue</p>{_component(f'<p>{ARTICLE}</p>')}")

    assert errors == []
    assert kept[0].warnings == []


def test_a_title_in_a_shown_template_is_read() -> None:
    assert page_title(_component("<h1>Widgets</h1>")) == "Widgets"


@pytest.mark.parametrize(
    "hidden",
    [
        _component("<p>Log in to continue</p><h1>Hidden</h1>", ""),
        f"<template>{_component('<p>Log in to continue</p><h1>Hidden</h1>')}<h1>Hidden</h1></template>",
        _component("<template><p>Log in to continue</p><h1>Hidden</h1></template>"),
    ],
    ids=["plain", "shown inside a hidden one", "plain inside a shown one"],
)
def test_a_template_a_browser_does_not_show_stays_hidden(hidden: str) -> None:
    page = f"{hidden}<h1>Real</h1><p>{POST}</p>"
    kept, errors = _screened(page)

    assert errors == []
    assert kept[0].warnings == []
    assert page_title(page) == "Real"


def test_a_page_is_parsed_once(monkeypatch: pytest.MonkeyPatch) -> None:
    """The wall check and the junk check read the same parts: parsing a large page is the slow step."""
    parsed: list[str] = []

    def spy(content: str) -> tuple[str, str]:
        parsed.append(content)
        return html_parts(content)

    monkeypatch.setattr(_error_pages, "html_parts", spy)
    page = f"<html><body><p>{POST}</p></body></html>"
    kept, errors = _screened(page)

    assert (len(kept), errors) == (1, [])
    assert parsed == [page]


@pytest.mark.parametrize(
    ("url", "status", "error"),
    [
        (URL, 404, MSG_EXTRACT_BAD_STATUS.format(status=404)),
        ("https://example.com/authwall", 200, MSG_EXTRACT_LOGIN_WALL),
    ],
    ids=["404", "authwall"],
)
def test_a_page_failed_by_its_status_or_url_is_not_parsed(
    monkeypatch: pytest.MonkeyPatch, url: str, status: int, error: str
) -> None:
    parsed: list[str] = []

    def spy(content: str) -> tuple[str, str]:
        parsed.append(content)
        return html_parts(content)

    monkeypatch.setattr(_error_pages, "html_parts", spy)
    page = ExtractedDocument(url=url, format="html", content=f"<p>{POST}</p>", status_code=status)
    kept, failures = split_error_pages([page])

    assert (kept, [failure.error for failure in failures]) == ([], [error])
    assert parsed == []


def test_an_unclosed_title_in_a_hidden_template_does_not_hide_the_page_title() -> None:
    """The inner title omits `</title>`, so reading it as raw text would swallow `</template>` and the real title."""
    page = "<template><title>x</template><title>Just a moment...</title>"

    assert page_title(page) == "Just a moment..."
    assert _screened(page) == ([], [MSG_EXTRACT_CHALLENGE])
