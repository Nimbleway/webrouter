"""CAPTCHA solving on ``local``: the key checked, the solver's extension loaded, and proof that it runs."""

from __future__ import annotations

import logging
import math
import os
import sys
import time
from collections.abc import Mapping
from dataclasses import replace
from pathlib import Path
from typing import Any

import httpx
from pydantic import SecretStr, ValidationError

from web_router._environment import environment
from web_router.constants import LOCAL_BROWSER_SWITCH_VALUE_ARG, PROVIDER_LOCAL
from web_router.constants_captcha import (
    BALANCE_TIMEOUT,
    CAPTCHA_SOLVER_OPTION,
    EXTENSION_IDENTITY,
    EXTENSION_LOAD_POLL,
    EXTENSION_MANIFEST_SCRIPT,
    EXTENSION_MESSAGE_PREFIX,
    EXTENSION_PLACEHOLDER_KEY,
    EXTENSIONS_EXCEPT_SWITCH,
    LOAD_EXTENSION_SWITCH,
    MSG_CAPTCHA_BAD_SETTING,
    MSG_CAPTCHA_KEY_REJECTED,
    MSG_CAPTCHA_KEY_SWAP_FAILED,
    MSG_CAPTCHA_KEY_UNCHECKED,
    MSG_CAPTCHA_LOADED,
    MSG_CAPTCHA_NO_BALANCE,
    MSG_CAPTCHA_NO_OWNER,
    MSG_CAPTCHA_NOT_LOADED,
    MSG_CAPTCHA_NOT_RECORDED,
    MSG_CAPTCHA_SAVED_PROFILE,
    MSG_CAPTCHA_WINDOWS,
    SolverExtension,
)
from web_router.exceptions import ConfigurationError, ProviderError
from web_router.providers._captcha_download import extension_source
from web_router.providers._captcha_extension import ResolvedSolver, read_manifest, resolve_solver, stage_extension
from web_router.providers._local_captcha_key import KeySwap
from web_router.providers._local_cdp import CdpConnection, CdpError
from web_router.providers._local_switches import switch_name
from web_router.providers._local_temp_profile import record_owner, write_owner
from web_router.providers._total_limit import within
from web_router.types_captcha import CaptchaSolver

_LOG = logging.getLogger(__name__)


def solver_setting(value: CaptchaSolver | Mapping[str, Any] | None) -> CaptchaSolver | None:
    """The ``captcha_solver`` a caller passed, as the model.

    Raises:
        ConfigurationError: naming each field that is wrong, and never what it held.
    """
    if value is None or isinstance(value, CaptchaSolver):
        return value
    try:
        return CaptchaSolver.model_validate(value)
    except ValidationError as exc:
        problems = "; ".join(": ".join([*map(str, error["loc"]), error["msg"]]) for error in exc.errors())
    # Outside the except: the validation error keeps the values it was given, and would ride along on __context__.
    raise ConfigurationError(MSG_CAPTCHA_BAD_SETTING.format(option=CAPTCHA_SOLVER_OPTION, problems=problems))


def refuse_unsupported(profile: str | None) -> None:
    """Refuse a session that solving does not support, before the key goes anywhere.

    Raises:
        ConfigurationError: for a saved ``profile``, or on Windows.
    """
    if profile is not None:
        raise ConfigurationError(MSG_CAPTCHA_SAVED_PROFILE)
    if sys.platform.startswith("win"):
        raise ConfigurationError(MSG_CAPTCHA_WINDOWS)


def ready_solver(setting: CaptchaSolver | None, reads_environment: bool) -> tuple[ResolvedSolver, Path | bytes]:
    """The solver with its key checked, and its extension, downloaded if need be: all before a browser starts.

    Raises:
        ConfigurationError: if the key or the extension is missing or refused.
    """
    with environment(reads_environment):
        solver = resolve_solver(setting)
        check_key(solver)
        return solver, extension_source(solver)


def check_key(solver: ResolvedSolver) -> None:
    """Ask the solver whether the key can pay for a solve, before a browser starts.

    A bad key otherwise goes unseen: the extension loads, and each CAPTCHA stays unsolved. Only the solver's own
    answer stops the open; one that cannot be reached is not the caller's mistake, so that is a warning.

    Raises:
        ConfigurationError: if the solver rejects the key, or the account has neither balance nor package.
    """
    extension = solver.extension
    try:
        question = {extension.key_field: solver.api_key.get_secret_value()}
        response = within(
            BALANCE_TIMEOUT, lambda: httpx.post(extension.balance_url, json=question, timeout=BALANCE_TIMEOUT)
        )
        reason = _refusal(response.json(), extension)
    except (httpx.HTTPError, httpx.InvalidURL, OSError, ImportError, ValueError, KeyError, TypeError) as exc:
        # No answer, late or for a proxy or certificate file httpx cannot use, or one of another shape.
        # The type alone: the answer can hold package tokens.
        _LOG.warning(MSG_CAPTCHA_KEY_UNCHECKED, extension.label, type(exc).__name__)
        return
    if reason is not None:
        raise ConfigurationError(
            MSG_CAPTCHA_KEY_REJECTED.format(
                label=extension.label, reason=reason, env_var=extension.env_key, option=CAPTCHA_SOLVER_OPTION
            )
        )


