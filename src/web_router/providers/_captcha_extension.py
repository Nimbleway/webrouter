"""A CAPTCHA solver's extension, copied for one ``local`` browser session with the caller's key in it.

The extension reads its key from a file of its own, so each session gets its own
copy: the caller's folder is never written to, and two sessions never share a key.
"""

from __future__ import annotations

import contextlib
import json
import os
import re
import shutil
import tempfile
import zipfile
import zlib
from dataclasses import dataclass
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Any

from pydantic import SecretStr

from web_router._environment import env_value, explicit_or_env
from web_router.constants_captcha import (
    CAPTCHA_EXTENSIONS_DIR,
    CAPTCHA_REPLACED_DIR,
    CAPTCHA_SOLVER_OPTION,
    CAPTCHA_STAGING_PREFIX,
    EXTENSION_MANIFEST,
    MSG_CAPTCHA_BAD_PATH,
    MSG_CAPTCHA_BAD_ZIP,
    MSG_CAPTCHA_LAYOUT,
    MSG_CAPTCHA_LAYOUT_KEY,
    MSG_CAPTCHA_LAYOUT_READABLE,
    MSG_CAPTCHA_LAYOUT_V3,
    MSG_CAPTCHA_NO_KEY,
    MSG_CAPTCHA_OVERLAP,
    MSG_CAPTCHA_STAGE_FAILED,
    MSG_CAPTCHA_UNSAFE_ZIP,
    SOLVER_EXTENSIONS,
    SolverExtension,
)
from web_router.exceptions import ConfigurationError
from web_router.types_captcha import CaptchaSolver

_OWNER_ONLY = 0o600
_OWNER_ONLY_DIR = 0o700

_NO_EXTENSION = (
    "solve_captchas=True on provider 'local' needs {label}'s browser extension. Download it from {label}, and point "
    "{env_var} at the unpacked folder or the .zip."
)


@dataclass(frozen=True)
class ResolvedSolver:
    """A solver ready to stage: whose extension, the key to write, and where the extension is."""

    extension: SolverExtension
    api_key: SecretStr
    source: Path


def resolve_solver(solver: CaptchaSolver | None = None) -> ResolvedSolver:
    """The solver's key and extension, each from ``solver`` first and then its environment variable.

    Raises:
        ConfigurationError: if there is no key, no extension, or none where one was named.
    """
    solver = solver or CaptchaSolver()
    extension = SOLVER_EXTENSIONS[solver.name]
    key = explicit_or_env(solver.api_key.get_secret_value() if solver.api_key else None, extension.env_key)
    if not key:
        raise ConfigurationError(
            MSG_CAPTCHA_NO_KEY.format(label=extension.label, env_var=extension.env_key, option=CAPTCHA_SOLVER_OPTION)
        )
    return ResolvedSolver(extension, SecretStr(key), _source(solver, extension))


def _source(solver: CaptchaSolver, extension: SolverExtension) -> Path:
    if solver.extension_path is not None:
        named, setting = str(solver.extension_path), f"{CAPTCHA_SOLVER_OPTION}.extension_path"
    else:
        named, setting = env_value(extension.env_path), extension.env_path
    if not named:
        raise ConfigurationError(_NO_EXTENSION.format(label=extension.label, env_var=extension.env_path))
    path = Path(os.path.expanduser(named))
    if path.is_dir() or (path.is_file() and path.suffix.lower() == ".zip"):
        return path
    raise ConfigurationError(MSG_CAPTCHA_BAD_PATH.format(source=setting, path=named, label=extension.label))


def stage_extension(solver: ResolvedSolver, root: Path) -> Path:
    """Copy the extension under ``root``, set the key and turn reCAPTCHA v3 off there, and return its folder.

    A copy already there is replaced once the new one is complete. A failure keeps it, and leaves nothing of the new
    one behind.

    Raises:
        ConfigurationError: if the extension cannot be read or copied, is laid out in a way this does not know, or
            shares a folder with the copy.
    """
    extension = solver.extension
    target = root / CAPTCHA_EXTENSIONS_DIR / extension.name
    try:
        if _within(solver.source, target) or _within(target, solver.source):
            raise ConfigurationError(MSG_CAPTCHA_OVERLAP.format(label=extension.label, path=solver.source))
        target.parent.mkdir(mode=_OWNER_ONLY_DIR, exist_ok=True)
        # Beside the target, so that putting the copy in place is a rename and never a second copy.
        work = Path(tempfile.mkdtemp(prefix=CAPTCHA_STAGING_PREFIX, dir=target.parent))
        try:
            _prepare(solver, work / extension.name)
            _put_in_place(work / extension.name, target, work / CAPTCHA_REPLACED_DIR)
        finally:
            shutil.rmtree(work, ignore_errors=True)
            with contextlib.suppress(OSError):
                target.parent.rmdir()  # Only an empty folder goes: one that holds a copy stays.
    except (zipfile.BadZipFile, zlib.error) as exc:
        raise ConfigurationError(MSG_CAPTCHA_BAD_ZIP.format(label=extension.label)) from exc
    except OSError as exc:
        raise ConfigurationError(MSG_CAPTCHA_STAGE_FAILED.format(label=extension.label, error=exc)) from exc
    return target


