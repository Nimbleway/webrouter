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


class _Titles(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.title = ""
        self.og = ""
        self.h1 = ""
        self._capture = ""
        self._parts: list[str] = []
        self._hidden: list[str] = []

    def set_cdata_mode(self, elem: str, **options: bool) -> None:
        # HTMLParser would otherwise consume </svg> as title text when the icon omits </title>.
        if elem == "title" and self._hidden and self._hidden[0] == "svg":
            return
        super().set_cdata_mode(elem, **options)

    def _enter_hidden(self, tag: str) -> None:
        if not self._hidden:
            if tag in {"script", "style", "textarea", "svg"}:
                self._hidden.append(tag)
        elif (self._hidden[0] == "svg" and tag == "svg") or (
            self._hidden[-1] == "svg" and tag in {"foreignobject", "title", "desc"}
        ):
            self._hidden.append(tag)

    def _exit_svgs(self) -> None:
        # HTML headings can end unclosed SVGs, but stay hidden inside a graphic's own HTML content.
        while self._hidden and self._hidden[-1] == "svg":
            self._hidden.pop()

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in {"h1", "meta"}:
            self._exit_svgs()
        self._enter_hidden(tag)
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
            self._exit_svgs()
        if tag == "body" and self._capture == "h1" and not self._hidden:
            self.handle_endtag("h1")
        if self._hidden:
            # Closing the graphic also closes an unfinished title, description or foreignObject.
            if tag == "svg" and self._hidden[0] == "svg" and self._hidden[-1] != "svg":
                self._hidden.pop()
            if tag == self._hidden[-1]:
                self._hidden.pop()
        elif tag == self._capture:
            setattr(self, tag, "".join(self._parts).strip())
            self._capture = ""

    def handle_data(self, data: str) -> None:
        if self._capture and not self._hidden:
            self._parts.append(data)
