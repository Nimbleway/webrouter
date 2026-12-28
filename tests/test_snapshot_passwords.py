"""What a snapshot shows of a password field: that it is filled, never with what."""

from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any

import pytest
from pytest import approx

from web_router.providers._page import AsyncPage, SyncPage

Field = tuple[str, str, bool, bool]
"""What a field holds alone and as drawn, whether it is a password, and whether a label names it."""

_IN_FRAME = " >> internal:control=enter-frame >> :root"


class _Page:
    """A page that prints ``tree``, holds ``fields``, and holds those of a frame under the ref of its iframe."""

    def __init__(self, tree: str, fields: list[Field] | None, frames: dict[str, list[Field] | None]) -> None:
        self.url, self._tree, self._frames = "https://a.example/", tree, {"page": fields, **frames}
        self.asked: list[tuple[str, float]] = []

    def title(self) -> str:
        return ""

    def aria_snapshot(self, mode: str, timeout: float) -> str:
        return self._tree

    def locator(self, selector: str) -> Any:
        frame = "page" if selector == ":root" else selector.removeprefix("aria-ref=").removesuffix(_IN_FRAME)
        return SimpleNamespace(evaluate=lambda _, timeout: self._ask(frame, timeout))

    def _ask(self, frame: str, timeout: float) -> Any:
        self.asked.append((frame, timeout))
        return _answer(self._frames[frame])


class _AsyncPage(_Page):
    async def title(self) -> str:  # type: ignore[override]
        return ""

    async def aria_snapshot(self, mode: str, timeout: float) -> str:  # type: ignore[override]
        return self._tree

    async def _ask(self, frame: str, timeout: float) -> Any:
        await asyncio.sleep(0.01 * (frame == "page"))  # a frame asked meanwhile would come before it
        return super()._ask(frame, timeout)


def _answer(fields: list[Field] | None) -> list[Field]:
    if fields is None:
        raise TimeoutError("hunter22")
    return fields


def _password(text: str, *, named: bool = False) -> Field:
    return (text, text, True, named)


def _plain(text: str) -> Field:
    return (text, text, False, False)


def _tree(page: _Page, seconds: float = 5) -> str:
    if not isinstance(page, _AsyncPage):
        sync = SyncPage("steel", "s", "ws://x")
        sync._page = page  # type: ignore[assignment]
        return sync.snapshot(max_chars=None, timeout=seconds).tree
    handle = AsyncPage("steel", "s", "ws://x")
    handle._page = page  # type: ignore[assignment]
    return asyncio.run(handle.snapshot(max_chars=None, timeout=seconds)).tree


both = pytest.mark.parametrize("kind", [_Page, _AsyncPage])


@both
@pytest.mark.parametrize("role", ["textbox", "searchbox", "combobox", "spinbutton"])
def test_a_field_shows_only_what_the_page_says_an_ordinary_field_holds(kind: type[_Page], role: str) -> None:
    login = f'- {role} "User" [ref=e1]: {{}}\n- {role} "Pass" [ref=e2]: {{}}\n- paragraph [ref=e3]: hi'
    page = kind(login.format("ann", "hunter2"), [_plain("ann"), _password("hunter22")], {})  # typed into meanwhile

    assert _tree(page) == login.format("ann", "(hidden)")


@both
def test_a_page_that_does_not_answer_shows_its_elements_and_none_of_their_text(
    kind: type[_Page], caplog: pytest.LogCaptureFixture
) -> None:
    tree = """- button: {0}
- textbox "{0}" [ref=e2]:
  - /placeholder: {0}
  - text: {0}
- iframe [ref=e3]:
  - link "{0}" [ref=f1e1]"""
    page = kind(tree.format("hunter22"), None, {"e3": [_plain("hunter22")]})

    with caplog.at_level("DEBUG", logger="web_router"):
        assert _tree(page) == tree.format("(hidden)")

    assert "TimeoutError" in caplog.text and "hunter22" not in caplog.text


