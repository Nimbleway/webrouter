"""Finding a CAPTCHA solver's extension and key, and staging a private copy. Nothing here touches the network.

The layout staged is that of CapSolver's extension v1.17.2, whose release was read on 2026-12-21.
"""

from __future__ import annotations

import json
import os
import stat
import sys
import zipfile
from pathlib import Path

import pytest
from pydantic import SecretStr, ValidationError

from tests.providers.captcha_extension_helpers import (
    CAPSOLVER,
    CONFIG,
    KEY,
    MANIFEST,
    extension,
    no_solver_environment,
    zipped,
)
from web_router._environment import environment
from web_router.exceptions import ConfigurationError
from web_router.providers._captcha_extension import ResolvedSolver, resolve_solver, stage_extension
from web_router.types_captcha import CaptchaSolver

__all__ = ["extension", "no_solver_environment"]

pytestmark = pytest.mark.usefixtures("no_solver_environment")

posix_only = pytest.mark.skipif(sys.platform == "win32", reason="Windows has no owner-only mode bits")


def _stage(source: Path, root: Path, key: str = KEY) -> Path:
    return stage_extension(ResolvedSolver(CAPSOLVER, SecretStr(key), source), source, root)


def _mode(path: Path) -> int:
    return stat.S_IMODE(path.stat().st_mode)


def _contents(folder: Path) -> dict[str, bytes | None]:
    """Every path under ``folder`` and what a file there holds."""
    found = sorted(folder.rglob("*"))
    return {str(path.relative_to(folder)): path.read_bytes() if path.is_file() else None for path in found}


# -- Where the key and the extension come from -------------------------------


def test_the_environment_supplies_the_key_and_the_extension(monkeypatch: pytest.MonkeyPatch, extension: Path) -> None:
    monkeypatch.setenv(CAPSOLVER.env_key, KEY)
    monkeypatch.setenv(CAPSOLVER.env_path, str(extension))

    solver = resolve_solver()

    assert solver.api_key.get_secret_value() == KEY
    assert solver.source == extension


def test_what_is_passed_in_code_wins_over_the_environment(
    monkeypatch: pytest.MonkeyPatch, extension: Path, tmp_path: Path
) -> None:
    monkeypatch.setenv(CAPSOLVER.env_key, "from-the-environment")
    monkeypatch.setenv(CAPSOLVER.env_path, str(tmp_path / "elsewhere"))

    solver = resolve_solver(CaptchaSolver(api_key=SecretStr(KEY), extension_path=extension))

    assert solver.api_key.get_secret_value() == KEY
    assert solver.source == extension


def test_a_missing_key_names_the_variable(extension: Path) -> None:
    with pytest.raises(ConfigurationError, match=CAPSOLVER.env_key):
        resolve_solver(CaptchaSolver(extension_path=extension))


def test_an_extension_nobody_named_is_left_to_the_download() -> None:
    assert resolve_solver(CaptchaSolver(api_key=SecretStr(KEY))).source is None


def test_neither_variable_is_read_when_the_environment_is_off(monkeypatch: pytest.MonkeyPatch, extension: Path) -> None:
    monkeypatch.setenv(CAPSOLVER.env_key, "from-the-environment")
    monkeypatch.setenv(CAPSOLVER.env_path, str(extension))

    with environment(False):
        assert resolve_solver(CaptchaSolver(api_key=SecretStr(KEY))).source is None
        with pytest.raises(ConfigurationError, match=CAPSOLVER.env_key):
            resolve_solver(CaptchaSolver(extension_path=extension))


@pytest.mark.parametrize("name", ["nowhere", "extension.crx"])
def test_a_path_that_is_no_folder_or_zip_names_where_it_came_from(name: str, tmp_path: Path) -> None:
    (tmp_path / "extension.crx").write_bytes(b"Cr24")
    with pytest.raises(ConfigurationError, match=r"captcha_solver\.extension_path"):
        resolve_solver(CaptchaSolver(api_key=SecretStr(KEY), extension_path=tmp_path / name))


# -- The staged copy ---------------------------------------------------------


