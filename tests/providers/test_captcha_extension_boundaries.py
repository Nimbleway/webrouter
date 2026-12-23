"""What staging a CAPTCHA solver's extension will not read, write over or leave behind."""

from __future__ import annotations

import errno
import os
import shutil
import stat
import sys
import traceback
import zipfile
from pathlib import Path

import pytest
from pydantic import SecretStr

from tests.providers.captcha_extension_helpers import CAPSOLVER, KEY, SITE, contents, extension, root, zipped
from web_router.exceptions import ConfigurationError
from web_router.providers._captcha_extension import ResolvedSolver, stage_extension

__all__ = ["extension", "root"]

needs_links = pytest.mark.skipif(sys.platform == "win32", reason="making a symlink takes a privilege on Windows")


def _stage(source: Path, root: Path, key: str = KEY) -> Path:
    return stage_extension(ResolvedSolver(CAPSOLVER, SecretStr(key), (SITE,), source), source, root)


@pytest.mark.parametrize("source", ["folder", "damaged zip", "the copy itself"])
def test_a_copy_already_there_is_refused_and_kept(source: str, extension: Path, root: Path, tmp_path: Path) -> None:
    staged = _stage(extension, root, "first")
    before = contents(root)
    damaged = tmp_path / "extension.zip"
    damaged.write_bytes(b"not a zip")
    sources = {"folder": extension, "damaged zip": damaged, "the copy itself": staged}

    with pytest.raises(ConfigurationError, match="already exists") as raised:
        _stage(sources[source], root, "second")

    assert str(root / "extensions") in str(raised.value)
    assert contents(root) == before


@needs_links
@pytest.mark.parametrize("dangling", [False, True])
def test_an_extensions_folder_that_leads_outside_the_session_is_refused(
    dangling: bool, extension: Path, root: Path, tmp_path: Path
) -> None:
    outside = tmp_path / "outside"
    if not dangling:
        outside.mkdir()
        (outside / "mine.txt").write_text("mine")
    (root / "extensions").symlink_to(outside)

    with pytest.raises(ConfigurationError, match="already exists"):
        _stage(extension, root)

    assert (root / "extensions").readlink() == outside
    assert outside.exists() is not dangling
    assert dangling or contents(outside) == {"mine.txt": b"mine"}


@needs_links
@pytest.mark.parametrize("kind", ["file", "folder", "dangling", "pipe"])
def test_a_link_or_special_file_in_the_extension_is_refused(
    kind: str, extension: Path, root: Path, tmp_path: Path
) -> None:
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "private.txt").write_text("private")
    entry = extension / "assets" / "entry"
    if kind == "pipe":
        os.mkfifo(entry)
    else:
        entry.symlink_to({"file": outside / "private.txt", "folder": outside, "dangling": tmp_path / "gone"}[kind])

    with pytest.raises(ConfigurationError, match="link or a special file") as raised:
        _stage(extension, root)

    assert str(entry) in str(raised.value)
    assert contents(root) == {}


