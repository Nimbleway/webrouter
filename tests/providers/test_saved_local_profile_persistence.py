"""Exercise cookie and IndexedDB persistence in real Chromium processes."""

from __future__ import annotations

import json
import subprocess
import sys
import textwrap
import threading
from collections.abc import Iterator
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import pytest

from tests.providers import local_browser_helpers
from tests.providers._local_cdp import evaluate
from tests.providers.local_browser_helpers import eventually, needs_browser
from web_router import WebRouter
from web_router.constants import LOCAL_DEVTOOLS_PORT_FILE

saved_profiles = local_browser_helpers.saved_profiles


class _QuietHandler(SimpleHTTPRequestHandler):
    def log_message(self, format: str, *args: Any) -> None:
        pass


@pytest.fixture
def profile_site(tmp_path: Path) -> Iterator[str]:
    site = tmp_path / "site"
    site.mkdir()
    (site / "index.html").write_text(
        """
    <!doctype html>
    <script>
      async function storedValue(write = false) {
        const db = await new Promise((resolve, reject) => {
          const request = indexedDB.open("profile-fixture", 1);
          request.onupgradeneeded = () => request.result.createObjectStore("state");
          request.onsuccess = () => resolve(request.result);
          request.onerror = () => reject(request.error);
        });
        try {
          return await new Promise((resolve, reject) => {
            const tx = db.transaction("state", write ? "readwrite" : "readonly");
            const store = tx.objectStore("state");
            const request = write ? store.put("saved", "value") : store.get("value");
            tx.oncomplete = () => resolve(request.result ?? null);
            tx.onabort = () => reject(tx.error);
          });
        } finally {
          db.close();
        }
      }
    </script>
    """,
        encoding="utf-8",
    )
    handler = partial(_QuietHandler, directory=str(site))
    with ThreadingHTTPServer(("127.0.0.1", 0), handler) as server:
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            yield f"http://127.0.0.1:{server.server_port}/"
        finally:
            server.shutdown()
            thread.join()


def _profile_state(cdp_url: str, site: str, *, initialize: bool = False) -> list[Any]:
    evaluate(cdp_url, f"setTimeout(() => location.assign({json.dumps(site)}), 0); true")
    assert eventually(lambda: evaluate(cdp_url, "typeof storedValue") == "function", within=10)
    if initialize:
        evaluate(
            cdp_url,
            """
            (async () => {
                document.cookie = "fixture=saved; Max-Age=3600; Path=/";
                await storedValue(true);
                return true;
            })()
        """,
        )
    result = evaluate(cdp_url, "(async () => [document.cookie, await storedValue()])()")
    assert isinstance(result, list)
    return result


@pytest.mark.browser
@needs_browser
def test_a_local_profile_survives_a_new_sdk_process(saved_profiles: Path, profile_site: str) -> None:
    # Use an isolated test key on macOS so the fixture never needs the real login keychain.
    options = {"use-mock-keychain": True} if sys.platform == "darwin" else {}
    seed = textwrap.dedent("""
        import json
        import runpy
        import sys
        from web_router import WebRouter

        profile_state = runpy.run_path(sys.argv[1])["_profile_state"]
        with WebRouter() as router:
            with router.open_browser(
                "local", profile="work", persist_profile=True, provider_options=json.loads(sys.argv[3])
            ) as browser:
                assert profile_state(browser.cdp_url, sys.argv[2], initialize=True) == ["fixture=saved", "saved"]
    """)
    subprocess.run([sys.executable, "-c", seed, __file__, profile_site, json.dumps(options)], check=True, timeout=60)
    profile_root = saved_profiles / "work"
    assert list(profile_root.iterdir()) == [profile_root / "profile"]
    assert not (profile_root / "profile" / LOCAL_DEVTOOLS_PORT_FILE).exists()
    with WebRouter() as router:
        with router.open_browser("local", profile="work", persist_profile=True, provider_options=options) as browser:
            assert _profile_state(browser.cdp_url, profile_site) == ["fixture=saved", "saved"]
            competing_open = textwrap.dedent("""
                from web_router import WebRouter
                from web_router.exceptions import ConfigurationError

                with WebRouter() as router:
                    try:
                        router.open_browser("local", profile="work", persist_profile=True)
                    except ConfigurationError as exc:
                        assert "already in use" in str(exc)
                    else:
                        raise AssertionError("overlapping open succeeded")
            """)
            subprocess.run([sys.executable, "-c", competing_open], check=True, timeout=30)
        with router.open_browser("local", profile="other", persist_profile=True, provider_options=options) as browser:
            assert _profile_state(browser.cdp_url, profile_site) == ["", None]
        with router.open_browser("local", provider_options=options) as browser:
            assert _profile_state(browser.cdp_url, profile_site) == ["", None]