@pytest.mark.parametrize("packed", [False, True], ids=["folder", "zip"])
def test_only_the_key_and_the_v3_setting_change_in_the_copy(packed: bool, extension: Path, tmp_path: Path) -> None:
    source = zipped(extension, tmp_path / "extension.zip") if packed else extension

    staged = _stage(source, tmp_path)

    assert staged == tmp_path / "extensions" / "capsolver"
    changed = CONFIG.replace("apiKey: ''", f'apiKey: "{KEY}"').replace("RecaptchaV3: true", "RecaptchaV3: false")
    assert (staged / CAPSOLVER.config_file).read_text() == changed
    assert (staged / "manifest.json").read_bytes() == (extension / "manifest.json").read_bytes()
    assert (extension / CAPSOLVER.config_file).read_text() == CONFIG, "the caller's own copy was written to"


def test_a_key_cannot_break_out_of_its_quotes(extension: Path, tmp_path: Path) -> None:
    staged = _stage(extension, tmp_path, key=r"a\1'\"b")

    assert r"""apiKey: "a\\1'\\\"b",""" in (staged / CAPSOLVER.config_file).read_text()


@posix_only
def test_only_the_owner_can_read_the_copy(extension: Path, tmp_path: Path) -> None:
    staged = _stage(extension, tmp_path)

    assert _mode(staged / CAPSOLVER.config_file) == 0o600
    assert {_mode(folder) for folder in (staged.parent, staged, staged / "assets")} == {0o700}


def test_staging_again_replaces_the_copy(extension: Path, tmp_path: Path) -> None:
    staged = _stage(extension, tmp_path, key="first")
    (staged / "left-over.js").write_text("")

    assert _stage(extension, tmp_path, key="second") == staged

    assert '"second"' in (staged / CAPSOLVER.config_file).read_text()
    assert not (staged / "left-over.js").exists()


