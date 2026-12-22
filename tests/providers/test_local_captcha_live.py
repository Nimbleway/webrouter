"""CapSolver's own extension on Google's reCAPTCHA demo: the recipe in docs/browser.mdx, billed to the key's account."""

from __future__ import annotations

import os

import pytest

from tests.providers.captcha_extension_helpers import CAPSOLVER
from web_router import WebRouter

SOLVED = "document.querySelector('#g-recaptcha-response')?.value"

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not os.environ.get(CAPSOLVER.env_key), reason=f"needs {CAPSOLVER.env_key}"),
]


def test_the_documented_recipe_solves_a_recaptcha() -> None:
    playwright_api = pytest.importorskip("playwright.sync_api")
    with (
        WebRouter("local").open_browser(solve_captchas=True) as browser,
        playwright_api.sync_playwright() as playwright,
    ):
        page = playwright.chromium.connect_over_cdp(browser.cdp_url).contexts[0].pages[0]
        page.goto("https://www.google.com/recaptcha/api2/demo")
        page.wait_for_function(SOLVED, timeout=120_000)
        page.click("#recaptcha-demo-submit")
        page.wait_for_selector(".recaptcha-success")
