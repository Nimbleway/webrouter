"""A CAPTCHA solver's extension, copied for one ``local`` browser session with the caller's key in it.

The extension reads its key from a file of its own, so each session gets its own
copy: the caller's folder is never written to, and two sessions never share a key.
"""

from __future__ import annotations

import io
import json
import logging
import os
import re
import shutil
import stat
import sys
import zipfile
from dataclasses import dataclass
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Any

from pydantic import SecretStr

from web_router._environment import env_value, explicit_or_env
from web_router.constants_captcha import (
    CAPTCHA_EXTENSIONS_DIR,
    CAPTCHA_SOLVER_OPTION,
    EXTENSION_MANIFEST,
    MSG_CAPTCHA_BAD_PATH,
    MSG_CAPTCHA_BAD_ZIP,
    MSG_CAPTCHA_LAYOUT,
    MSG_CAPTCHA_LAYOUT_KEY,
    MSG_CAPTCHA_LAYOUT_READABLE,
    MSG_CAPTCHA_LAYOUT_V3,
    MSG_CAPTCHA_NO_KEY,
    MSG_CAPTCHA_NOT_PLAIN,
    MSG_CAPTCHA_NOT_REMOVED,
    MSG_CAPTCHA_OCCUPIED,
    MSG_CAPTCHA_OVERLAP,
    MSG_CAPTCHA_STAGE_FAILED,
    MSG_CAPTCHA_UNSAFE_ZIP,
    MSG_CAPTCHA_UNTESTED_VERSION,
    SOLVER_EXTENSIONS,
    SolverExtension,
)
from web_router.exceptions import ConfigurationError, describe
from web_router.providers._captcha_sites import limit_to_sites, named_sites
from web_router.types_captcha import CaptchaSolver

_LOG = logging.getLogger(__name__)

_OWNER_ONLY = 0o600
_OWNER_ONLY_DIR = 0o700


@dataclass(frozen=True)
class ResolvedSolver:
    """A solver ready to stage: whose extension, the key to write, the sites it runs on, and the caller's own copy."""

    extension: SolverExtension
    api_key: SecretStr
    sites: tuple[str, ...]
    source: Path | None
    """``None`` when the caller named no extension, so it is downloaded."""


def resolve_solver(solver: CaptchaSolver | None = None) -> ResolvedSolver:
    """The solver's key, sites and extension, each from ``solver`` first and then its environment variable.

    Raises:
        ConfigurationError: if there is no key, no site, or no extension where one was named; or if a site is not a
            host.
    """
    solver = solver or CaptchaSolver()
    extension = SOLVER_EXTENSIONS[solver.name]
    key = explicit_or_env(solver.api_key.get_secret_value() if solver.api_key else None, extension.env_key)
    if not key:
        raise ConfigurationError(
            MSG_CAPTCHA_NO_KEY.format(label=extension.label, env_var=extension.env_key, option=CAPTCHA_SOLVER_OPTION)
        )
    sites = named_sites(solver, extension)  # Before the extension is looked for.
    return ResolvedSolver(extension, SecretStr(key), sites, _source(solver, extension))


def _source(solver: CaptchaSolver, extension: SolverExtension) -> Path | None:
    # Path("") is Path("."), so "." counts as unset too, unless an extension is there.
    unset = solver.extension_path == Path() and not Path(EXTENSION_MANIFEST).is_file()
    if solver.extension_path is not None and not unset:
        named, setting = str(solver.extension_path), f"{CAPTCHA_SOLVER_OPTION}.extension_path"
    else:
        named, setting = env_value(extension.env_path), extension.env_path
    if not named:
        return None
    path = Path(os.path.expanduser(named))
    if path.is_dir() or (path.is_file() and path.suffix.lower() == ".zip"):
        return path
    raise ConfigurationError(MSG_CAPTCHA_BAD_PATH.format(source=setting, path=named, label=extension.label))


def stage_extension(solver: ResolvedSolver, source: Path | bytes, root: Path) -> Path:
    """Copy the extension in ``source``, a path or an archive's bytes, under ``root``, limit it to the solver's sites,
    set the key and turn reCAPTCHA v3 off there, and return its folder.

    ``root`` is a new session's own folder, which only this user can write to. Anything already where the copy goes is
    refused and left as it is. A failure removes what was copied, or says which folder is left.

    Raises:
        ConfigurationError: if the extension cannot be read or copied, holds a link, is laid out in a way this does not
            know, or holds ``root``; or if ``root`` already has an extensions folder.
    """
    extension = solver.extension
    folder = root / CAPTCHA_EXTENSIONS_DIR
    target = folder / extension.name
    try:
        if isinstance(source, Path) and _within(root, source):
            raise ConfigurationError(MSG_CAPTCHA_OVERLAP.format(label=extension.label, path=source))
        try:
            # The check and the claim in one: this fails on a folder, a file and a link, wherever the link leads.
            folder.mkdir(mode=_OWNER_ONLY_DIR)
        except FileExistsError as exc:
            raise ConfigurationError(MSG_CAPTCHA_OCCUPIED.format(label=extension.label, path=folder)) from exc
        try:
            _prepare(solver, source, target)
        except BaseException as exc:
            _remove(folder, extension, exc)
            raise
    except OSError as exc:
        raise ConfigurationError(MSG_CAPTCHA_STAGE_FAILED.format(label=extension.label, error=exc)) from exc
    return target


