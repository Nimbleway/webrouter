"""A plain HTTP client drives a real Chromium through ``up``: the fake is only Steel's API (:mod:`.fake_steel`)."""

from __future__ import annotations

import base64
from typing import Any

import httpx

from tests.gateway.server.conftest import _reservation_states
from tests.gateway.server.test_up_browser import SECRET, Up, _ref, _stop, pytestmark, up

__all__ = ["pytestmark", "up"]


async def test_a_rest_client_drives_a_browser_and_sees_none_of_its_secrets(up: Up) -> None:
    seen: list[str] = []
    base = f"http://127.0.0.1:{up.env['WEB_ROUTER_GATEWAY_PORT']}/v1/browser/sessions"
    headers = {"Authorization": f"Bearer {up.token}", "Idempotency-Key": "open-1"}
    async with httpx.AsyncClient(headers=headers, timeout=60) as client:

        async def run(method: str, path: str = "", *, status: int = 200, **body: Any) -> dict[str, Any]:
            response = await client.request(method, base + path, json=body or None)
            seen.append(response.text)
            assert response.status_code == status, response.text
            return dict(response.json())

        session = "/" + (await run("POST"))["session_id"]
        assert "/" + (await run("POST"))["session_id"] == session
        went = await run("POST", f"{session}/goto", url=f"{up.steel.url}/pages/actions.html")
        assert (went["title"], went["status_code"]) == ("Page actions", 200)
        tree = (await run("POST", f"{session}/snapshot"))["tree"]
        await run("POST", f"{session}/type", text="gateway", ref=_ref(tree, 'textbox "Search"'), submit=True)
        assert "submitted:gateway" in (await run("POST", f"{session}/read"))["document"]["content"]
        await run("POST", f"{session}/click", ref=_ref(tree, 'button "Count"'))
        await run("POST", f"{session}/press", key="Escape")
        assert "pressed:Escape" in (await run("POST", f"{session}/read"))["document"]["content"]
        shot = await run("POST", f"{session}/screenshot")
        assert base64.b64decode(shot["png"]).startswith(b"\x89PNG") and shot["width"] > 0
        own_socket = up.steel.cdp_urls[0].replace("ws://", "http://").split("/devtools")[0] + "/json/version"
        await run("POST", f"{session}/goto", url=own_socket, status=400)
        assert (await run("GET", session))["state"] == "open"
        assert (await run("DELETE", session))["state"] == "closed"
        await run("POST", status=409)
    assert len(up.steel.opens) == 1 and not up.steel.running
    seen.append(_stop(up))
    assert _reservation_states(up.env) == ["settled"]
    assert not [one for one in (SECRET, "steel-session", *up.steel.cdp_urls, "ws://") if one in "".join(seen)]
