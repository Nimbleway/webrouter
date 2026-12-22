"""The CAPTCHA solver extensions a ``local`` browser can load: where each is found and how its key is set.

Checked against CapSolver's extension v1.17.2 (github.com/capsolver/capsolver-browser-extension).
"""

from __future__ import annotations

from dataclasses import dataclass

from web_router.types_captcha import CaptchaSolverName


@dataclass(frozen=True)
class SolverExtension:
    """What staging needs to know about one solver's extension."""

    name: CaptchaSolverName
    label: str
    env_key: str
    env_path: str
    config_file: str
    key_pattern: str
    """Matches the key's setting in ``config_file``: group 1 up to its value, then the quoted value."""


SOLVER_EXTENSIONS: dict[CaptchaSolverName, SolverExtension] = {
    "capsolver": SolverExtension(
        name="capsolver",
        label="CapSolver",
        env_key="CAPSOLVER_API_KEY",
        env_path="CAPSOLVER_EXTENSION_PATH",
        config_file="assets/config.js",
        key_pattern=r"""(?m)^(\s*apiKey\s*:\s*)(?:'[^'\n]*'|"[^"\n]*")""",
    ),
}
"""Every other setting keeps the extension's own default, so one a later version adds is not lost."""

CAPTCHA_SOLVER_OPTION = "captcha_solver"
"""The ``provider_config`` key naming the solver, as error messages quote it."""

CAPTCHA_EXTENSIONS_DIR = "extensions"
"""Under a session's root, one folder per solver.

An unpacked extension's id comes from its path, so a saved profile keeps the extension's
own storage only while this stays put.
"""

EXTENSION_MANIFEST = "manifest.json"

MSG_CAPTCHA_NO_KEY = (
    "solve_captchas=True on provider 'local' needs your {label} key: set {env_var} -- or "
    "provider_config={{'local': {{'{option}': {{'api_key': ...}}}}}} -- to it."
)

MSG_CAPTCHA_NO_EXTENSION = (
    "solve_captchas=True on provider 'local' needs {label}'s browser extension. Download it from {label}, and point "
    "{env_var} at the unpacked folder or the .zip."
)

MSG_CAPTCHA_BAD_PATH = (
    "{source} names {path!r} as {label}'s browser extension, and no unpacked folder or .zip file is there."
)

MSG_CAPTCHA_LAYOUT = "unsupported extension layout: {label}'s extension has no {missing}"

MSG_CAPTCHA_LAYOUT_KEY = "API key setting in {file}"

MSG_CAPTCHA_UNSAFE_ZIP = "{label}'s extension .zip holds an entry outside its own folder, so it was not unpacked."

MSG_CAPTCHA_BAD_ZIP = "{label}'s extension .zip could not be read; it may be damaged or incomplete."

MSG_CAPTCHA_STAGE_FAILED = "{label}'s extension could not be copied into the browser session's folder: {error}"
