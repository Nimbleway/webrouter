"""Anchor: its host, auth header, browser sessions, Perform Web Task browse and Web Unlocker extract.

Kept apart from :mod:`web_router.constants`, which every other provider's
settings share, so that file stops growing. Anchor's variable and its rows in
the method tables stay there, beside every other backend's.
"""

from __future__ import annotations

from typing import Any

from web_router.types import (
    REQUEST_VALUE,
    BrowserField,
    BrowserFieldRow,
    BrowserState,
    FieldPath,
    JobState,
    StealthLevel,
)

# --- Anchor browser ---------------------------------------------------------
# From Anchor's published OpenAPI spec and guides, then checked against live
# sessions: every mapped option and both session states below were seen live,
# the last on 2026-12-11. See tests/providers/test_anchor_browser.py and
# tests/providers/test_anchor_browser_live.py.

ANCHOR_BASE_URL = "https://api.anchorbrowser.io"
ANCHOR_OPEN_PATH = "/v1/sessions"
ANCHOR_SESSION_PATH = "/v1/sessions/{session_id}"
"""Read with ``GET``, ended with ``DELETE``. ``DELETE /v1/sessions/all`` ends every session on the account."""

ANCHOR_API_KEY_HEADER = "anchor-api-key"

ANCHOR_SECONDS_PER_MINUTE = 60
"""Anchor takes both of its timeouts in whole minutes; ours are seconds."""

ANCHOR_STEALTH: dict[StealthLevel, dict[FieldPath, Any]] = {
    "off": {("browser", "extra_stealth", "active"): False},
    "low": {("browser", "extra_stealth", "active"): True},
    "high": {("browser", "extra_stealth", "active"): True},
}
"""Stealth level -> the fields it sets.

Anchor has one stealth tier, ``extra_stealth``, not two: the docs describe no
separate "advanced" setting a ``high`` request could reach beyond what ``low``
already turns on, so both send the same field. The docs describe no baseline
stealth Anchor applies on its own, so ``off`` is read as "no stealth beyond
whatever Anchor's plain Chrome does by default" -- that reading is unconfirmed.
"""

ANCHOR_FIELDS: dict[str, BrowserFieldRow] = {
    "timeout": ("session", "timeout", "max_duration"),
    "idle_timeout": ("session", "timeout", "idle_timeout"),
    "solve_captchas": ("browser", "captcha_solver", "active"),
    "stealth": ANCHOR_STEALTH,
    "proxy_country": BrowserField(
        {("session", "proxy", "active"): True, ("session", "proxy", "country_code"): REQUEST_VALUE},
        case="lower",
    ),
    "profile": ("browser", "profile", "name"),
    "persist_profile": ("browser", "profile", "persist"),
    "headless": ("browser", "headless", "active"),
    "viewport": ("browser", "viewport"),
}
"""Normalized option -> where it goes in Anchor's body.

``profile`` is a name, not an id: Anchor keys profiles by the name chosen for
them. With ``persist``, a name Anchor does not have yet is created when the
session ends -- checked live on 2026-10-20, where a cookie and a localStorage
entry set in such a session were there in the next one opened on the name.

``timeout`` and ``idle_timeout`` nest under ``session.timeout``, in minutes.
Anchor's proxy guide shows an optional ``type`` field (example:
``"anchor_residential"``) but does not require one, so it is left unset --
``provider_options`` reaches it.

``viewport`` is placed whole, as its ``width`` and ``height``; unset, Anchor's
reference gives 1440x900. On 2026-12-11 a session opened with ``headless``, a
1024x768 viewport and both timeouts reported each under ``configuration`` when
read back, and its page measured 1024x768. A headless page's outer height
equals its inner height; a headful one's was 87 pixels taller, its window frame.
"""

ANCHOR_SOLVER_PARTNER: frozenset[str] = frozenset({"proxy_country"})
"""What ``solve_captchas=True`` is missing when it is set with neither a proxy nor a profile.

Anchor's solver needs an active proxy or a browser profile. Seen live on 2026-12-29: with neither, the session
call answers 400, "CAPTCHA solving requires an active proxy configuration"; with a profile's name and no proxy,
the session opens. Either is enough, which a ``co_requirements`` row cannot say, since it reads every partner as
needed. So the provider checks it, and names the proxy: ``auto`` passes no profile on, which makes the proxy the
partner that fixes a call through it.
"""

ANCHOR_SOLVER_SERVED_BY: tuple[FieldPath, ...] = (("session", "proxy", "active"), ("browser", "profile", "name"))
"""Where ``provider_options`` can give the solver what it needs: a proxy the caller configures, their own
included, or a profile's name. A true value at either counts as the partner, as the two mapped options do."""

MSG_ANCHOR_SOLVER_ALONE = (
    "It is needed beside solve_captchas=True unless profile is set: Anchor's solver runs with a proxy or a browser "
    "profile. Set proxy_country or profile, leave solve_captchas unset, or name a vendor that needs neither."
)
"""Follows :data:`~web_router.constants.MSG_MISSING_PARAMETERS` when the solver is the one option a request to
Anchor set without a partner. The shared advice names the proxy alone, which would have a caller pay for proxy
traffic when a profile is all the solver needs."""

