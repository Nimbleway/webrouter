"""HTML image-only tracking-pixel detection, parsed without treating comments or scripts as markup."""

from __future__ import annotations

from html.parser import HTMLParser

from web_router.constants_extract_pixel import (
    EXTRACT_PIXEL_ATTR_PX,
    EXTRACT_PIXEL_CSS_COMMENT,
    EXTRACT_PIXEL_CSS_IMPORTANT,
    EXTRACT_PIXEL_CSS_LENGTH,
    EXTRACT_PIXEL_CSS_PX,
    EXTRACT_PIXEL_HTML_MAX_CHARS,
    EXTRACT_PIXEL_IMG_LABEL,
    HTML_PIXEL_CONTENT_TAGS,
    HTML_PIXEL_CSS_KEYWORDS,
    HTML_PIXEL_DIM_ATTRS,
    HTML_PIXEL_IGNORED_TAGS,
    HTML_PIXEL_LABEL_ATTRS,
    HTML_PIXEL_MIN_DIM_ATTRS,
    HTML_PIXEL_MIN_NEUTRAL_KEYWORDS,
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
        if tag in HTML_PIXEL_IGNORED_TAGS:
            self._ignored.append(tag)
            return
        if self._ignored:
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


def _parse_css_dimension(value: str, *, is_min: bool = False) -> tuple[bool, float | None]:
    if not value:
        return False, None
    if match := EXTRACT_PIXEL_CSS_PX.match(value):
        return True, float(match.group(1) or match.group(2))
    lowered = value.lower()
    if is_min and lowered in HTML_PIXEL_MIN_NEUTRAL_KEYWORDS:
        return True, 0.0
    if lowered in HTML_PIXEL_CSS_KEYWORDS or EXTRACT_PIXEL_CSS_LENGTH.match(value):
        return True, None
    return False, None


def _inline_dimensions(style: str) -> dict[str, float | None]:
    # Track normal and `!important` declarations separately so an earlier `!important` beats a later normal one,
    # while invalid CSS values (such as nonzero unitless `width: 1`) are discarded before cascade.
    normal: dict[str, float | None] = {}
    important: dict[str, float | None] = {}
    for item in EXTRACT_PIXEL_CSS_COMMENT.sub(" ", style).split(";"):
        if ":" not in item:
            continue
        name, raw_value = item.split(":", 1)
        key = name.strip().lower()
        is_min = key in HTML_PIXEL_MIN_DIM_ATTRS
        if not is_min and key not in HTML_PIXEL_DIM_ATTRS:
            continue
        cleaned, is_important = EXTRACT_PIXEL_CSS_IMPORTANT.subn("", raw_value.strip())
        valid, px = _parse_css_dimension(cleaned.strip(), is_min=is_min)
        if not valid:
            continue
        (important if is_important else normal)[key] = px
    return {**normal, **important}


def _dimension_px(attrs: dict[str, str], styles: dict[str, float | None], name: str) -> tuple[bool, float | None]:
    # Valid inline CSS declarations take precedence over HTML width/height attributes.
    if name in styles:
        return True, styles[name]
    raw = attrs.get(name, "").strip()
    if not raw:
        return False, None
    match = EXTRACT_PIXEL_ATTR_PX.match(raw)
    return True, (float(match.group(1)) if match else None)


def _is_pixel_img(attrs: dict[str, str]) -> bool:
    styles = _inline_dimensions(attrs.get("style", ""))
    w_set, width = _dimension_px(attrs, styles, "width")
    h_set, height = _dimension_px(attrs, styles, "height")
    # Any explicit dimension above 1px (or valid non-pixel CSS size like `100%` or `auto`) marks an ordinary image.
    if (w_set and (width is None or width > 1)) or (h_set and (height is None or height > 1)):
        return False
    # A CSS `min-width` / `min-height` floor above 1px (or non-pixel length) enlarges a 1x1 `<img>` at render time.
    for prop in HTML_PIXEL_MIN_DIM_ATTRS:
        if prop in styles and ((floor := styles[prop]) is None or floor > 1):
            return False
    if width == 1 and height == 1:
        return True
    labels = [value for attr in HTML_PIXEL_LABEL_ATTRS if (value := attrs.get(attr, "").strip())]
    return bool(labels) and all(EXTRACT_PIXEL_IMG_LABEL.match(label) is not None for label in labels)
