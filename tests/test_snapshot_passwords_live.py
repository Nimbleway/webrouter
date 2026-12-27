"""What a snapshot of a real Chromium page shows of its fields: a password never, anything else as typed."""

from __future__ import annotations

from pathlib import Path

import pytest

from tests.test_browser_actions import needs_chrome
from web_router import WebRouter
from web_router.providers.base import BrowserHandle


def _snapshot(browser: BrowserHandle, folder: Path, html: str) -> str:
    (folder / "page.html").write_text(f"<!doctype html><meta charset=utf-8>{html}")
    browser.goto((folder / "page.html").as_uri())
    return browser.snapshot().tree


FIELD = "<input type=password id=p value='hunter22 \u200b x'"
LEAKS = [
    f"{FIELD} role=button aria-label=P>",
    f"{FIELD} style='display:none'><button aria-labelledby=p>x</button>",
    f"<div id=w>{FIELD} aria-labelledby=w></div>",
    f"<label>L <input>{FIELD}></label>",
    f"<table><caption>L {FIELD}></caption><tr><td>1</table>",
    f"<fieldset><legend>L {FIELD}></legend></fieldset>",
    f"<figure><figcaption>L {FIELD}></figcaption></figure>",
    f"<table><tr><th scope=row>L {FIELD}></th><td>b</table>",
    f"<div role=table><div role=row><div role=rowheader>L {FIELD}></div></div></div>",
    f"<div role=table><div role=row><div role=columnheader>L {FIELD}></div></div></div>",
    f"<div id='a\"b'>{FIELD}></div><button aria-labelledby='a\"b'>x</button>",
    f"<style>input::after{{content:' *'}}</style>{FIELD}>",
    f"<style>input::after{{content:' *'}}</style>{FIELD} role=button>",
    f"<div><template shadowrootmode=open>{FIELD}></template></div>",
    f"<div id=h><template shadowrootmode=open>{FIELD}></template></div><button aria-labelledby=h>x</button>",
    f"<div><template shadowrootmode=open><label><slot></slot><input type=checkbox></label></template>{FIELD}></div>",
    '<iframe srcdoc="<input type=password value=hunter22>"></iframe>',
    '<iframe srcdoc="<input type=password value=hunter22 role=button>"></iframe>',
    "<input autocomplete=current-password value=hunter22>",
    "<input type=password value=hunter22 aria-label='Pass: hunter22'>",
    "<input type=password value=hunter22 title=hunter22>",
]
# Elements a snapshot names by what is in them.
NAMED = [
    "a href=x",
    "button",
    "h1",
    "h2",
    "h3",
    "h4",
    "h5",
    "h6",
    "table><tr><td",
    "details><summary",
    "div role=button",
    "div role=cell",
    "div role=checkbox",
    "div role=columnheader",
    "div role=gridcell",
    "div role=heading",
    "div role=link",
    "div role=menuitem",
    "div role=menuitemcheckbox",
    "div role=menuitemradio",
    "div role=option",
    "div role=radio",
    "div role=row",
    "div role=rowheader",
    "div role=switch",
    "div role=tab",
    "div role=tooltip",
    "div role=treeitem",
]


@pytest.mark.browser
@needs_chrome
def test_no_shape_of_a_real_page_shows_its_password(tmp_path: Path) -> None:
    with WebRouter("local") as router, router.open_browser() as browser:
        for html in LEAKS:
            tree = _snapshot(browser, tmp_path, html)
            assert "hunter" not in tree and "(hidden)" in tree, html


