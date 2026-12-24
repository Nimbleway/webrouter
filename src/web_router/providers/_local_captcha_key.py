"""The solver's key, kept from its extension: that holds a placeholder, replaced as each request leaves.

The extension shares its settings with the pages it runs on, so a key written there could be read, and used, by any of
them. Here this process keeps the key, and the browser meets it only in a request already on its way to the solver.
"""

from __future__ import annotations

import base64
import json
import logging
import threading
from typing import Any
from urllib.parse import urljoin

from web_router.constants_captcha import EXTENSION_PLACEHOLDER_KEY, MSG_CAPTCHA_KEY_SWAP_LOST
from web_router.providers._captcha_extension import ResolvedSolver
from web_router.providers._local_cdp import CdpConnection

_LOG = logging.getLogger(__name__)


class KeySwap:
    """Puts the key into the requests one extension's worker sends to its solver, until :meth:`close`.

    Only that worker's requests are held, only those to the solver's own host, and only a key field holding exactly the
    placeholder is replaced. Once the connection is gone the browser sends requests as they are, so the solver
    refuses the placeholder: solving stops, and the key stays here.
    """

    def __init__(self, cdp: CdpConnection, worker: str, solver: ResolvedSolver) -> None:
        """Watch the worker that the session ``worker`` is attached to. ``cdp`` is this object's own from here on.

        Chromium keeps the session, and goes on holding the requests, when the worker stops or crashes and runs again.

        Raises:
            CdpError: if the browser cannot hold a worker's requests.
        """
        self._cdp = cdp
        self._key = solver.api_key
        self._field = solver.extension.key_field
        self._label = solver.extension.label
        self._closed = False
        cdp.call(
            "Fetch.enable", {"patterns": [{"urlPattern": urljoin(solver.extension.balance_url, "/*")}]}, session=worker
        )
        threading.Thread(target=self._run, name="web-router-captcha-key", daemon=True).start()

    def close(self) -> None:
        self._closed = True
        self._cdp.close()

    def _run(self) -> None:
        try:
            for event in self._cdp.events():
                if event.get("method") == "Fetch.requestPaused":
                    paused = event["params"]
                    changed = {"requestId": paused["requestId"], **self._with_key(paused["request"])}
                    self._cdp.send("Fetch.continueRequest", changed, session=event["sessionId"])
        except Exception as exc:  # Whatever it was, a connection left open would hold every later request for good.
            if not self._closed:
                _LOG.warning(MSG_CAPTCHA_KEY_SWAP_LOST, self._label, type(exc).__name__)
            self._cdp.close()

    def _with_key(self, request: dict[str, Any]) -> dict[str, str]:
        """What to change in ``request``: its body with the key in it, or nothing without the placeholder."""
        try:
            body = json.loads(b"".join(base64.b64decode(part["bytes"]) for part in request["postDataEntries"]))
            if body[self._field] != EXTENSION_PLACEHOLDER_KEY:
                return {}
        except (KeyError, TypeError, ValueError):
            return {}
        body[self._field] = self._key.get_secret_value()
        return {"postData": base64.b64encode(json.dumps(body).encode()).decode()}
