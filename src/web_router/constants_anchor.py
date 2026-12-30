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

ANCHOR_CREDITS_FIELD = "credits_used"
"""On a session: what Anchor charged it, in credits, which are US dollars. A decimal string, ``"0.06045"``.

It covers the browser Anchor created, its seconds, its data and the task's AI steps. A task's own answer states
no cost, and every task here runs in a session Anchor opens for it, so an ended session's figure is what the
task cost. Seen live on 2026-12-30: ``"0.00000"`` while the session still ran, the figure in a read made at
once after the session was ended, and the same figure 60 seconds later.
"""

ANCHOR_SESSION_PARAM = "sessionId"
"""The query parameter that runs a task in a session that exists, where Anchor otherwise opens one for it.

No option sets it: ``provider_options`` reaches the body. A caller can still get it onto the request that starts
a task, through the client's ``params`` or a request hook, so it is read off that request as it went out. Such a
session's ``credits_used`` covers whatever else ran in it, so it does not say what one task cost; Anchor's
pricing page says to give a task a session of its own to measure it.
"""

ANCHOR_SESSION_ID_FIELD = "session_id"
"""Where a session read back says which session it is: "The unique identifier of the session", in Anchor's
reference.

Live records carry an ``id`` too, which the reference does not list. On 2026-12-30 it was the session's id
while the session ran and another id once the session had ended, so it is not read.
"""

ANCHOR_CREDITS_PATTERN = r"[0-9]+(\.[0-9]+)?"
"""A figure as Anchor states it: plain decimal text, the whole of the value. ``float()`` reads more than that
-- digit separators (``"1_000"``), an exponent, a sign, spaces, other scripts' digits -- and none of it is a
figure Anchor stated."""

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
"""Debug log when ending a finished task's session fails; the task's answer is kept either way.

Like :data:`LOG_ANCHOR_SESSION_NOT_READ`, it names the failure's type and HTTP status, never its message: an HTTP
error's message quotes the reply, and a reply about a session can name the account's key.
"""

LOG_ANCHOR_SESSION_NOT_READ = "anchor: could not read what task session %s cost (%s); its answer states no cost"
"""Debug log when reading an ended session back fails; the task's answer is kept, with no cost on it."""

MSG_ANCHOR_SESSION_NOT_AN_OBJECT = "the reply is JSON, but not an object, so it is no session"
"""Why a session read with a success status states nothing: what :data:`LOG_ANCHOR_SESSION_NOT_READ` then names."""

MSG_ANCHOR_SESSION_NO_CREDITS = "the reply has no credits_used, so it is no session that ended"
"""The same, for an object without the figure: an empty one, or an error sent with a success status."""

MSG_ANCHOR_CREDITS_NOT_A_COST = "the reply's credits_used is not a figure above zero"
"""The same, for a figure that is not what a task cost: zero, which a session reads while it runs, or no plain
decimal. None of the three quotes the reply, which can name the account's key."""

MSG_ANCHOR_SESSION_ANOTHER = "the reply names another session, or none"
"""The same, for a record whose ``session_id`` is not that of the session asked for: its charge is not known
to be this task's."""

MSG_ANCHOR_SESSION_NOT_THE_TASKS = (
    "this provider holds no record of starting the task in a session Anchor opened for it"
)
"""Why a session is not read at all: its task was started elsewhere, or sent into a session of the caller's
(:data:`ANCHOR_SESSION_PARAM`), so the session may be charged for more than the task. Or the task was seen to
be over before, and the record of its start let go then."""

MSG_ANCHOR_HTTP_FAILURE = "{error}, HTTP {status}"
"""What the two logs name for a failure that has an HTTP status: the error's type, then the status. A failure
with none is named by its type alone."""
