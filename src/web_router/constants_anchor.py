"""Anchor: its host, auth header, browser sessions and Perform Web Task browse.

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
# From Anchor's published OpenAPI spec and guides, not a live call: no account
# was available. See tests/providers/test_anchor_browser.py.
#
# ``stealth``, ``solve_captchas`` and ``proxy_country`` below are doc-derived
# too, from https://docs.anchorbrowser.io/essentials/stealth and
# https://docs.anchorbrowser.io/advanced/proxy, read 2026-09-24 -- unverified
# against a live call. See the provider module and test docstrings.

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
}
"""Normalized option -> where it goes in Anchor's body.

``profile`` is a name, not an id: Anchor keys profiles by the name chosen for
them. With ``persist``, a name Anchor does not have yet is created when the
session ends -- checked live on 2026-10-20, where a cookie and a localStorage
entry set in such a session were there in the next one opened on the name.

``timeout`` and ``idle_timeout`` nest under ``session.timeout``. Anchor's proxy
guide shows an optional ``type`` field (example: ``"anchor_residential"``) but
does not require one, so it is left unset -- ``provider_options`` reaches it.
"""

ANCHOR_CREDIT_LIMIT_FIELD = "credit_limit"
"""Under ``session``: the most credits, which are US dollars, the session may spend before Anchor ends it.

Sent only under a cost cap, as the price the cap holds for the session, so that the data Anchor bills on top
of the minutes ends the session instead of adding to its bill. https://docs.anchorbrowser.io/advanced/credit-limit
describes the field. Checked live on 2026-12-29, by ``tests/providers/test_anchor_browser_spend_limit_live.py``:
Anchor read the limit back and ended a session at it with ``exit_reason: "credit_limit"``; the creation fee,
the seconds and data with no proxy all counted. It ends a session some seconds after its data passes the
limit: one that fetched 30 MB in 6 seconds was ended 20 seconds in, at $0.0167 against a limit of $0.0142.
"""

ANCHOR_CONTROL_URL_FIELD = "live_view_url"
"""Anchor's live view, interactive unless the session was opened with ``session.live_view.read_only``."""

ANCHOR_SESSION_STATES: dict[str, BrowserState] = {
    "running": "running",
    "completed": "released",
    "failed": "failed",
}
"""Anchor's session ``status`` -> the normalized state.

The spec types ``status`` as a bare string and lists no values, so each entry
rests on thinner evidence than an enum: ``completed`` is from the spec's
session-history example, ``running`` from the async-session example in the
guides (llms-full.txt), and ``failed`` is inferred from the ``session.failed``
webhook event rather than seen as a status. No other value is guessed at; an
unlisted one raises. ``completed`` covers a session somebody ended and one
that ran out of time alike, and Anchor reports no reason beside it, so it reads
as ``released`` rather than as an ``expired`` nobody reported.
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

# Kernel's endpoints, field table and session states are in constants_kernel.py.

LOG_ANCHOR_SESSION_NOT_ENDED = "anchor: could not end task session %s (%s); it ends at Anchor's own timeout"
"""Debug log when ending a finished task's session fails; the task's answer is kept either way."""