def _prepare(solver: ResolvedSolver, copy: Path) -> None:
    """Fill ``copy`` with the extension, checked, its settings written last."""
    extension = solver.extension
    if solver.source.is_dir():
        shutil.copytree(solver.source, copy)
    else:
        _unpack(solver.source, copy, extension)
    _restrict_folders(copy)
    read_manifest(copy, extension)
    _write_settings(copy, solver)


def _put_in_place(copy: Path, target: Path, replaced: Path) -> None:
    """Rename ``copy`` to ``target``, moving what is there to ``replaced`` first and back if the rename fails."""
    occupied = target.exists() or target.is_symlink()
    if occupied:
        target.rename(replaced)
    try:
        copy.rename(target)
    except OSError:
        if occupied:
            replaced.rename(target)
        raise


def read_manifest(folder: Path, extension: SolverExtension) -> dict[str, Any]:
    """The extension's manifest, which always states a version.

    Raises:
        ConfigurationError: if it is missing, unreadable or states none.
    """
    try:
        manifest = json.loads((folder / EXTENSION_MANIFEST).read_text(encoding="utf-8"))
        if manifest["version"]:
            return dict(manifest)
    except (FileNotFoundError, ValueError, TypeError, KeyError):
        pass
    raise ConfigurationError(MSG_CAPTCHA_LAYOUT.format(label=extension.label, missing=f"valid {EXTENSION_MANIFEST}"))


def _unpack(archive: Path, target: Path, extension: SolverExtension) -> None:
    with zipfile.ZipFile(archive) as bundle:
        # extractall() would quietly move such an entry inside; an archive holding one is not the vendor's.
        if any(map(_escapes, bundle.namelist())):
            raise ConfigurationError(MSG_CAPTCHA_UNSAFE_ZIP.format(label=extension.label))
        bundle.extractall(target)


def _escapes(entry: str) -> bool:
    # Read both ways, because Windows also splits on backslashes and drive letters.
    windows = PureWindowsPath(entry)
    return bool(windows.anchor) or PurePosixPath(entry).is_absolute() or ".." in windows.parts


def _within(path: Path, folder: Path) -> bool:
    """Whether ``path`` is ``folder`` or lies under it, however either is spelled."""
    path = path.resolve()
    return folder.exists() and any(parent.exists() and parent.samefile(folder) for parent in (path, *path.parents))


def _restrict_folders(target: Path) -> None:
    for folder, _, _ in os.walk(target):
        os.chmod(folder, _OWNER_ONLY_DIR)


def _write_settings(target: Path, solver: ResolvedSolver) -> None:
    extension = solver.extension
    config = target / extension.config_file
    if not config.is_file():
        raise ConfigurationError(MSG_CAPTCHA_LAYOUT.format(label=extension.label, missing=extension.config_file))
    try:
        original = config.read_text(encoding="utf-8")
    except UnicodeDecodeError as exc:
        missing = MSG_CAPTCHA_LAYOUT_READABLE.format(file=extension.config_file)
        raise ConfigurationError(MSG_CAPTCHA_LAYOUT.format(label=extension.label, missing=missing)) from exc
    key = json.dumps(solver.api_key.get_secret_value())
    text = original
    for pattern, value, setting in (
        (extension.key_pattern, key, MSG_CAPTCHA_LAYOUT_KEY),
        (extension.v3_pattern, "false", MSG_CAPTCHA_LAYOUT_V3),
    ):
        found = re.search(pattern, text)
        if not found:
            missing = setting.format(file=extension.config_file)
            raise ConfigurationError(MSG_CAPTCHA_LAYOUT.format(label=extension.label, missing=missing))
        text = text[: found.end(1)] + value + text[found.end() :]
    # Created owner-only rather than narrowed afterwards, so the key is never readable by anyone else.
    config.unlink()
    # Bytes, because Windows would end each line in CRLF, and CapSolver's parser then misreads every setting's name.
    with open(os.open(config, os.O_WRONLY | os.O_CREAT | os.O_EXCL, _OWNER_ONLY), "wb") as file:
        file.write(text.encode())
