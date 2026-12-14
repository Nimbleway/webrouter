"""Constants for HTML image-only tracking-pixel detection.

Kept apart from :mod:`web_router.constants_extract` so that file stays under the repository's line limit.
"""

from __future__ import annotations

import re
from typing import Final

EXTRACT_PIXEL_HTML_MAX_CHARS: Final = 2000
"""Raw HTML ceiling for image-only tracking-pixel checks: longer HTML pages are real documents or app shells."""

EXTRACT_PIXEL_ATTR_PX: Final = re.compile(r"^\s*(\d+(?:\.\d+)?)\s*(?:px)?\s*$", re.IGNORECASE)
"""A numeric pixel length in an ``<img>`` HTML ``width`` or ``height`` attribute: ``1``, ``1px``, ``800``."""

EXTRACT_PIXEL_CSS_PX: Final = re.compile(r"^\+?(?:(\d+(?:\.\d+)?|\.\d+)px|(0+(?:\.0+)?|\.0+))$", re.IGNORECASE)
"""A valid CSS pixel length (or unitless zero) in an inline style: ``1px``, ``800px``, ``0``."""

EXTRACT_PIXEL_CSS_LENGTH: Final = re.compile(
    r"^\+?(?:\d+(?:\.\d+)?|\.\d+)(?:%|em|rem|ex|ch|lh|rlh|vw|vh|vi|vb|vmin|vmax|"
    r"svw|svh|lvw|lvh|dvw|dvh|cqw|cqh|cqi|cqb|cqmin|cqmax|cm|mm|q|in|pc|pt)$"
    r"|^(?:calc|min|max|clamp|var|fit-content)\([^;]+\)$",
    re.IGNORECASE,
)
"""A valid non-pixel CSS length, percentage or sizing function that overrides an HTML dimension attribute."""

HTML_PIXEL_CSS_KEYWORDS: Final = frozenset(
    {
        "auto",
        "fit-content",
        "inherit",
        "initial",
        "max-content",
        "min-content",
        "revert",
        "revert-layer",
        "stretch",
        "unset",
    }
)
"""Valid CSS sizing keywords for ``width`` and ``height`` that override an HTML dimension attribute."""

HTML_PIXEL_MIN_NEUTRAL_KEYWORDS: Final = frozenset({"auto", "initial", "revert", "revert-layer", "unset"})
"""CSS keywords on ``min-width`` / ``min-height`` that reset the floor without enlarging a 1x1 image."""

EXTRACT_PIXEL_CSS_IMPORTANT: Final = re.compile(r"\s*!\s*important\s*$", re.IGNORECASE)
"""A trailing CSS ``!important`` qualifier on an inline ``<img>`` declaration."""

EXTRACT_PIXEL_CSS_COMMENT: Final = re.compile(r"/\*.*?(?:\*/|$)", re.DOTALL)
"""CSS comments stripped from an inline ``style`` attribute before splitting declarations."""

EXTRACT_PIXEL_IMG_LABEL: Final = re.compile(
    r"^\s*(?:an?\s+)?(?:"
    r"1\s*[x\u00d7]\s*1(?:\s*px)?(?:\s+(?:transparent|tracking|tracker|spacer)){0,2}\s+(?:image|pixel|gif|png|beacon)"
    r"|(?:transparent\s+)?(?:tracking|tracker)\s+(?:pixel|gif|image|beacon)"
    r"|(?:transparent\s+)?spacer\s+(?:pixel|gif)"
    r"|transparent\s+pixel"
    r")[\s.!?]*$",
    re.IGNORECASE,
)
"""Whole ``alt`` or ``title`` label on an unsized ``<img>`` that explicitly identifies it as a tracking pixel."""

HTML_PIXEL_DIM_ATTRS: Final = frozenset({"width", "height"})
"""Dimension attributes and CSS properties inspected on ``<img>`` elements."""

HTML_PIXEL_MIN_DIM_ATTRS: Final = frozenset({"min-width", "min-height"})
"""Inline CSS minimum-size properties that can enlarge a 1x1 ``<img>`` above a single pixel."""

HTML_PIXEL_LABEL_ATTRS: Final = ("alt", "title")
"""Image label attributes checked when an ``<img>`` omits explicit dimensions."""

HTML_PIXEL_IGNORED_TAGS: Final = frozenset({"head", "script", "style", "template", "title"})
"""HTML elements excluded from visible body content when checking for image-only tracking pixels."""

HTML_PIXEL_CONTENT_TAGS: Final = frozenset(
    {"audio", "button", "canvas", "embed", "form", "iframe", "input", "object", "select", "svg", "textarea", "video"}
)
"""Non-image media or interactive elements: a page holding one is not an image-only tracking pixel."""