def test_a_folder_that_holds_no_extension_is_refused_before_anything_is_copied(
    root: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    wrong, copied = tmp_path / "wrong", []
    wrong.mkdir()
    (wrong / "private.txt").write_text("private")
    monkeypatch.setattr(shutil, "copyfile", lambda file, copy: copied.append(file))

    with pytest.raises(ConfigurationError, match=r"no manifest\.json"):
        _stage(wrong, root)

    assert copied == []
    assert contents(root) == {}


@pytest.mark.skipif(sys.platform != "win32", reason="junctions are a Windows folder link")
def test_a_junction_in_the_extension_is_refused(extension: Path, root: Path, tmp_path: Path) -> None:
    import _winapi

    (tmp_path / "outside").mkdir()
    _winapi.CreateJunction(str(tmp_path / "outside"), str(extension / "assets" / "entry"))

    with pytest.raises(ConfigurationError, match="link or a special file"):
        _stage(extension, root)

    assert contents(root) == {}


@needs_links
def test_the_extension_folder_itself_may_be_a_link(extension: Path, root: Path, tmp_path: Path) -> None:
    link = tmp_path / "link"
    link.symlink_to(extension)

    staged = _stage(link, root)

    assert not staged.is_symlink()
    assert contents(staged).keys() == contents(extension).keys()


def test_a_link_in_a_zip_is_refused(extension: Path, root: Path, tmp_path: Path) -> None:
    archive = zipped(extension, tmp_path / "extension.zip")
    entry = zipfile.ZipInfo("assets/entry")
    entry.create_system = 3
    entry.external_attr = (stat.S_IFLNK | 0o777) << 16
    with zipfile.ZipFile(archive, "a") as bundle:
        bundle.writestr(entry, str(tmp_path / "outside"))

    with pytest.raises(ConfigurationError, match="holds a link"):
        _stage(archive, root)

    assert contents(root) == {}


def test_a_disk_that_fills_while_unpacking_is_not_called_a_damaged_zip(
    extension: Path, root: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def full(*args: object) -> None:
        raise OSError(errno.ENOSPC, "No space left on device")

    monkeypatch.setattr(zipfile.ZipFile, "extractall", full)
    with pytest.raises(ConfigurationError, match=r"could not be copied.*No space left"):
        _stage(zipped(extension, tmp_path / "extension.zip"), root)
    assert contents(root) == {}


# -- A copy that cannot be removed again -------------------------------------


@pytest.fixture
def stuck(monkeypatch: pytest.MonkeyPatch) -> None:
    """A disk that fills while the key is being written, and a folder that then cannot be removed."""

    def full(*args: object) -> int:
        raise OSError(errno.ENOSPC, "No space left on device")

    def refused(path: Path, ignore_errors: bool = False, **kwargs: object) -> None:
        if not ignore_errors:
            raise PermissionError(errno.EACCES, "in use", str(path))

    monkeypatch.setattr(os, "open", full)
    monkeypatch.setattr(shutil, "rmtree", refused)


@pytest.mark.usefixtures("stuck")
def test_a_copy_that_cannot_be_removed_is_named_without_the_key(extension: Path, root: Path) -> None:
    with pytest.raises(ConfigurationError, match="could not be removed") as raised:
        _stage(extension, root)

    assert f"delete {root / 'extensions'}." in str(raised.value)
    assert isinstance(raised.value.__cause__, OSError)
    assert raised.value.__cause__.errno == errno.ENOSPC
    assert KEY not in "".join(traceback.format_exception(raised.value))


@pytest.mark.usefixtures("stuck")
def test_an_interrupt_stays_one_and_names_the_copy_left(
    extension: Path, root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def interrupt(*args: object) -> int:
        raise KeyboardInterrupt

    monkeypatch.setattr(os, "open", interrupt)
    with pytest.raises(KeyboardInterrupt) as raised:
        _stage(extension, root)

    assert f"delete {root / 'extensions'}." in raised.value.__notes__[0]


@pytest.mark.skipif(sys.platform == "win32", reason="Windows has no folder mode bits")
def test_a_read_only_extension_leaves_nothing_when_copying_fails(
    root: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    source, copied, copyfile = tmp_path / "read-only", [], shutil.copyfile
    for name in ("one", "two"):
        (source / name).mkdir(parents=True)
        (source / name / "file.js").write_text("")
        (source / name).chmod(0o500)
    (source / "manifest.json").write_text("{}")

    def fail_on_the_second(file: str, copy: Path) -> None:
        copied.extend([file] if file.endswith("file.js") else [])
        if len(copied) == 2:
            raise PermissionError(errno.EACCES, "unreadable", file)
        copyfile(file, copy)

    monkeypatch.setattr(shutil, "copyfile", fail_on_the_second)
    try:
        with pytest.raises(ConfigurationError, match="unreadable"):
            _stage(source, root)
    finally:
        for name in ("one", "two"):
            (source / name).chmod(0o700)

    assert contents(root) == {}
