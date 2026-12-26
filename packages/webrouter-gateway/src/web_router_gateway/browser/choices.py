"""What ``gateway.yaml`` decides of one session: the vendor that opens it, its price, and the pages it may open."""

from __future__ import annotations

import contextlib
import dataclasses
from decimal import Decimal

from web_router import AsyncWebRouter
from web_router.exceptions import ConfigurationError
from web_router.mcp.navigation import NavigationPolicy
from web_router_gateway.api.registry import ApiCode, ApiError
from web_router_gateway.browser import constants as c
from web_router_gateway.browser.meter import minute_price
from web_router_gateway.config.schema import GatewayConfig
from web_router_gateway.config.schema_browser import WORKERS, Captcha
from web_router_gateway.execution.grants import Grant


def vendor_for(config: GatewayConfig, grant: Grant, router: AsyncWebRouter, captcha: Captcha | None) -> str:
    """The first configured vendor the grant reaches, the credential set holds and the session may solve on."""
    for vendor in config.browser.vendors:
        if grant.reaches(vendor) and (captcha is None or vendor in c.CAPTCHA_VENDORS):
            with contextlib.suppress(ConfigurationError):  # the set holds no credential for it
                if vendor != WORKERS:
                    router.get_browser_provider(vendor)
                return vendor
    raise ApiError(ApiCode.NO_BACKEND_CONFIGURED, c.MSG_NO_SOLVER if captcha else c.MSG_NO_VENDOR)


def price_of(config: GatewayConfig, vendor: str, captcha: Captcha | None) -> tuple[Decimal, Decimal]:
    """What a minute costs on ``vendor``, and the fee added once to the minutes."""
    workers = config.browser.workers
    minute = Decimal(str(workers.minute_usd)) if workers and vendor == WORKERS else minute_price(vendor)
    return minute, Decimal(str(captcha.session_usd)) if captcha else Decimal(0)


def policy_for(config: GatewayConfig, captcha: Captcha | None, cdp_url: str) -> NavigationPolicy:
    """The library's rules for a session, with the Gateway's settings in place of the process environment's."""
    rules = NavigationPolicy.for_session(cdp_url, allow_files=False)
    allowed = config.policy.default.allow_private_networks
    return dataclasses.replace(rules, allow_private=allowed, sites=captcha.sites if captcha else ())