def test_an_untested_version_is_used_with_a_warning(
    extension: Path, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    _stage(extension, tmp_path)
    assert caplog.text == ""
    (extension / "manifest.json").write_text(json.dumps({**MANIFEST, "version": "9.0.0"}))
    _stage(extension, tmp_path)
    assert "extension 9.0.0 was not tested" in caplog.text


# -- An extension that cannot be staged --------------------------------------


def test_a_copy_the_session_would_replace_is_refused_and_kept(extension: Path, tmp_path: Path) -> None:
    staged = _stage(extension, tmp_path)
    before = _contents(tmp_path)
    with pytest.raises(ConfigurationError, match="outside the browser profile"):
        _stage(staged, tmp_path)
    assert _contents(tmp_path) == before


def test_a_session_folder_inside_the_extension_is_refused_and_the_extension_left_alone(extension: Path) -> None:
    before = _contents(extension)
    with pytest.raises(ConfigurationError, match="outside the browser profile"):
        _stage(extension, extension)
    assert _contents(extension) == before


def test_a_damaged_zip_keeps_the_copy_already_there(extension: Path, tmp_path: Path) -> None:
    root = tmp_path / "session"
    root.mkdir()
    _stage(extension, root, key="first")
    before = _contents(root)
    archive = tmp_path / "extension.zip"
    archive.write_bytes(b"not a zip")

    with pytest.raises(ConfigurationError, match="could not be read"):
        _stage(archive, root, key="second")

    assert _contents(root) == before


@pytest.mark.parametrize("missing", ["manifest.json", CAPSOLVER.config_file])
def test_an_incomplete_extension_leaves_nothing_staged(missing: str, extension: Path, tmp_path: Path) -> None:
    root = tmp_path / "session"
    root.mkdir()
    os.remove(extension / missing)
    with pytest.raises(ConfigurationError, match="unsupported extension layout"):
        _stage(extension, root)
    assert _contents(root) == {}


def test_a_copy_that_cannot_be_put_in_place_brings_the_old_one_back(
    extension: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path / "session"
    root.mkdir()
    target = _stage(extension, root, key="first")
    before, rename = _contents(root), Path.rename

    def refuse_the_new_one(self: Path, to: Path) -> Path:
        if to == target and self.name == target.name:
            raise PermissionError("in use")
        return rename(self, to)

    monkeypatch.setattr(Path, "rename", refuse_the_new_one)
    with pytest.raises(ConfigurationError, match="could not be copied"):
        _stage(extension, root, key="second")

    assert _contents(root) == before


@pytest.mark.parametrize("missing", ["manifest.json", CAPSOLVER.config_file])
def test_a_missing_file_is_an_unsupported_layout(missing: str, extension: Path, tmp_path: Path) -> None:
    os.remove(extension / missing)
    with pytest.raises(ConfigurationError, match=rf"unsupported extension layout.*{missing}"):
        _stage(extension, tmp_path)


@pytest.mark.parametrize(
    ("setting", "named"), [("apiKey", "API key setting"), ("enabledForRecaptchaV3", "reCAPTCHA v3 setting")]
)
def test_a_config_without_a_setting_it_changes_is_an_unsupported_layout(
    setting: str, named: str, extension: Path, tmp_path: Path
) -> None:
    (extension / CAPSOLVER.config_file).write_text(CONFIG.replace(setting, "renamed"))
    with pytest.raises(ConfigurationError, match=rf"unsupported extension layout.*{named}") as raised:
        _stage(extension, tmp_path)
    assert KEY not in str(raised.value)


@pytest.mark.parametrize(
    "entry", ["../outside.js", "/outside.js", "assets/../../outside.js", r"..\outside.js", "C:/x.js"]
)
def test_a_zip_reaching_outside_its_folder_is_refused(entry: str, extension: Path, tmp_path: Path) -> None:
    archive = zipped(extension, tmp_path / "extension.zip")
    with zipfile.ZipFile(archive, "a") as bundle:
        bundle.writestr(entry, "")

    with pytest.raises(ConfigurationError, match="outside its own folder"):
        _stage(archive, tmp_path)

    assert not (tmp_path / "extensions" / "capsolver").exists()


def test_a_damaged_zip_is_a_configuration_error(tmp_path: Path) -> None:
    archive = tmp_path / "extension.zip"
    archive.write_bytes(b"not a zip")
    with pytest.raises(ConfigurationError, match="could not be read"):
        _stage(archive, tmp_path)


def test_a_zip_with_a_damaged_entry_is_a_configuration_error(extension: Path, tmp_path: Path) -> None:
    archive = tmp_path / "extension.zip"
    with zipfile.ZipFile(archive, "w", zipfile.ZIP_DEFLATED) as bundle:
        bundle.writestr("manifest.json", (extension / "manifest.json").read_bytes() * 50)
        start = bundle.getinfo("manifest.json").header_offset + len(bundle.getinfo("manifest.json").FileHeader())
    data = bytearray(archive.read_bytes())
    data[start : start + 4] = b"\xff" * 4
    archive.write_bytes(data)
    with pytest.raises(ConfigurationError, match="could not be read"):
        _stage(archive, tmp_path)


def test_a_config_that_is_not_text_is_an_unsupported_layout(extension: Path, tmp_path: Path) -> None:
    (extension / CAPSOLVER.config_file).write_bytes(b"\xff\xfe")
    with pytest.raises(ConfigurationError, match=r"unsupported extension layout.*readable"):
        _stage(extension, tmp_path)


def test_the_config_keeps_unix_line_ends(extension: Path, tmp_path: Path) -> None:
    """Whatever the platform or the caller's copy uses: the solver's own parser drops newlines but not returns."""
    (extension / CAPSOLVER.config_file).write_bytes(CONFIG.replace("\n", "\r\n").encode())
    staged = _stage(extension, tmp_path)
    assert b"\r" not in (staged / CAPSOLVER.config_file).read_bytes()


# -- The key stays out of sight ----------------------------------------------


def test_the_key_is_in_no_repr() -> None:
    solver = CaptchaSolver(api_key=SecretStr(KEY))
    assert KEY not in repr(solver)
    assert KEY not in repr(ResolvedSolver(CAPSOLVER, SecretStr(KEY), Path("extension")))


def test_a_mistyped_setting_does_not_print_its_value() -> None:
    with pytest.raises(ValidationError) as raised:
        CaptchaSolver.model_validate({"apikey": KEY})
    assert KEY not in str(raised.value)