ORDINARY = [
    "<input value=ann>",
    "<textarea placeholder=x>ann</textarea>",
    "<input value='\"ann\": \\ # c'>",
    "<style>input::before{content:'a' 'b'}</style><input value=ann>",
    "<style>input::before{content:'v' / 'more'}</style><input value=ann>",
    '<style>input::before{content:"a\\\\b"}</style><input value=ann>',
    "<style>input::before{content:'a';display:none}</style><input value=ann>",
    "<style>button::before{content:'v'} button::after{content:'w'}</style><button role=combobox>ann</button>",
    "<button role=combobox>ann <b hidden>x</b></button>",
    "<button role=combobox>ann<b style='font-size:0'>x</b></button>",
    "<div role=spinbutton>ann</div>",
    "<button role=combobox>ann <b aria-hidden=true>x</b><b style='visibility:hidden'>y</b><!-- z --></button>",
    '<iframe srcdoc="<input value=ann>"></iframe>',
    "<div><template shadowrootmode=open><input value=ann></template></div>",
    "<input type=password id='a\"b'><input value=ann>",
    "<input value='ann&#xfeff; &#xfeff;x'>",
    "<input value=ann><svg><input /></svg>",
    "<input value=ann><form role=textbox><input name=title value=ann></form>",
]


@pytest.mark.browser
@needs_chrome
def test_a_password_that_cannot_be_clicked_stays_out_of_the_names_around_it(tmp_path: Path) -> None:
    with WebRouter("local") as router, router.open_browser() as browser:
        for tag in NAMED:
            tree = _snapshot(browser, tmp_path, f"<{tag}>L {FIELD} disabled style='pointer-events:none'>")
            assert "hunter" not in tree and "(hidden)" in tree, tag


@pytest.mark.browser
@needs_chrome
def test_an_ordinary_field_of_a_real_page_keeps_its_text(tmp_path: Path) -> None:
    with WebRouter("local") as router, router.open_browser() as browser:
        for html in ORDINARY:
            tree = _snapshot(browser, tmp_path, html)
            assert "ann" in tree and "(hidden)" not in tree, html


ICONS = [
    "<svg aria-hidden=TRUE><title>open</title></svg>",
    "<b aria-hidden=true style='display:inline-block;width:0;overflow:hidden'>x</b>",
    "<b aria-hidden=true style='display:inline-block;height:0;overflow:hidden'>x</b>",
    "<b aria-hidden=true style='display:contents'>x</b>",
]


@pytest.mark.browser
@needs_chrome
def test_a_dropdown_with_a_hidden_icon_stays_readable_and_so_do_the_names_that_repeat_it(tmp_path: Path) -> None:
    with WebRouter("local") as router, router.open_browser() as browser:
        for icon in ICONS:
            html = f"<div role=combobox>Price{icon}</div><a href=x>Price drop</a>"
            tree = _snapshot(browser, tmp_path, html)
            assert "]: Price" in tree and '"Price drop"' in tree and "(hidden)" not in tree, icon

            tree = _snapshot(browser, tmp_path, f"{html}<input type=password value=Pricey1>")
            assert "]: Price" in tree and "Pricey1" not in tree and "]: (hidden)" in tree, icon


@pytest.mark.browser
@needs_chrome
def test_a_password_typed_after_a_snapshot_stays_hidden_once_the_page_shows_it(tmp_path: Path) -> None:
    show = "<input type=password id=p aria-label=Pass><button onclick=\"p.type='text'\">Show</button>"
    with WebRouter("local") as router, router.open_browser() as browser:
        _snapshot(browser, tmp_path, show)
        browser.type("hunter22", selector="#p")
        browser.click(selector="text=Show")

        assert "(hidden)" in (tree := browser.snapshot().tree) and "hunter" not in tree


@pytest.mark.browser
@needs_chrome
def test_a_password_that_is_a_common_word_leaves_the_pages_names_alone(tmp_path: Path) -> None:
    html = "<label>Your password <input type=password value=password></label><button>Reset password</button>"
    html += "<input type=password aria-label='Digit 1' value=1>"
    with WebRouter("local") as router, router.open_browser() as browser:
        tree = _snapshot(browser, tmp_path, html + "<input aria-label=User value=ann>")

    assert all(name in tree for name in ('"Your password"', '"Reset password"', '"Digit 1"', ": ann", ": (hidden)"))