def _refusal(answer: dict[str, Any], extension: SolverExtension) -> str | None:
    if answer[extension.error_field]:
        if answer[extension.code_field] in extension.rejected_codes:
            return str(answer[extension.code_field])
        raise ValueError
    balance = float(answer[extension.balance_field])
    if isinstance(answer[extension.balance_field], bool) or not math.isfinite(balance):
        raise ValueError
    return MSG_CAPTCHA_NO_BALANCE if balance <= 0 and not answer.get(extension.packages_field) else None


def stage_owned(solver: ResolvedSolver, source: Path | bytes, root: Path) -> Path:
    """Stage the extension in a temporary session's ``root``, which first records this process as its owner.

    The copy holds a placeholder, never the key: :func:`confirm_loaded` gives the key to the solver's requests alone.
    A process killed before its browser starts must leave a folder that the next launch's sweep removes, so
    :func:`record_browser` then names the browser itself.

    Raises:
        ConfigurationError: if the owner cannot be recorded, or the extension cannot be staged.
    """
    try:
        write_owner(root, os.getpid())
    except OSError as exc:
        raise ConfigurationError(MSG_CAPTCHA_NO_OWNER.format(label=solver.extension.label, error=exc)) from exc
    return stage_extension(replace(solver, api_key=SecretStr(EXTENSION_PLACEHOLDER_KEY)), source, root)


def record_browser(solver: ResolvedSolver | None, root: Path, pid: int) -> None:
    """Name a temporary session's browser in its owner record. Without a solver this is best effort.

    Raises:
        ConfigurationError: if a solver's session cannot be recorded: a kill would leave its extension there.
    """
    if solver is None:
        record_owner(root, pid)
        return
    try:
        write_owner(root, pid)
    except OSError as exc:
        raise ConfigurationError(MSG_CAPTCHA_NOT_RECORDED.format(label=solver.extension.label, error=exc)) from exc


def with_extension(arguments: list[str], folder: Path) -> list[str]:
    """``arguments`` with ``folder`` added to the extensions they load, and none of the caller's own switched off."""
    loaded = _listed(arguments, LOAD_EXTENSION_SWITCH)
    kept = _listed(arguments, EXTENSIONS_EXCEPT_SWITCH) or loaded
    merged = {LOAD_EXTENSION_SWITCH, EXTENSIONS_EXCEPT_SWITCH}
    return [
        LOCAL_BROWSER_SWITCH_VALUE_ARG.format(name=LOAD_EXTENSION_SWITCH, value=",".join([*loaded, str(folder)])),
        LOCAL_BROWSER_SWITCH_VALUE_ARG.format(name=EXTENSIONS_EXCEPT_SWITCH, value=",".join([*kept, str(folder)])),
        *(argument for argument in arguments if switch_name(argument) not in merged),
    ]


def _listed(arguments: list[str], switch: str) -> list[str]:
    values = [argument.partition("=")[2] for argument in arguments if switch_name(argument) == switch]
    return [path for value in values for path in value.split(",") if path]


def confirm_loaded(port: int, path: str, folder: Path, solver: ResolvedSolver) -> tuple[KeySwap, dict[str, str]]:
    """Wait until the staged extension runs in the browser, and start giving its requests the key.

    Returns what does that, to close with the session, and the solver's name and version.

    Raises:
        ProviderError: if the extension is not running within the CDP connection's time limit, or the browser cannot
            hold its requests for the key.
    """
    extension = solver.extension
    manifest = read_manifest(folder, extension)
    failed = MSG_CAPTCHA_NOT_LOADED
    try:
        cdp = CdpConnection(port, path)
        try:
            worker = _wait_for_worker(cdp, manifest)
            failed = MSG_CAPTCHA_KEY_SWAP_FAILED
            swap = KeySwap(cdp, worker, solver)
        except BaseException:
            cdp.close()
            raise
    except (OSError, ValueError, KeyError, CdpError) as exc:
        raise ProviderError(PROVIDER_LOCAL, failed.format(label=extension.label), original=exc) from exc
    _LOG.info(MSG_CAPTCHA_LOADED, extension.label, manifest["version"])
    return swap, {"name": extension.name, "extension_version": str(manifest["version"])}


def _wait_for_worker(cdp: CdpConnection, manifest: dict[str, Any]) -> str:
    """A session attached to the staged extension's service worker, once that runs.

    The connection's own deadline ends the wait.
    """
    expected = {
        name: manifest[name]
        for name in EXTENSION_IDENTITY
        if name in manifest and not str(manifest[name]).startswith(EXTENSION_MESSAGE_PREFIX)
    }
    sessions: dict[str, str] = {}
    while True:
        for target in cdp.call("Target.getTargets")["targetInfos"]:
            if target["type"] != "service_worker":
                continue
            worker = target["targetId"]
            try:
                sessions[worker] = sessions.get(worker) or cdp.attach(worker)
                # Chrome runs extensions of its own, so a worker counts only when its manifest is the staged one's.
                running = cdp.evaluate(EXTENSION_MANIFEST_SCRIPT, sessions[worker]) or {}
            except CdpError:
                # It stopped since it was listed. A dead connection still ends the wait: listing raises too.
                sessions.pop(worker, None)
                continue
            if all(running.get(name) == value for name, value in expected.items()):
                return sessions[worker]
        time.sleep(EXTENSION_LOAD_POLL)
