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
from urllib.parse import urlsplit

from web_router.constants_captcha import EXTENSION_PLACEHOLDER_KEY, MSG_CAPTCHA_KEY_SWAP_LOST
from web_router.providers._captcha_extension import ResolvedSolver
from web_router.providers._local_cdp import CdpConnection, CdpError

_LOG = logging.getLogger(__name__)


def _origin(url: str) -> str:
    """``url`` up to its path, the slash included: without it, another host could start the same way."""
    parts = urlsplit(url)
    return f"{parts.scheme}://{parts.netloc}/"


class KeySwap:
    """Puts the key into the requests one extension's worker sends to its solver, until :meth:`close`.

    Only that worker is attached to, only the solver's own host is watched, and only a ``clientKey`` holding exactly
    the placeholder is replaced. Once the connection is gone the browser sends requests as they are, so the solver
    refuses the placeholder: solving stops, and the key stays here.
    """

    def __init__(self, cdp: CdpConnection, session: str, worker: dict[str, Any], solver: ResolvedSolver) -> None:
        """Watch ``worker``, a target ``session`` is attached to. ``cdp`` is this object's own from here on.

        Raises:
            CdpError: if the browser cannot hold a worker's requests.
        """
        self._cdp = cdp
        self._key = solver.api_key
        self._label = solver.extension.label
        self._watched = {"patterns": [{"urlPattern": f"{_origin(solver.extension.balance_url)}*"}]}
        self._origin = _origin(worker["url"])
        self._attached = {worker["targetId"]}
        self._closed = False
        cdp.call("Fetch.enable", self._watched, session=session)
        threading.Thread(target=self._run, name="web-router-captcha-key", daemon=True).start()

    def close(self) -> None:
        self._closed = True
        self._cdp.close()

    def _run(self) -> None:
        try:
            # Sent from here, not called: a call would drop the event of a worker that starts meanwhile.
            self._cdp.send("Target.setDiscoverTargets", {"discover": True, "filter": [{"type": "service_worker"}]})
            for event in self._cdp.events():
                self._handle(event)
        except (OSError, ValueError, KeyError, CdpError) as exc:
            if not self._closed:
                _LOG.warning(MSG_CAPTCHA_KEY_SWAP_LOST, self._label, type(exc).__name__)
            self._cdp.close()

    def _handle(self, event: dict[str, Any]) -> None:
        method, params = event.get("method"), event.get("params", {})
        if method == "Fetch.requestPaused":
            changed = self._with_key(params["request"])
            self._cdp.send(
                "Fetch.continueRequest", {"requestId": params["requestId"], **changed}, session=event["sessionId"]
            )
        elif method == "Target.targetCreated" and self._is_new(params["targetInfo"]):
            # The worker crashed or was stopped, and runs again as another target.
            self._attached.add(params["targetInfo"]["targetId"])
            self._cdp.send("Target.attachToTarget", {"targetId": params["targetInfo"]["targetId"], "flatten": True})
        elif method == "Target.attachedToTarget":
            self._cdp.send("Fetch.enable", self._watched, session=params["sessionId"])

    def _is_new(self, target: dict[str, Any]) -> bool:
        return target["url"].startswith(self._origin) and target["targetId"] not in self._attached

    def _with_key(self, request: dict[str, Any]) -> dict[str, str]:
        """What to change in ``request``: its body with the key in it, or nothing without the placeholder."""
        try:
            body = json.loads(b"".join(base64.b64decode(part["bytes"]) for part in request["postDataEntries"]))
            if body["clientKey"] != EXTENSION_PLACEHOLDER_KEY:
                return {}
        except (KeyError, TypeError, ValueError):
            return {}
        body["clientKey"] = self._key.get_secret_value()
        return {"postData": base64.b64encode(json.dumps(body).encode()).decode()}
