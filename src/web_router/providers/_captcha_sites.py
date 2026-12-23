"""The sites a CAPTCHA solver's extension runs on: which the caller named, and the manifest limited to them.

A page the extension runs on, or whose requests its files answer, can read the caller's key. As published, that is
every page, so anything here that cannot be limited is refused.
"""

from __future__ import annotations

import ipaddress
import re
from collections.abc import Sequence
from typing import Any

from web_router._environment import env_value
from web_router.constants_captcha import (
    CAPTCHA_SOLVER_OPTION,
    EXTENSION_EVERY_SITE,
    EXTENSION_INJECTING_PERMISSIONS,
    EXTENSION_MANIFEST,
    EXTENSION_ONE_SITE,
    EXTENSION_SITE_PATTERN,
    MSG_CAPTCHA_BAD_SITE,
    MSG_CAPTCHA_LAYOUT,
    MSG_CAPTCHA_LAYOUT_SITES,
    MSG_CAPTCHA_NO_SITES,
    SITE_NAME,
    SITE_WILDCARD,
    SOLVER_SITES_VARIABLES,
    SolverExtension,
)
from web_router.exceptions import ConfigurationError
from web_router.types_captcha import CaptchaSolver, site_list


def named_sites(solver: CaptchaSolver, extension: SolverExtension) -> tuple[str, ...]:
    """The hosts to solve on, as Chrome spells them, from ``solver`` first and then its environment variable.

    Raises:
        ConfigurationError: if none is named, or saying which entry is not a host.
    """
    variable = SOLVER_SITES_VARIABLES[extension.name]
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

    There is no fallback to Python's older codec, which can name another host and so give that one the key.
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
    """Make every script and file ``manifest`` opens to all sites open to ``sites`` instead.

    Scripts for the CAPTCHA vendors' own frames stay as they are, and those frames may load the extension's files too:
    their scripts do not start otherwise.

    Raises:
        ConfigurationError: if the manifest is laid out in a way that leaves unclear what it opens, and to whom.
    """
    try:
        if EXTENSION_INJECTING_PERMISSIONS.intersection(
            [*manifest.get("permissions", ()), *manifest.get("optional_permissions", ())]
        ):
            raise ValueError
        named = [EXTENSION_SITE_PATTERN.format(scheme="*", host=site) for site in sites]
        frames: list[str] = []
        limited = False
        for script in manifest["content_scripts"]:
            hosts = _hosts(script["matches"])
            if hosts is None:
                script["matches"] = named
                limited = True
            else:
                frames += hosts
        if not limited:
            raise ValueError
        for files in manifest["web_accessible_resources"]:
            if _hosts(files["matches"]) is None:
                files["matches"] = [*named, *dict.fromkeys(frames)]
    except (KeyError, TypeError, ValueError) as exc:
        missing = MSG_CAPTCHA_LAYOUT_SITES.format(file=EXTENSION_MANIFEST)
        raise ConfigurationError(MSG_CAPTCHA_LAYOUT.format(label=extension.label, missing=missing)) from exc


def _hosts(patterns: list[str]) -> list[str] | None:
    """Each of ``patterns`` widened to its whole host, or ``None`` if one of them covers every site.

    Raises:
        ValueError: for no pattern, or one that is neither.
    """
    if not patterns:
        raise ValueError
    if any(re.fullmatch(EXTENSION_EVERY_SITE, pattern) for pattern in patterns):
        return None
    hosts = []
    for pattern in patterns:
        found = re.fullmatch(EXTENSION_ONE_SITE, pattern)
        if found is None:
            raise ValueError
        hosts.append(EXTENSION_SITE_PATTERN.format(scheme=found[1], host=found[2]))
    return hosts
