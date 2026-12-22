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
    forget_key: str
    """Run in the extension's worker for a saved profile, so the key in ``config_file`` is the one it uses."""
    balance_url: str
    rejected_codes: frozenset[str]
    """The ``errorCode`` values that say the key cannot pay for a solve; any other failure says nothing about it."""


_CAPSOLVER_FORGET_KEY = """(async () => {
  await chrome.storage.local.remove("defaultConfig");
  const { config } = await chrome.storage.local.get("config");
  if (config?.apiKey) {
    delete config.apiKey;
    await chrome.storage.local.set({ config });
  }
})()"""
"""CapSolver's extension keeps what it first read from its file as ``defaultConfig`` and never reads the file again;
``config`` holds the settings it runs with, a key typed in its popup included, and wins over the file too. Only the
key is dropped, so other settings a profile already has stay as they are."""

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
        forget_key=_CAPSOLVER_FORGET_KEY,
        balance_url="https://api.capsolver.com/getBalance",
        rejected_codes=frozenset({"ERROR_KEY_DOES_NOT_EXIST", "ERROR_KEY_DENIED_ACCESS", "ERROR_ZERO_BALANCE"}),
    ),
}
"""Every other setting keeps the extension's own default, so one a later version adds is not lost.

CapSolver answers an unknown key with ``ERROR_KEY_DOES_NOT_EXIST`` (checked live on 2026-12-22); the other two codes
are from its documentation.
"""

CAPTCHA_SOLVER_OPTION = "captcha_solver"
"""The ``provider_config`` key naming the solver, as error messages quote it."""

CAPTCHA_EXTENSIONS_DIR = "extensions"
"""Under a session's root, one folder per solver.

An unpacked extension's id comes from its path, so a saved profile keeps the extension's
own storage only while this stays put.
"""

CAPTCHA_STAGING_PREFIX = ".staging-"
"""Starts the name of the folder a copy is prepared in, beside the one it is then renamed to."""

CAPTCHA_REPLACED_DIR = "replaced"
"""In that folder: the copy being replaced, until the new one is in place."""

EXTENSION_MANIFEST = "manifest.json"

MSG_CAPTCHA_NO_KEY = (
    "solve_captchas=True on provider 'local' needs your {label} key: set {env_var} -- or "
    "provider_config={{'local': {{'{option}': {{'api_key': ...}}}}}} -- to it."
)

MSG_CAPTCHA_BAD_PATH = (
    "{source} names {path!r} as {label}'s browser extension, and no unpacked folder or .zip file is there."
)

MSG_CAPTCHA_LAYOUT = "unsupported extension layout: {label}'s extension has no {missing}"

MSG_CAPTCHA_LAYOUT_KEY = "API key setting in {file}"

MSG_CAPTCHA_LAYOUT_V3 = "reCAPTCHA v3 setting in {file}"

MSG_CAPTCHA_LAYOUT_READABLE = "readable {file}"

MSG_CAPTCHA_UNSAFE_ZIP = "{label}'s extension .zip holds an entry outside its own folder, so it was not unpacked."

MSG_CAPTCHA_BAD_ZIP = "{label}'s extension .zip could not be read; it may be damaged or incomplete."

MSG_CAPTCHA_OVERLAP = (
    "{label}'s extension at {path} shares a folder with the copy each session makes and replaces, so nothing was "
    "copied. Keep your own copy outside the browser profile."
)

MSG_CAPTCHA_STAGE_FAILED = "{label}'s extension could not be copied into the browser session's folder: {error}"
