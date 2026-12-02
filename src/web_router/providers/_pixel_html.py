"""HTML image-only tracking-pixel detection, parsed without treating comments or scripts as markup."""

from __future__ import annotations

from html.parser import HTMLParser

from web_router.constants_extract import (
    EXTRACT_PIXEL_CSS_IMPORTANT,
    EXTRACT_PIXEL_HTML_MAX_CHARS,
    EXTRACT_PIXEL_PX,
    EXTRACT_PIXEL_TEXT,
    HTML_PIXEL_CONTENT_TAGS,
    HTML_PIXEL_IGNORED_TAGS,
)


def is_image_only_tracking_pixel(content: str) -> bool:
    """Whether a short HTML body has no visible text and holds only tracking-pixel ``<img>`` elements."""
    if len(content) >= EXTRACT_PIXEL_HTML_MAX_CHARS:
        return False
    parser = _PixelHTMLParser()
    parser.feed(content)
    parser.close()
    if parser.has_visible_text or parser.has_other_content:
        return False
    # A `<noscript>` pixel next to `<script>` is an analytics fallback on a JS shell, not a pixel response.
    images = [attrs for attrs, in_noscript in parser.images if not (in_noscript and parser.has_script)]
    return bool(images) and all(_is_pixel_img(attrs) for attrs in images)


class _PixelHTMLParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.images: list[tuple[dict[str, str], bool]] = []
        self.has_visible_text = False
        self.has_other_content = False
        self.has_script = False
        self._ignored: list[str] = []
        self._noscript_depth = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        # In HTML5 `<body>` implicitly closes an unclosed `<head>`.
        if tag == "body" and "head" in self._ignored:
            del self._ignored[self._ignored.index("head") :]
        if tag == "script":
            self.has_script = True
        if self._ignored:
            if tag in HTML_PIXEL_IGNORED_TAGS:
                self._ignored.append(tag)
            return
        if tag in HTML_PIXEL_IGNORED_TAGS:
            self._ignored.append(tag)
            return
        if tag == "noscript":
            self._noscript_depth += 1
            return
        if tag == "img":
            attr_map: dict[str, str] = {}
            for key, value in attrs:
                attr_map.setdefault(key, value or "")
            self.images.append((attr_map, self._noscript_depth > 0))
        elif tag in HTML_PIXEL_CONTENT_TAGS:
            self.has_other_content = True

    def handle_endtag(self, tag: str) -> None:
        if self._ignored:
            if tag in self._ignored:
                # Pop from the last matching open ignored tag to stay resilient to malformed HTML.
                last = len(self._ignored) - 1 - self._ignored[::-1].index(tag)
                del self._ignored[last:]
            return
        if tag == "noscript" and self._noscript_depth > 0:
            self._noscript_depth -= 1

    def handle_data(self, data: str) -> None:
        if not self._ignored and data.strip():
            self.has_visible_text = True


def _inline_style(style: str) -> dict[str, str]:
    declarations: dict[str, str] = {}
    for item in style.split(";"):
        if ":" not in item:
            continue
        name, value = item.split(":", 1)
        if key := name.strip().lower():
            declarations[key] = value.strip()
    return declarations


def _dimension_px(attrs: dict[str, str], styles: dict[str, str], name: str) -> tuple[bool, float | None]:
    # Inline CSS takes precedence over HTML width/height attributes; ignore empty declarations.
    raw = styles.get(name, "").strip() or attrs.get(name, "").strip()
    if not raw:
        return False, None
    cleaned = EXTRACT_PIXEL_CSS_IMPORTANT.sub("", raw)
    match = EXTRACT_PIXEL_PX.match(cleaned)
    return True, (float(match.group(1)) if match else None)


def _is_pixel_img(attrs: dict[str, str]) -> bool:
    styles = _inline_style(attrs.get("style", ""))
    w_set, width = _dimension_px(attrs, styles, "width")
    h_set, height = _dimension_px(attrs, styles, "height")
    # Any explicit dimension above 1px (or non-pixel CSS size like `100%`) marks an ordinary image.
    if (w_set and (width is None or width > 1)) or (h_set and (height is None or height > 1)):
        return False
    if width == 1 and height == 1:
        return True
    label = f"{attrs.get('alt', '')}\n{attrs.get('title', '')}"
    return EXTRACT_PIXEL_TEXT.search(label) is not None
