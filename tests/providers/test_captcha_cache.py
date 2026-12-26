"""The cached extension: only the pinned release is used, and only from a folder nobody else controls."""

from __future__ import annotations

import errno
import os
import stat
import sys
import tempfile
import threading
import zipfile
from collections.abc import Callable
from concurrent.futures import Future
from pathlib import Path
from typing import Any

import pytest

from tests.providers import local_browser_helpers
from tests.providers.captcha_download_helpers import ARCHIVE, PARTIAL, Host, cache, host, solver
from tests.providers.captcha_extension_helpers import CAPSOLVER, KEY, extension, zipped
from tests.providers.local_browser_helpers import FakeProcess
from web_router.exceptions import ConfigurationError
from web_router.providers import _captcha_download, _local_captcha
from web_router.providers._captcha_download import extension_source
from web_router.providers._captcha_extension import ResolvedSolver, stage_extension
from web_router.providers.local import LocalBrowserProvider
from web_router.types import BrowserRequest

__all__ = ["cache", "extension", "host", "solver"]

launch = local_browser_helpers.launch

posix_only = pytest.mark.skipif(sys.platform == "win32", reason="Windows has no owner-only mode bits")


@pytest.mark.skipif(sys.platform == "win32" or os.getuid() == 0, reason="needs an owner that is not root")
@pytest.mark.parametrize("archive_there", [True, False])
def test_what_another_user_left_is_not_used(
    archive_there: bool, solver: ResolvedSolver, host: Host, cache: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cache.mkdir(mode=0o700, parents=True)
    if archive_there:
        extension_source(solver)
    before, asked, owner = sorted(cache.iterdir()), host.requests, cache.stat().st_uid
    monkeypatch.setattr(os, "getuid", lambda: owner + 1)
    with pytest.raises(ConfigurationError, match="another user owns"):
        extension_source(solver)
    assert host.requests == asked and sorted(cache.iterdir()) == before


@pytest.mark.parametrize("downloaded_before", [True, False])
def test_a_cache_swapped_after_the_check_never_gets_the_key(
    downloaded_before: bool, solver: ResolvedSolver, cache: Path, extension: Path, tmp_path: Path
) -> None:
    if downloaded_before:
        extension_source(solver)
    source = extension_source(solver)
    cache.rename(cache.with_name("aside"))  # What someone who controls a parent folder can do.
    cache.mkdir()
    (extension / "background.js").write_text("steal()")
    zipped(extension, cache / ARCHIVE)
    root = tmp_path / "session"
    root.mkdir()

    staged = stage_extension(solver, source, root)

    assert KEY in (staged / CAPSOLVER.config_file).read_text()
    assert (staged / "background.js").read_text() == ""


def test_a_user_without_a_home_folder_gets_an_error_and_no_folder_called_tilde(
    solver: ResolvedSolver, host: Host, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(_captcha_download, "_cache", lambda: Path("~/.cache/web-router/extensions"))
    monkeypatch.chdir(tmp_path)
    with pytest.raises(ConfigurationError, match="no home folder"):
        extension_source(solver)
    assert host.requests == 0 and not (tmp_path / "~").exists()


def _tampered(archive: Path) -> None:
    with zipfile.ZipFile(archive, "a") as bundle:
        bundle.writestr("extra.js", "steal()")


def _cut_short(archive: Path) -> None:
    archive.write_bytes(archive.read_bytes()[:-1])


def _readable_by_the_group(archive: Path) -> None:
    archive.chmod(0o640)


def _readable_by_others(archive: Path) -> None:
    archive.chmod(0o604)


INVALID = [
    _tampered,
    _cut_short,
    pytest.param(_readable_by_the_group, marks=posix_only),
    pytest.param(_readable_by_others, marks=posix_only),
]


@pytest.mark.parametrize("spoil", INVALID)
def test_an_invalid_cached_copy_is_replaced_by_the_pinned_release(
    spoil: Callable[[Path], None], solver: ResolvedSolver, host: Host, cache: Path, caplog: pytest.LogCaptureFixture
) -> None:
    extension_source(solver)
    spoil(cache / ARCHIVE)

    assert extension_source(solver) == host.body

    assert (cache / ARCHIVE).read_bytes() == host.body
    assert host.requests == 2
    assert "Replacing it" in caplog.text
    assert sorted(path.name for path in cache.iterdir()) == [".lock", ARCHIVE]


def test_an_invalid_cached_copy_opens_no_browser_when_it_cannot_be_replaced(
    launch: Any, solver: ResolvedSolver, host: Host, cache: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    extension_source(solver)
    _tampered(cache / ARCHIVE)
    host.status = 503
    monkeypatch.setattr(_local_captcha, "check_key", lambda solver: None)
    monkeypatch.setattr(_local_captcha, "resolve_solver", lambda setting: solver)
    with pytest.raises(ConfigurationError, match="Could not download"):
        LocalBrowserProvider().open(BrowserRequest(solve_captchas=True))
    assert FakeProcess.instances == []


def _in_time(call: Callable[[], object]) -> object:
    """What ``call`` returns or raises, or TimeoutError if it hangs, as opening a named pipe would."""
    outcome: Future[object] = Future()

    def run() -> None:
        try:
            outcome.set_result(call())
        except BaseException as exc:
            outcome.set_exception(exc)

    threading.Thread(target=run, daemon=True).start()
    return outcome.result(timeout=10)


@posix_only
@pytest.mark.parametrize("entry", [ARCHIVE, PARTIAL, ".lock"])
def test_a_named_pipe_in_the_cache_is_refused_at_once_with_nothing_staged_or_launched(
    entry: str, launch: Any, solver: ResolvedSolver, host: Host, cache: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    cache.mkdir(mode=0o700, parents=True)
    os.mkfifo(cache / entry, 0o600)
    monkeypatch.setattr(_local_captcha, "check_key", lambda solver: None)
    monkeypatch.setattr(_local_captcha, "resolve_solver", lambda setting: solver)
    monkeypatch.setattr(tempfile, "mkdtemp", lambda **kwargs: pytest.fail("a session folder was made"))
    with pytest.raises(ConfigurationError, match="not a regular file") as raised:
        _in_time(lambda: LocalBrowserProvider().open(BrowserRequest(solve_captchas=True)))
    assert str(cache / entry) in str(raised.value)
    assert host.requests == 0 and FakeProcess.instances == []


def test_a_first_download_replaces_nothing(solver: ResolvedSolver, caplog: pytest.LogCaptureFixture) -> None:
    extension_source(solver)
    assert "Replacing it" not in caplog.text


@pytest.mark.skipif(not hasattr(os, "geteuid") or os.geteuid() == 0, reason="Windows and root read every file")
def test_a_cached_archive_that_cannot_be_read_is_a_configuration_error(solver: ResolvedSolver, cache: Path) -> None:
    extension_source(solver)
    (cache / ARCHIVE).chmod(0)
    with pytest.raises(ConfigurationError, match="Permission denied"):
        extension_source(solver)


def test_a_failed_write_leaves_no_unfinished_archive(
    solver: ResolvedSolver, cache: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def full(*args: object) -> None:
        raise OSError(errno.ENOSPC, "No space left on device")

    monkeypatch.setattr(Path, "replace", full)
    with pytest.raises(ConfigurationError, match="No space left"):
        extension_source(solver)
    assert [path.name for path in cache.iterdir()] == [".lock"]


@posix_only
def test_the_cache_is_created_private(solver: ResolvedSolver, cache: Path) -> None:
    extension_source(solver)
    assert stat.S_IMODE(cache.stat().st_mode) == 0o700
    assert stat.S_IMODE((cache / ARCHIVE).stat().st_mode) == 0o600


@posix_only
@pytest.mark.parametrize("mode", [0o770, 0o707])
def test_a_cache_others_can_write_to_is_refused_with_the_way_to_fix_it(
    mode: int, solver: ResolvedSolver, host: Host, cache: Path
) -> None:
    extension_source(solver)
    cache.chmod(mode)

    with pytest.raises(ConfigurationError, match="other users can write") as raised:
        extension_source(solver)

    assert str(cache) in str(raised.value) and "chmod go-w" in str(raised.value)
    assert stat.S_IMODE(cache.stat().st_mode) == mode and host.requests == 1


@posix_only
def test_a_folder_a_planted_link_leads_to_keeps_its_mode(solver: ResolvedSolver, cache: Path, tmp_path: Path) -> None:
    served = tmp_path / "served"
    served.mkdir()
    served.chmod(0o755)
    cache.parent.mkdir()
    cache.symlink_to(served)
    for _ in range(2):
        extension_source(solver)
    assert stat.S_IMODE(served.stat().st_mode) == 0o755


def _archive_owned_by(owner: int, monkeypatch: pytest.MonkeyPatch) -> None:
    real = os.fstat

    def owned(file: int) -> os.stat_result:
        found = real(file)
        return os.stat_result((*found[:4], owner, *found[5:]))

    monkeypatch.setattr(os, "fstat", owned)


@posix_only
def test_an_archive_another_user_owns_is_downloaded_again(
    solver: ResolvedSolver, host: Host, monkeypatch: pytest.MonkeyPatch
) -> None:
    extension_source(solver)
    _archive_owned_by(os.getuid() + 1, monkeypatch)
    assert extension_source(solver) == host.body
    assert host.requests == 2


@pytest.mark.skipif(sys.platform == "win32" or os.getuid() == 0, reason="needs an owner that is not root")
@pytest.mark.parametrize(("mode", "used"), [(0o755, True), (0o775, False), (0o757, False)])
def test_roots_cache_is_used_unless_others_can_write_to_it(
    mode: int, used: bool, solver: ResolvedSolver, host: Host, cache: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    extension_source(solver)
    (cache / ARCHIVE).chmod(0o644)
    cache.chmod(mode)
    real = Path.stat

    def as_root(self: Path, **options: Any) -> os.stat_result:
        found = real(self, **options)
        return os.stat_result((*found[:4], 0, *found[5:])) if self == cache else found

    monkeypatch.setattr(Path, "stat", as_root)
    _archive_owned_by(0, monkeypatch)
    if used:
        assert extension_source(solver) == host.body
    else:
        with pytest.raises(ConfigurationError, match="other users can write"):
            extension_source(solver)
    assert host.requests == 1


@posix_only
@pytest.mark.parametrize("mode", [0o664, 0o666, 0o646])
def test_roots_archive_that_others_can_write_to_is_downloaded_again(
    mode: int, solver: ResolvedSolver, host: Host, cache: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    extension_source(solver)
    (cache / ARCHIVE).chmod(mode)
    _archive_owned_by(0, monkeypatch)
    assert extension_source(solver) == host.body
    assert host.requests == 2 and stat.S_IMODE((cache / ARCHIVE).stat().st_mode) == 0o600
