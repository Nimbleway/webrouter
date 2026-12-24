"""The CAPTCHA solver extensions a ``local`` browser can load: where each is found and how its key is set.

Checked against CapSolver's extension v1.17.2 (github.com/capsolver/capsolver-browser-extension).
"""

from __future__ import annotations

from dataclasses import dataclass

from web_router.types_captcha import CaptchaSolverName


@dataclass(frozen=True)
class ExtensionRelease:
    """The one build of a solver's extension that is downloaded. A new one is a change here, tested live first."""

    version: str
    url: str
    sha256: str


@dataclass(frozen=True)
class SolverExtension:
    """What staging needs to know about one solver's extension."""

    name: CaptchaSolverName
    label: str
    env_key: str
    env_path: str
    release: ExtensionRelease
    config_file: str
    key_pattern: str
    """Matches the key's setting in ``config_file``: group 1 up to its value, then the quoted value."""
    v3_pattern: str
    """The same for the reCAPTCHA v3 setting. It is switched off in the copy: v3 runs unseen on ordinary pages, and the
    extension asks for a paid solve on each one."""
    balance_url: str
    rejected_codes: frozenset[str]
    """The ``errorCode`` values that say the key cannot pay for a solve; any other failure says nothing about it."""


SOLVER_EXTENSIONS: dict[CaptchaSolverName, SolverExtension] = {
    "capsolver": SolverExtension(
        name="capsolver",
        label="CapSolver",
        env_key="CAPSOLVER_API_KEY",
        env_path="CAPSOLVER_EXTENSION_PATH",
        release=ExtensionRelease(
            version="1.17.2",
            url="https://github.com/capsolver/capsolver-browser-extension/releases/download/v1.17.2/"
            "CapSolver.Browser.Extension-chrome-v1.17.2.zip",
            sha256="7a12e625d30348ee97d630168976da4661e0c74ea32ccfa86396f35c13ceb451",
        ),
        config_file="assets/config.js",
        key_pattern=r"""(?m)^(\s*apiKey\s*:\s*)(?:'[^'\n]*'|"[^"\n]*")""",
        v3_pattern=r"(?m)^(\s*enabledForRecaptchaV3\s*:\s*)(?:true|false)\b",
        balance_url="https://api.capsolver.com/getBalance",
        rejected_codes=frozenset({"ERROR_KEY_DOES_NOT_EXIST", "ERROR_KEY_DENIED_ACCESS", "ERROR_ZERO_BALANCE"}),
    ),
}
"""Every other setting keeps the extension's own default, so one a later version adds is not lost.

CapSolver answers an unknown key with ``ERROR_KEY_DOES_NOT_EXIST`` (checked live on 2026-12-22); the other two codes
are from its documentation.
"""

SOLVER_SITES_VARIABLES: dict[CaptchaSolverName, str] = {"capsolver": "CAPSOLVER_SITES"}
"""The environment variable naming the sites each solver runs on, comma-separated."""

GOOGLE_CHROME_MARKERS: tuple[str, ...] = ("Google Chrome.app/", "google-chrome", "Google/Chrome/")
"""What the path of an installed Google Chrome holds, and Chromium's or Chrome for Testing's does not."""

LOAD_EXTENSION_SWITCH = "load-extension"
EXTENSIONS_EXCEPT_SWITCH = "disable-extensions-except"
"""Chrome reads one of each, holding a comma-separated list, and disables every extension the second leaves out."""

SOLVER_MODE_PATTERNS: dict[CaptchaSolverName, str] = {
    "capsolver": r"""(?m)^(\s*reCaptchaMode\s*:\s*)(?:'[^'\n]*'|"[^"\n]*")"""
}
"""Per solver: matches the setting for how reCAPTCHA v2 is solved, up to its value as group 1. The copy asks the solver
for the answer from the page itself. As published, the extension clicks through images inside Google's frame, where it
cannot see whose page it is on."""

EXTENSION_TOKEN_MODE = "token"

