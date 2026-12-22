"""HTML title candidates, parsed without treating comments or scripts as markup."""

from __future__ import annotations

from html.parser import HTMLParser

_H1_ENDS = frozenset(
    {"h1", "h2", "h3", "h4", "h5", "h6", "p", "div", "section", "article", "header", "ul", "ol", "table"}
)


def page_title(content: str, *, title_only: bool = False) -> str:
    """Read the HTML title, falling back to Open Graph and H1 unless only the title element counts."""
    parser = _Titles()
    parser.feed(content)
    parser.close()
    candidates = (parser.title,) if title_only else (parser.title, parser.og, parser.h1)
    return next((title for text in candidates if (title := " ".join(text.split()))), "")


class _Hidden:
    def __init__(self) -> None:
        self._stack: list[str] = []

    def __bool__(self) -> bool:
        return bool(self._stack)

    @property
    def in_svg(self) -> bool:
        return bool(self._stack) and self._stack[0] == "svg"

    @property
    def in_template(self) -> bool:
        return "template" in self._stack

    def enter(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if not self._stack:
            # A browser shows a `<template shadowrootmode>` as a component's content, unless a hidden one holds it.
            shown = tag == "template" and any(name == "shadowrootmode" for name, _ in attrs)
            if tag in {"script", "style", "textarea", "svg", "template"} and not shown:
                self._stack.append(tag)
        elif (
            (self._stack[-1] == "template" and tag == "template")
            or (self.in_svg and tag == "svg")
            or (self._stack[-1] == "svg" and tag in {"foreignobject", "title", "desc"})
        ):
            self._stack.append(tag)

    def exit(self, tag: str) -> None:
        # Closing the graphic also closes an unfinished title, description or foreignObject.
        if tag == "svg" and self.in_svg and self._stack[-1] != "svg":
            self._stack.pop()
        if self._stack and tag == self._stack[-1]:
            self._stack.pop()

    def exit_svgs(self) -> None:
        # HTML headings can end unclosed SVGs, but stay hidden inside a graphic's own HTML content.
        while self._stack and self._stack[-1] == "svg":
            self._stack.pop()


class _Titles(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.title = ""
        self.og = ""
        self.h1 = ""
        self._capture = ""
        self._parts: list[str] = []
        self._hidden = _Hidden()

    def set_cdata_mode(self, elem: str, **options: bool) -> None:
        # HTMLParser would otherwise consume </svg> or </template> as title text when an inner title omits </title>.
        if elem == "title" and (self._hidden.in_svg or self._hidden.in_template):
            return
        super().set_cdata_mode(elem, **options)

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in {"h1", "meta"}:
            self._hidden.exit_svgs()
        self._hidden.enter(tag, attrs)
        if self._hidden:
            return
        if self._capture == "h1" and tag in _H1_ENDS:
            self.handle_endtag("h1")
        if tag == "br" and self._capture:
            self._parts.append(" ")
        if tag == "meta" and not self.og:
            attributes = dict(attrs)
            names = (attributes.get("property") or "", attributes.get("name") or "")
            if any(name.lower() == "og:title" for name in names):
                self.og = (attributes.get("content") or "").strip()
        elif tag in {"title", "h1"} and not self._capture and not getattr(self, tag):
            self._capture = tag
            self._parts = []

    def handle_endtag(self, tag: str) -> None:
        if tag in {"h1", "body"}:
            self._hidden.exit_svgs()
        if self._hidden:
            self._hidden.exit(tag)
        elif tag == "body" and self._capture == "h1":
            self.handle_endtag("h1")
        elif tag == self._capture:
            setattr(self, tag, "".join(self._parts).strip())
            self._capture = ""

    def handle_data(self, data: str) -> None:
        if self._capture and not self._hidden:
            self._parts.append(data)