@both
@pytest.mark.parametrize(("seconds", "wait"), [(5, 1000), (0.5, 500)])
def test_each_frame_that_prints_anything_is_asked_once_and_a_silent_one_hides_only_its_own(
    kind: type[_Page], seconds: float, wait: int
) -> None:
    tree = """- textbox "User" [ref=f3e1]: ann
- iframe [active] [ref=f3e2]:
  - textbox "{0}" [active] [ref=f4e2]: {0}
  - iframe [ref=f4e3]:
    - button: {0}
  - button: {0}
- iframe [ref=f3e3]:
  - button "Go": now
  - iframe [ref=f5e1]:
    - searchbox [ref=f6e1]:
      - /placeholder: p
      - text: eve
- iframe [ref=f3e4] [cursor=pointer]:
  - button: {1}
- iframe [ref=f3e5]"""
    frames = {"f3e2": None, "f4e3": None, "f3e3": [], "f5e1": [_plain("eve")], "f3e4": [_password("kim")]}
    page = kind(tree.format("bob", "kim"), [_plain("ann")], frames)

    assert _tree(page, seconds) == tree.format("(hidden)", "(hidden)")
    assert [frame for frame, _ in page.asked] == ["page", *frames]
    assert [waited for _, waited in page.asked] == approx([seconds * 1000, *[wait] * 5], rel=0.1)


@pytest.mark.parametrize(
    ("line", "printed", "password"),
    [
        ('- textbox "P" [ref=e1]:\n  - /placeholder: p\n  - text: {}', "abcd", "abcd"),
        ("- 'textbox \"a: b\" [ref=e1]': {}", "abcd", "abcd"),
        ("- textbox [ref=e1]: {}", '"a\\x01b"', "a\x01b"),
        ("- textbox [ref=e1]: {}", "ab\u2028cd", "ab\u2028cd"),
        ('- button "{} of 77" [ref=e2]', "7", "7"),
        ('- button "{} of zabc" [ref=e2]', "abc", "abc"),
        ('- button "Code{}9" [ref=e2]', "abcd", "abcd"),
        ("- 'button \"k: {}\" [ref=e2]'", "it''s", "it's"),
        ('- button "{} is it" [ref=e2]', "abcd", "ab\u00adc\u200bd"),
        ('- button "{}" [ref=e2]', 'é\\"\\\\b', 'é"\\b'),
    ],
)
def test_every_way_playwright_prints_a_password(line: str, printed: str, password: str) -> None:
    page = _Page(line.format(printed), [_password(password, named=True), _plain(password)], {})

    assert _tree(page) == line.format("(hidden)")


def test_a_password_is_hidden_wherever_the_page_repeats_it_and_an_empty_one_changes_nothing() -> None:
    tree = '- textbox "P" [ref=e1]: {0}\n- paragraph [ref=e2]: {0}\n- button "a - b" [ref=e3]'
    page = _Page(tree.format("hunter22"), [("hunter22", "hunter22 *", True, False), _password("", named=True)], {})

    assert _tree(page) == tree.format("(hidden)")


@both
def test_the_tree_the_page_and_its_frames_share_the_calls_time(
    kind: type[_Page], monkeypatch: pytest.MonkeyPatch
) -> None:
    clock = iter([100.0, 102.0, 103.0, 104.5, 106.0])
    read = kind.aria_snapshot

    def takes_time(page: _Page, mode: str, timeout: float) -> str:
        next(clock)
        return read(page, mode, timeout)

    monkeypatch.setattr(kind, "aria_snapshot", takes_time)
    monkeypatch.setattr("web_router.providers._snapshot_passwords.time", SimpleNamespace(monotonic=lambda: next(clock)))
    page = kind("- iframe [ref=e1]:\n  - img\n- iframe [ref=e2]:\n  - img", [], {"e1": [], "e2": []})

    _tree(page)

    assert [timeout for _, timeout in page.asked] == [2000, 500, 250]


def test_the_text_below_a_placeholder_is_hidden_when_the_page_lists_no_such_field() -> None:
    tree = '- textbox "P" [ref=e1]:\n  - /placeholder: p\n  - text: {}'

    assert _tree(_Page(tree.format("abcd"), [], {})) == tree.format("(hidden)")


@both
def test_what_a_silent_frame_prints_in_a_field_is_hidden_in_the_pages_names_too(kind: type[_Page]) -> None:
    tree = '- row "PW {0}" [ref=e1]:\n  - iframe [ref=e2]:\n    - textbox [disabled]: {0}\n- button "Go" [ref=e3]'

    assert _tree(kind(tree.format("hunter22"), [], {"e2": None})) == tree.format("(hidden)")


def test_a_password_that_starts_with_another_is_hidden_whole() -> None:
    held = [f"abcd{'efgh'[:end]}" for end in range(5)]
    page = _Page(f'- button "{" ".join(held)}" [ref=e1]', [_password(text, named=True) for text in held], {})
    assert _tree(page) == f'- button "{" ".join(["(hidden)"] * 5)}" [ref=e1]'
