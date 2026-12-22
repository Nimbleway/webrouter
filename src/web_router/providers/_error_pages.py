"""A page that is not the page asked for is a failed fetch, not a document: so ``auto`` tries the next backend for it.

Every backend's answer passes through :func:`split_error_pages`, so the rule
is the same whichever one served the call: an error status, a bot challenge
or a login wall lands in ``failures`` naming why; a junk page (:func:`junk`)
stays a document whose warning tells ``auto`` to try the next backend.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from html.parser import HTMLParser
from http import HTTPStatus
from urllib.parse import urlsplit

from web_router.constants import MSG_EXTRACT_BAD_STATUS
from web_router.constants_extract import (
    EXTRACT_CHALLENGE_HTML_MARKERS,
    EXTRACT_CHALLENGE_MARKERS,
    EXTRACT_CHALLENGE_TITLE,
    EXTRACT_COUNTRY_SECOND_LEVELS,
    EXTRACT_LOGIN_MARKERS,
    EXTRACT_LOGIN_TITLE,
    EXTRACT_LOGIN_URL_PARTS,
    EXTRACT_NEAR_EMPTY_CHARS,
    EXTRACT_PIXEL_MAX_CHARS,
    EXTRACT_PIXEL_TEXT,
    EXTRACT_RAW_PDF,
    EXTRACT_RAW_PDF_PREFIX,
    EXTRACT_SHORTENER_HOSTS,
    EXTRACT_WALL_MAX_CHARS,
    HTML_NON_TEXT_TAGS,
    MSG_EXTRACT_CHALLENGE,
    MSG_EXTRACT_LOGIN_WALL,
    MSG_EXTRACT_NEAR_EMPTY,
    MSG_EXTRACT_OFF_SITE,
    MSG_EXTRACT_RAW_PDF,
    MSG_EXTRACT_TRACKER_PIXEL,
)
from web_router.providers._delegated import is_delegated
from web_router.providers._extract_title import html_title, titled
from web_router.providers._pixel_html import is_image_only_tracking_pixel
from web_router.providers._url_match import asked_for, bare_url, owners
from web_router.types import ExtractedDocument, ExtractFailure, ExtractResponse
from web_router.types_errors import ERROR_KIND_TARGET, ERROR_KIND_UPSTREAM, TARGET_GONE_STATUSES


def _failure(document: ExtractedDocument, reason: str, asked: str | None = None) -> ExtractFailure:
    """A page that is not the one asked for, as a failure: the site's own "gone" is ``target``, else ``upstream``.

    A 404 or 410 is the site saying the page is not there, and every backend
    would read the same; a challenge, a login wall or a 5xx is what this
    backend met, and another may get past it. A 404 reached by a redirect from
    ``asked`` is the landing page's, so it stays ``upstream``.
    """
    status = document.status_code
    # A redirect that landed on an error page says nothing certain about the URL asked for: another backend may read it.
    redirected = asked is not None and bare_url(asked) != bare_url(document.url)
    gone = status in TARGET_GONE_STATUSES and not redirected
    kind = ERROR_KIND_TARGET if gone else ERROR_KIND_UPSTREAM
    return ExtractFailure(url=asked or document.url, error=reason, kind=kind, status_code=status)


def split_error_pages(
    documents: Iterable[ExtractedDocument], asked: Sequence[str] = (), reported: Iterable[str] = ()
) -> tuple[list[ExtractedDocument], list[ExtractFailure]]:
    """The documents worth returning, and each page that is not the one asked for as a failure saying why.

    A page with a 4xx or 5xx status fails whatever it says: a site's "not
    found" page read as content is the error the caller most needs to see. A
    junk page (:func:`junk`) is kept with its warnings; ``auto`` reads them.

    ``asked`` is the batch of URLs the call carried: a failure is named by the
    one it answers rather than by where a redirect landed, so the caller sees
    the address they asked for and ``auto`` retries that address. That is told
    as :func:`~._url_match.owners` tells it, with ``reported`` the URLs the
    backend itself reported failed; error pages no URL can be told for fail the
    requested URLs nothing answered (:func:`_unanswered`).
    """
    pages, claimed = list(documents), list(reported)
    named = owners([page.url for page in pages], asked, claimed) if asked else [None] * len(pages)
    kept: list[tuple[ExtractedDocument, str | None]] = []
    failed: list[ExtractFailure] = []
    strays: list[ExtractFailure] = []
    for document, owner in zip(pages, named, strict=True):
        reason = not_the_page(document)
        if reason is None:
            kept.append((_warned(document if is_delegated() else titled(document), owner), owner))
        else:
            (failed if owner else strays).append(_failure(document, reason, owner))
    if strays and asked and all(owner for _, owner in kept):
        strays = _unanswered(strays, asked, {o for o in named if o} | {o for u in claimed for o in asked_for(u, asked)})
    return [document for document, _ in kept], [*failed, *strays]


def _unanswered(strays: list[ExtractFailure], asked: Sequence[str], claimed: set[str]) -> list[ExtractFailure]:
    """Error pages no requested URL can be told for, as a failure of each requested URL nothing answered.

    Two URLs redirected to two sign-in walls cannot be told apart, but both
    were met, so each fails with the reasons and ``auto`` retries the URLs
    asked for rather than the walls. With every URL answered they keep their own.
    """
    unanswered = [url for url in asked if url not in claimed]
    if not unanswered:
        return strays
    reason = "; ".join(dict.fromkeys(stray.error for stray in strays))
    return [ExtractFailure(url=url, error=reason, kind=ERROR_KIND_UPSTREAM) for url in unanswered]


def named_failures(response: ExtractResponse, asked: Sequence[str]) -> ExtractResponse:
    """``response`` with each failure the backend reported named by the requested URL it answers.

    A backend may name a failure by where a redirect landed. Told as
    :func:`~._url_match.owners` tells it, with the documents and the failures
    claiming requested URLs together, so ``auto`` retries the URL asked for.
    One whose owner cannot be told keeps its own URL. A ``target`` kind read
    from a page a redirect reached is that page's, so it becomes ``upstream``.
    """
    if not response.failures:
        return response
    answered = [document.url for document in response.documents] + [failure.url for failure in response.failures]
    named = owners(answered, asked)[len(response.documents) :]
    failures = [_renamed(failure, owner) for failure, owner in zip(response.failures, named, strict=True)]
    return response.model_copy(update={"failures": failures})


def _renamed(failure: ExtractFailure, owner: str | None) -> ExtractFailure:
    if owner is None or owner == failure.url:
        return failure
    redirected = bare_url(owner) != bare_url(failure.url)
    kind = ERROR_KIND_UPSTREAM if redirected and failure.kind == ERROR_KIND_TARGET else failure.kind
    return failure.model_copy(update={"url": owner, "kind": kind})


def not_the_page(document: ExtractedDocument) -> str | None:
    """Why ``document`` is not the page asked for -- an error status, a challenge, a login wall -- or ``None``."""
    status = document.status_code
    if status is not None and status >= HTTPStatus.BAD_REQUEST:
        return MSG_EXTRACT_BAD_STATUS.format(status=status)
    if _is_login_path(urlsplit(document.url).path):
        return MSG_EXTRACT_LOGIN_WALL
    # Measured on the text a reader sees: a challenge page's inline scripts alone can run its HTML past the limit.
    visible, active_html = _extract_html_parts(document)
    if len(visible) >= EXTRACT_WALL_MAX_CHARS:
        return None
    title = document.title or html_title(document)
    if EXTRACT_CHALLENGE_TITLE.search(title):
        return MSG_EXTRACT_CHALLENGE
    if EXTRACT_LOGIN_TITLE.search(title):
        return MSG_EXTRACT_LOGIN_WALL
    visible_lower = visible.casefold()
    if any(marker in visible_lower for marker in EXTRACT_CHALLENGE_MARKERS) or any(
        marker in active_html.casefold() for marker in EXTRACT_CHALLENGE_HTML_MARKERS
    ):
        return MSG_EXTRACT_CHALLENGE
    if any(marker in visible_lower for marker in EXTRACT_LOGIN_MARKERS):
        return MSG_EXTRACT_LOGIN_WALL
    return None


def _is_login_path(path: str) -> bool:
    """Whether ``path`` is a login route itself or sits under one, not merely a longer name sharing its start."""
    return any(path == part or path.startswith(f"{part}/") for part in EXTRACT_LOGIN_URL_PARTS)


def junk(document: ExtractedDocument, asked: str | None = None) -> list[str]:
    """The warnings ``document`` earns as junk: near-empty, a tracking pixel, a PDF's raw bytes, another site.

    The raw-PDF check reads the body as it came, not :func:`_text`: a PDF a backend returned unparsed begins with
    its file header whatever format it was filed under.
    """
    text = _text(document)
    pixel = (
        len(text) < EXTRACT_PIXEL_MAX_CHARS and EXTRACT_PIXEL_TEXT.search(f"{document.title}\n{text}") is not None
    ) or (document.format == "html" and is_image_only_tracking_pixel(document.content))
    flags = (
        (MSG_EXTRACT_NEAR_EMPTY, 0 < len(text) < EXTRACT_NEAR_EMPTY_CHARS),
        (MSG_EXTRACT_TRACKER_PIXEL, pixel),
        (MSG_EXTRACT_RAW_PDF, EXTRACT_RAW_PDF.match(document.content[:EXTRACT_RAW_PDF_PREFIX]) is not None),
        (MSG_EXTRACT_OFF_SITE, asked is not None and off_site(asked, document.url)),
    )
    return [warning for warning, flagged in flags if flagged]


def off_site(asked: str, landed: str) -> bool:
    """Whether ``landed`` is on another site than ``asked``: ``shop.com`` to ``shop.de`` is not, an ad host is."""
    shortener = (urlsplit(asked).hostname or "").removeprefix("www.") in EXTRACT_SHORTENER_HOSTS
    return not shortener and "" not in (_site(asked), _site(landed)) and _site(asked) != _site(landed)


def _site(url: str) -> str:  # The name a host is registered under: `example` for www.example.com, shop.example.co.uk
    labels = (urlsplit(url).hostname or "").removeprefix("www.").split(".")
    country_suffix = len(labels) > 2 and len(labels[-1]) == 2 and labels[-2] in EXTRACT_COUNTRY_SECOND_LEVELS
    return labels[-3 if country_suffix else -2] if len(labels) > 1 else labels[0]


class _VisibleHTMLText(HTMLParser):
    """Collect visible text and non-template, non-comment HTML markup from an HTML document."""

    def __init__(self, content: str) -> None:
        super().__init__(convert_charrefs=True)
        self._parts: list[str] = []
        self._active_html: list[str] = []
        self._ignored: list[str] = []
        self._template_depth = 0
        # Precompute last closing offsets for `<script>` / `<style>` so `<script/>...` without a closing tag stays safe.
        lower = content.lower()
        self._last_raw_close = {tag: lower.rfind(f"</{tag}") for tag in ("script", "style")}
        self._line_starts = [0]
        pos = 0
        for line in content.splitlines(keepends=True):
            pos += len(line)
            self._line_starts.append(pos)

    def _current_offset(self) -> int:
        line, col = self.getpos()
        idx = line - 1
        return (self._line_starts[idx] if 0 <= idx < len(self._line_starts) else 0) + col

    def _push_ignored(self, tag: str) -> None:
        # Only `<template>` nests in HTML; avoid double-pushing `<script>` / `<style>` after a `<script/>`.
        if tag != "template" and self._ignored and self._ignored[-1] == tag:
            return
        self._ignored.append(tag)
        if tag == "template":
            self._template_depth += 1

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        del attrs
        if tag == "template":
            self._push_ignored(tag)
            return
        if self._template_depth == 0 and (raw := self.get_starttag_text()):
            self._active_html.append(raw)
        if tag in HTML_NON_TEXT_TAGS:
            self._push_ignored(tag)
        elif not self._ignored:
            self._parts.append(" ")

    def handle_endtag(self, tag: str) -> None:
        if self._ignored:
            if self._ignored[-1] == tag:
                popped = self._ignored.pop()
                if popped == "template":
                    self._template_depth -= 1
                return
            for idx in range(len(self._ignored) - 1, -1, -1):
                if self._ignored[idx] == tag:
                    for popped in self._ignored[idx:]:
                        if popped == "template":
                            self._template_depth -= 1
                    del self._ignored[idx:]
                    return
            return
        self._parts.append(" ")

    def handle_startendtag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        del attrs
        if self._template_depth == 0 and tag != "template" and (raw := self.get_starttag_text()):
            self._active_html.append(raw)
        if tag in self._last_raw_close and self._last_raw_close[tag] > self._current_offset():
            self._push_ignored(tag)
            return
        if not self._ignored:
            self._parts.append(" ")

    def handle_comment(self, data: str) -> None:
        del data
        if not self._ignored:
            self._parts.append(" ")

    def handle_data(self, data: str) -> None:
        if self._template_depth == 0:
            self._active_html.append(data)
        if not self._ignored:
            self._parts.append(data)

    def text(self) -> str:
        return " ".join("".join(self._parts).split())

    def active_html(self) -> str:
        return "".join(self._active_html)


def _extract_html_parts(document: ExtractedDocument) -> tuple[str, str]:
    if document.format != "html":
        return document.content.strip(), document.content
    parser = _VisibleHTMLText(document.content)
    parser.feed(document.content)
    parser.close()
    return parser.text(), parser.active_html()


def _text(document: ExtractedDocument) -> str:
    return _extract_html_parts(document)[0]


def _warned(document: ExtractedDocument, asked: str | None) -> ExtractedDocument:
    if found := [warning for warning in junk(document, asked) if warning not in document.warnings]:
        return document.model_copy(update={"warnings": [*document.warnings, *found]})
    return document
