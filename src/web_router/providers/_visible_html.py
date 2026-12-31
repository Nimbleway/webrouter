"""What a reader sees of an HTML page, and the markup a browser runs."""

from __future__ import annotations

from html.parser import HTMLParser


def html_parts(content: str) -> tuple[str, str]:
    """The visible text, and the live markup: both without comments and inert templates.

    Whitespace inside the text is kept as it came: the length limits it is measured against count it.
    """
    parser = _VisibleHTML()
    parser.feed(content)
    parser.close()
    return "".join(parser.text).strip(), "".join(parser.live)


def is_inert_template(tag: str, attrs: list[tuple[str, str | None]]) -> bool:
    """Whether the tag alone counts as a hidden template: any `<template>` without a `shadowrootmode` attribute.

    A browser shows a `<template shadowrootmode="open">` as a component's content; the value is not checked here.
    One inside a hidden template stays hidden whatever its attributes, which each caller must track.
    """
    return tag == "template" and all(name != "shadowrootmode" for name, _ in attrs)


class _VisibleHTML(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.text: list[str] = []
        self.live: list[str] = []
        self._hidden: list[str] = []

    @property
    def _in_template(self) -> bool:
        return self._hidden[:1] == ["template"]

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        inert = is_inert_template(tag, attrs) or (tag == "template" and self._in_template)
        if not (self._in_template or inert):
            self.live.append(self.get_starttag_text() or "")
        if inert or tag in {"script", "style"}:
            self._hidden.append(tag)
        elif not self._hidden:
            self.text.append(" ")

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in {"script", "style"}:  # The slash means nothing here: the body runs to the closing tag.
            self.handle_starttag(tag, attrs)
            self.set_cdata_mode(tag)
        elif not self._hidden:
            self.live.append(self.get_starttag_text() or "")
            self.text.append(" ")

    def handle_endtag(self, tag: str) -> None:
        if not self._hidden:
            self.text.append(" ")
        elif tag == self._hidden[-1]:
            self._hidden.pop()

    def handle_comment(self, data: str) -> None:
        del data
        if not self._hidden:
            self.text.append(" ")

    def handle_data(self, data: str) -> None:
        if not self._in_template:
            self.live.append(data)
        if not self._hidden:
            self.text.append(data)