def _prepare(solver: ResolvedSolver, source: Path | bytes, copy: Path) -> None:
    """Fill ``copy`` with the extension, checked, its settings written last."""
    extension = solver.extension
    if isinstance(source, Path) and source.is_dir():
        if not (source / EXTENSION_MANIFEST).is_file():  # Before copying: a wrong folder may be a whole home.
            raise ConfigurationError(MSG_CAPTCHA_LAYOUT.format(label=extension.label, missing=EXTENSION_MANIFEST))
        _copy_folder(source, copy, extension)
    else:
        _unpack(source, copy, extension)
    manifest = read_manifest(copy, extension)
    if manifest["version"] != extension.release.version:
        _LOG.warning(MSG_CAPTCHA_UNTESTED_VERSION, extension.label, manifest["version"], extension.release.version)
    limit_to_sites(manifest, solver.sites, extension)
    (copy / EXTENSION_MANIFEST).write_text(json.dumps(manifest))
    _write_settings(copy, solver)


def _remove(folder: Path, extension: SolverExtension, failure: BaseException) -> None:
    """Remove what was staged before ``failure``.

    Raises:
        ConfigurationError: naming ``folder``, if it could not be removed. An interrupt carries that as a note instead,
            so that it still stops the program.
    """
    try:
        shutil.rmtree(folder)
    except OSError as left:
        message = MSG_CAPTCHA_NOT_REMOVED.format(label=extension.label, path=folder, left=left, error=describe(failure))
        if isinstance(failure, Exception):
            raise ConfigurationError(message) from failure
        failure.add_note(message)


def _copy_folder(source: Path, copy: Path, extension: SolverExtension) -> None:
    """Copy plain files and folders, and refuse a link, which could bring in files from outside ``source``.

    ``source`` may be a link itself: it is the folder the caller named. Modes are not copied, because a read-only folder
    could not be removed again.
    """
    copy.mkdir()
    with os.scandir(source) as entries:
        for entry in entries:
            if entry.is_dir(follow_symlinks=False) and not _is_junction(entry):
                _copy_folder(Path(entry.path), copy / entry.name, extension)
            elif entry.is_file(follow_symlinks=False):
                shutil.copyfile(entry.path, copy / entry.name)
            else:
                raise ConfigurationError(MSG_CAPTCHA_NOT_PLAIN.format(label=extension.label, path=entry.path))


def _is_junction(entry: os.DirEntry[str]) -> bool:
    """Whether ``entry`` is a Windows folder link, which counts as a folder and not as a symlink."""
    if sys.platform != "win32":
        return False
    return entry.stat(follow_symlinks=False).st_reparse_tag == stat.IO_REPARSE_TAG_MOUNT_POINT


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


def _unpack(archive: Path | bytes, target: Path, extension: SolverExtension) -> None:
    try:
        with zipfile.ZipFile(io.BytesIO(archive) if isinstance(archive, bytes) else archive) as bundle:
            # extractall() would quietly move such an entry inside, and write a link as a file holding its target; an
            # archive holding either is not the vendor's.
            if any(_escapes(entry.filename) or _is_link(entry) for entry in bundle.infolist()):
                raise ConfigurationError(MSG_CAPTCHA_UNSAFE_ZIP.format(label=extension.label))
            bundle.extractall(target)
    except ConfigurationError:
        raise
    except Exception as exc:  # Each compression method has its own error for damage, and encryption another.
        if isinstance(exc, OSError) and exc.errno is not None:
            raise  # The disk's, such as a full one. bzip2 reports damage as an OSError without a number.
        raise ConfigurationError(MSG_CAPTCHA_BAD_ZIP.format(label=extension.label)) from exc


def _is_link(entry: zipfile.ZipInfo) -> bool:
    return stat.S_ISLNK(entry.external_attr >> 16)  # The upper half is the Unix mode.


def _escapes(entry: str) -> bool:
    # Read both ways, because Windows also splits on backslashes and drive letters.
    windows = PureWindowsPath(entry)
    return bool(windows.anchor) or PurePosixPath(entry).is_absolute() or ".." in windows.parts


def _within(path: Path, folder: Path) -> bool:
    """Whether ``path`` is ``folder`` or lies under it, however either is spelled."""
    path = path.resolve()
    return folder.exists() and any(parent.exists() and parent.samefile(folder) for parent in (path, *path.parents))


def _write_settings(target: Path, solver: ResolvedSolver) -> None:
    extension = solver.extension
    config = target / extension.config_file
    if not config.is_file():
        raise ConfigurationError(MSG_CAPTCHA_LAYOUT.format(label=extension.label, missing=extension.config_file))
    try:
        original = config.read_text(encoding="utf-8")
    except UnicodeDecodeError:
        original = None
    if original is None:
        # Outside the except: the decoding error holds the whole file, and the caller's may have a key in it already.
        missing = MSG_CAPTCHA_LAYOUT_READABLE.format(file=extension.config_file)
        raise ConfigurationError(MSG_CAPTCHA_LAYOUT.format(label=extension.label, missing=missing))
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