EXTENSION_PLACEHOLDER_KEY = "CAP-WEBROUTER-PLACEHOLDER-NOT-A-KEY"
"""What the staged extension holds instead of the caller's key, which pages it runs on can read."""

EXTENSION_IDENTITY: tuple[str, ...] = ("name", "version", "background")
"""The manifest fields that tell the staged extension from those Chrome runs of its own."""

EXTENSION_MESSAGE_PREFIX = "__MSG_"
"""Starts a manifest value the browser replaces with a translated one, which the file does not hold."""

EXTENSION_MANIFEST_SCRIPT = "globalThis.chrome?.runtime?.getManifest?.()"

EXTENSION_LOAD_POLL = 0.1

BALANCE_TIMEOUT = 5.0
"""Seconds the solver gets to say whether the key works before the browser opens anyway."""

CAPTCHA_SOLVER_OPTION = "captcha_solver"
"""The ``provider_config`` key naming the solver, as error messages quote it."""

CAPTCHA_EXTENSIONS_DIR = "extensions"
"""Under a session's root, one folder per solver."""

EXTENSION_MANIFEST = "manifest.json"

EXTENSION_MANIFEST_VERSION = 3
"""Version 2 lets an extension run scripts on any page without a permission that says so."""

EXTENSION_OPENING_FIELDS: tuple[str, ...] = ("content_scripts", "web_accessible_resources")
"""The manifest fields that name the pages its scripts run on, and the pages that can load its files."""

EXTENSION_CONNECTABLE_FIELD = "externally_connectable"
"""The manifest field that lets web pages send messages to the extension's worker, which asks for paid solves."""

EXTENSION_SITE_PATTERN = "*://{host}/*"
"""A manifest's match pattern for every page of a host, on any port."""

EXTENSION_EVERY_SITE = r"<all_urls>|(?:\*|https?)://\*/.*"

EXTENSION_ONE_SITE = r"(?:\*|https?)://(?:\*\.)?[a-z0-9-]+(?:\.[a-z0-9-]+)+/.*"
"""A match pattern for one site's pages. ``*.com`` is not one."""

EXTENSION_INJECTING_PERMISSIONS = frozenset({"debugger", "scripting", "userScripts"})
"""What lets an extension run scripts on pages its manifest does not list, so limiting the manifest is not enough."""

SITE_WILDCARD = "*."

SITE_NAME = r"(?:[a-z0-9_-]{1,63}\.)*(?!(?:[0-9]+|0x[0-9a-f]*)$)[a-z0-9_-]{1,63}"
"""A host name in the ASCII form a browser gives it. One ending in a number is read as an IP address instead."""

MSG_CAPTCHA_NO_KEY = (
    "solve_captchas=True on provider 'local' needs your {label} key: set {env_var} -- or "
    "provider_config={{'local': {{'{option}': {{'api_key': ...}}}}}} -- to it."
)

MSG_CAPTCHA_NO_SITES = (
    "solve_captchas=True on provider 'local' needs the sites to solve on, and none is named. Set {env_var} -- or "
    "provider_config={{'local': {{'{option}': {{'sites': [...]}}}}}} -- to their hosts, such as example.com, or "
    "*.example.com for its subdomains too."
)

MSG_CAPTCHA_BAD_SITE = (
    "Entry {number} of {source} is not a site CAPTCHAs can be solved on. Name a host, such as example.com, "
    "localhost or an IP address, without a scheme, path or port; *.example.com covers its subdomains too."
)

MSG_CAPTCHA_BAD_PATH = (
    "{source} names {path!r} as {label}'s browser extension, and no unpacked folder or .zip file is there."
)

MSG_CAPTCHA_LAYOUT = "unsupported extension layout: {label}'s extension has no {missing}"

MSG_CAPTCHA_LAYOUT_KEY = "API key setting in {file}"

MSG_CAPTCHA_LAYOUT_V3 = "reCAPTCHA v3 setting in {file}"

MSG_CAPTCHA_LAYOUT_MODE = "reCAPTCHA v2 mode setting in {file}"

