"""The sites a CAPTCHA solver's extension runs on: which the caller named, and the manifest limited to them.

A page the extension runs on can have it ask for a solve the caller pays for, and can read its settings. As published,
that is every page, so anything here that cannot be limited is refused.
"""

from __future__ import annotations

import ipaddress
import re
from collections.abc import Sequence
from typing import Any
from urllib.parse import urlsplit

from web_router._environment import env_value
from web_router.constants_captcha import (
    CAPTCHA_SOLVER_OPTION,
    EXTENSION_CONNECTABLE_FIELD,
    EXTENSION_EVERY_SITE,
    EXTENSION_INJECTING_PERMISSIONS,
    EXTENSION_MANIFEST,
    EXTENSION_MANIFEST_VERSION,
    EXTENSION_ONE_SITE,
    EXTENSION_OPENING_FIELDS,
    EXTENSION_SITE_PATTERN,
    MSG_CAPTCHA_BAD_SITE,
    MSG_CAPTCHA_LAYOUT,
    MSG_CAPTCHA_LAYOUT_SITES,
    MSG_CAPTCHA_NO_SITES,
    SITE_NAME,
    SITE_WILDCARD,
    SolverExtension,
)
from web_router.exceptions import ConfigurationError
from web_router.types_captcha import CaptchaSolver, site_list


def named_sites(solver: CaptchaSolver, extension: SolverExtension) -> tuple[str, ...]:
    """The hosts to solve on, as Chrome spells them, from ``solver`` first and then its environment variable.

    Raises:
        ConfigurationError: if none is named, or saying which entry is not a host.
    """
    variable = extension.env_sites
    entries, source = solver.sites, f"{CAPTCHA_SOLVER_OPTION}.sites"
    if not entries:
        entries, source = site_list(env_value(variable)), variable
    if not entries:
        raise ConfigurationError(MSG_CAPTCHA_NO_SITES.format(env_var=variable, option=CAPTCHA_SOLVER_OPTION))
    sites = []
    for number, entry in enumerate(entries, start=1):
        site = _site(entry)
        if site is None:
            # By its place, not quoted: a URL pasted here can hold a password.
            raise ConfigurationError(MSG_CAPTCHA_BAD_SITE.format(source=source, number=number))
        sites.append(site)
    return tuple(dict.fromkeys(sites))


def _site(entry: str) -> str | None:
    """``entry`` as the host of a match pattern, or ``None`` if it is not one."""
    host = entry.strip().lower()
    wildcard = SITE_WILDCARD if host.startswith(SITE_WILDCARD) else ""
    host = host.removeprefix(wildcard)
    if not host.isascii():
        host = _ascii(host) or ""
    host = host.removesuffix(".")  # Chrome matches a host with and without its final dot alike.
    address = None if wildcard else _address(host)
    if address is not None:
        return address
    if not re.fullmatch(SITE_NAME, host) or (wildcard and "." not in host):
        return None
    return wildcard + host


def _ascii(host: str) -> str | None:
    """An international ``host`` as a browser sends it, or ``None``.

    There is no fallback to Python's older codec, which can name another host and so have solves paid for there.
    """
    try:
        import idna  # arrives with httpx
    except ImportError:
        return None
    try:
        return idna.encode(host, uts46=True, transitional=False).decode("ascii")
    except idna.IDNAError:
        return None


def _address(host: str) -> str | None:
    try:
        address = ipaddress.ip_address(host.removeprefix("[").removesuffix("]"))
    except ValueError:
        return None
    if isinstance(address, ipaddress.IPv4Address):
        return str(address)
    return None if address.scope_id else f"[{address}]"


def limit_to_sites(manifest: dict[str, Any], sites: Sequence[str], extension: SolverExtension) -> None:
    """Make every script and file ``manifest`` opens to all sites open to ``sites`` instead, and drop the rest.

    The extension's own access, such as seeing a page's requests, is cut to those sites and the solver's host.

    What it drops works inside the CAPTCHA vendors' own frames. A script there runs on every page of the vendor's host,
    and cannot tell a named site's CAPTCHA from another's, which would be billed too.

    Raises:
        ConfigurationError: if the manifest is laid out in a way that leaves unclear what it opens, and to whom.
    """
    named = [EXTENSION_SITE_PATTERN.format(host=site) for site in sites]
    try:
        if manifest.get("manifest_version") != EXTENSION_MANIFEST_VERSION or EXTENSION_CONNECTABLE_FIELD in manifest:
            raise ValueError
        if EXTENSION_INJECTING_PERMISSIONS.intersection(
            [*manifest.get("permissions", ()), *manifest.get("optional_permissions", ())]
        ):
            raise ValueError
        for field in EXTENSION_OPENING_FIELDS:
            manifest[field] = [
                {**entry, "matches": named} for entry in manifest[field] if _every_site(entry["matches"])
            ]
        if not manifest["content_scripts"]:
            raise ValueError
        solver = EXTENSION_SITE_PATTERN.format(host=urlsplit(extension.balance_url).hostname)
        manifest["host_permissions"] = [*named, solver]
        manifest.pop("optional_host_permissions", None)
    except (KeyError, TypeError, ValueError) as exc:
        missing = MSG_CAPTCHA_LAYOUT_SITES.format(file=EXTENSION_MANIFEST)
        raise ConfigurationError(MSG_CAPTCHA_LAYOUT.format(label=extension.label, missing=missing)) from exc


def _every_site(patterns: list[str]) -> bool:
    """Whether one of ``patterns`` covers every site, rather than each covering one site's pages.

    Raises:
        ValueError: for no pattern, or one that is neither.
    """
    if not patterns:
        raise ValueError
    if any(re.fullmatch(EXTENSION_EVERY_SITE, pattern) for pattern in patterns):
        return True
    if not all(re.fullmatch(EXTENSION_ONE_SITE, pattern) for pattern in patterns):
        raise ValueError
    return False