ANCHOR_CONTROL_URL_FIELD = "live_view_url"
"""Anchor's live view, interactive unless the session was opened with ``session.live_view.read_only``."""

ANCHOR_SESSION_STATES: dict[str, BrowserState] = {
    "running": "running",
    "completed": "released",
    "failed": "failed",
}
"""Anchor's session ``status`` -> the normalized state.

The spec types ``status`` as a bare string and lists no values. ``running`` and
``completed`` were seen live on 2026-12-11: ``running`` while a session is open,
``completed`` at once after ``DELETE`` and after a session ran out of idle time.
``failed`` was not seen: it is from the ``session.failed`` webhook event, and the
session-history endpoint accepts it as a ``status`` filter where it answers 500
for an unknown value such as ``error``. Every one of the 500 most recent sessions
on the account it was checked against was ``completed``. No other value is
guessed at; an unlisted one raises.

``completed`` covers a session somebody ended and one that ran out of time
alike. A session's ``exit_reason`` can name which (``stopped``,
``idle_timeout``, ``max_duration``), but it was still null for each session
ended in that check, so it is not read, and ``completed`` reads as ``released``
rather than as an ``expired`` nobody reported.
"""

# --- Anchor browse ------------------------------------------------------------
# Anchor's Perform Web Task, from its API reference
# (docs.anchorbrowser.io/api-reference/ai-tools/perform-web-task) and checked
# against live tasks on 2026-12-10. See tests/providers/test_anchor_browse.py.

ANCHOR_TASK_PATH = "/v1/tools/perform-web-task"
ANCHOR_TASK_STATUS_PATH = "/v1/tools/perform-web-task/{job_id}/status"

ANCHOR_BROWSE_FIELDS: dict[str, str] = {
    "start_url": "url",
    "output_schema": "output_schema",
    "max_steps": "max_steps",
}
"""Normalized browse option -> Anchor's task field. The task itself is ``prompt``.

``output_schema`` travels as an object, and its answer comes back as a JSON
string in ``result.result``: checked live on 2026-12-10.
"""

ANCHOR_ASYNC_BODY: dict[str, bool] = {"async": True}
"""Sent with every task, so the start call answers with a ``workflow_id`` to poll instead of blocking."""

ANCHOR_TASK_STATES: dict[str, JobState] = {
    "running": "running",
    "RUNNING": "running",
    "COMPLETED": "completed",
    "FAILED": "failed",
}
"""Anchor's task ``status`` -> the normalized state.

The start call answers ``running`` in lower case and the status call in upper
case, both seen live. ``COMPLETED`` only means the workflow ran: a task whose
agent failed, that asked for a model Anchor does not offer, or whose session was
ended mid-run is ``COMPLETED`` too, with ``result.status`` set to ``error``.
Seen live on 2026-12-10, so the provider reads that field before calling a task
done.
"""

ANCHOR_TASK_SUCCESS = "success"
"""``result.status`` on a task whose agent finished; anything else is a failure, its reason in ``result.error``."""

# --- Anchor extract -----------------------------------------------------------
# Anchor's Web Unlocker, from its guide (docs.anchorbrowser.io/advanced/web-unlocker) and checked against
# live fetches on 2026-12-28. See tests/providers/test_anchor_extract_live.py.

ANCHOR_EXTRACT_PATH = "/v1/tools/fetch/webpage"

ANCHOR_EXTRACT_TIMEOUT = 150.0
"""Seconds one fetch may take. Anchor caps a fetch at about two minutes, the time it may spend solving a
challenge, and asks for a client timeout of at least 120 seconds."""

MSG_ANCHOR_NOT_HTML = "Anchor fetched {content_type}, which it passes through as served, not an HTML page"
"""A body whose ``Content-Type`` is not a page's. Anchor passes it through under its own type: its reference lists a
PDF, a download, JSON, XML and plain text, and a PDF, JSON and plain text did on 2026-12-28. None of them is the HTML
a caller asked for."""

ANCHOR_UNTYPED = "a body with no content type"
"""What :data:`MSG_ANCHOR_NOT_HTML` names when Anchor's answer carries no ``Content-Type`` at all."""

ANCHOR_BINARY_ENCODING = "base64"
"""The ``encoding`` beside a kept body that is not UTF-8 text, such as a PDF: its bytes, Base64-encoded.

The unlocker answers with the bytes themselves, so the encoding is ours, not Anchor's: it is what lets ``raw``
hold a body JSON cannot carry. A body that is text is kept as text and has no ``encoding``.
"""

# Kernel's endpoints, field table and session states are in constants_kernel.py.

LOG_ANCHOR_SESSION_NOT_ENDED = "anchor: could not end task session %s (%s); it ends at Anchor's own timeout"
"""Debug log when ending a finished task's session fails; the task's answer is kept either way."""
