"""Which of the configured vendors opens a session."""

from __future__ import annotations

import contextlib

from web_router import AsyncWebRouter
from web_router.exceptions import ConfigurationError
from web_router_gateway.api.registry import ApiCode, ApiError
from web_router_gateway.browser import constants as c
from web_router_gateway.config.schema import GatewayConfig
from web_router_gateway.config.schema_browser import WORKERS, Captcha
from web_router_gateway.execution.grants import Grant


def vendor_for(config: GatewayConfig, grant: Grant, router: AsyncWebRouter, captcha: Captcha | None) -> str:
    """The first vendor the grant reaches and the credential set holds, that solves CAPTCHAs if ``captcha`` is set."""
    for vendor in config.browser.vendors:
        if not grant.reaches(vendor) or (captcha and vendor not in c.CAPTCHA_VENDORS):
            continue
        with contextlib.suppress(ConfigurationError):  # the set holds no credential for it
            if vendor != WORKERS:
                router.get_browser_provider(vendor)
            return vendor
    raise ApiError(ApiCode.NO_BACKEND_CONFIGURED, c.MSG_NO_SOLVER if captcha else c.MSG_NO_VENDOR)