MSG_CAPTCHA_LAYOUT_SITES = "list of sites that can be limited in {file}"

MSG_CAPTCHA_LAYOUT_READABLE = "readable {file}"

MSG_CAPTCHA_UNSAFE_ZIP = (
    "{label}'s extension .zip holds a link or an entry outside its own folder, so it was not unpacked."
)

MSG_CAPTCHA_BAD_ZIP = "{label}'s extension .zip could not be read; it may be damaged or incomplete."

MSG_CAPTCHA_OVERLAP = (
    "{label}'s extension at {path} holds the browser session's folder, so nothing was copied. Keep your own copy "
    "outside the browser profile."
)

MSG_CAPTCHA_NOT_PLAIN = (
    "{label}'s extension holds {path}, which is a link or a special file, so it was not copied. Put the file or folder "
    "itself there, or use the .zip."
)

MSG_CAPTCHA_OCCUPIED = "{label}'s extension was not copied, because {path} already exists. It was left as it is."

MSG_CAPTCHA_NOT_REMOVED = (
    "{label}'s extension could not be copied, and what was copied could not be removed ({left}), so delete {path}. "
    "The copy failed with: {error}"
)

MSG_CAPTCHA_STAGE_FAILED = "{label}'s extension could not be copied into the browser session's folder: {error}"

MSG_CAPTCHA_NOT_RECORDED = (
    "the browser running {label}'s extension could not be recorded for later cleanup, so it was stopped: {error}"
)

MSG_CAPTCHA_BAD_SETTING = "{option!r} for provider 'local' is not a CAPTCHA solver's settings: {problems}"

MSG_CAPTCHA_KEY_REJECTED = (
    "{label} did not accept the key for solve_captchas=True ({reason}), so no browser was opened. Check the "
    "account's balance and the key. Set {env_var} -- or "
    "provider_config={{'local': {{'{option}': {{'api_key': ...}}}}}} -- to change it."
)

MSG_CAPTCHA_NO_BALANCE = "the account has no balance and no package"

MSG_CAPTCHA_KEY_UNCHECKED = "Could not check the %s key before opening the browser (%s). Opening it anyway."

MSG_CAPTCHA_NOT_LOADED = (
    "{label}'s extension did not load, so the browser was stopped. Google Chrome ignores extensions loaded this way: "
    "run `uvx playwright install chromium`, and if a browser path is set for 'local', point it at a Chromium."
)

MSG_CAPTCHA_KEY_SWAP_FAILED = (
    "{label}'s key could not be kept from its extension's pages, so the browser was stopped. This Chromium may be too "
    "old: run `uvx playwright install chromium`, and if a browser path is set for 'local', point it at that one."
)

MSG_CAPTCHA_KEY_SWAP_LOST = (
    "Lost the connection that adds the %s key to its extension's requests (%s). This local browser solves no more "
    "CAPTCHAs; open a new one."
)

MSG_CAPTCHA_NO_CHROMIUM = (
    "solve_captchas=True on provider 'local' found no Chromium on this machine, and Google Chrome ignores the "
    "extension it needs. Run `uvx playwright install chromium`, or point {env_var} -- or "
    "provider_config={{'local': {{'{option}': ...}}}} -- at one."
)

MSG_CAPTCHA_NAMED_ONLY = "serves {names} only when it is named"
"""Why ``auto`` passes over ``local`` for ``solve_captchas``."""

MSG_CAPTCHA_LOADED = "Loaded %s's extension %s in a local browser."

MSG_CAPTCHA_WINDOWS = (
    "solve_captchas=True on provider 'local' does not work on Windows, where it is not tested. Use macOS or Linux, or "
    "name a hosted browser that solves CAPTCHAs."
)

MSG_CAPTCHA_SAVED_PROFILE = (
    "solve_captchas=True on provider 'local' does not work with a saved profile: the solver's extension is third-party "
    "code that would run on the signed-in pages. Leave 'profile' and 'persist_profile' "
    "unset for a temporary session."
)
