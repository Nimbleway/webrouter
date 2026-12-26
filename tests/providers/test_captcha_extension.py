"""Finding a CAPTCHA solver's extension and key, and staging a private copy. Nothing here touches the network.

The layout staged is that of CapSolver's extension v1.17.2, whose release was read on 2026-12-21.
"""

from __future__ import annotations

import json
import os
import shutil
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
    SITE,
    SITES_VARIABLE,
    contents,
    extension,
    no_solver_environment,
    root,
    stage,
    zipped,
)
from web_router._environment import environment
from web_router.exceptions import ConfigurationError
from web_router.providers._captcha_extension import ResolvedSolver, resolve_solver
from web_router.types_captcha import CaptchaSolver

__all__ = ["extension", "no_solver_environment", "root"]

pytestmark = pytest.mark.usefixtures("no_solver_environment")

posix_only = pytest.mark.skipif(sys.platform == "win32", reason="Windows has no owner-only mode bits")


def _mode(path: Path) -> int:
    return stat.S_IMODE(path.stat().st_mode)


# -- Where the key and the extension come from -------------------------------


def test_the_environment_supplies_the_key_and_the_extension(monkeypatch: pytest.MonkeyPatch, extension: Path) -> None:
    monkeypatch.setenv(CAPSOLVER.env_key, KEY)
    monkeypatch.setenv(CAPSOLVER.env_path, str(extension))
    monkeypatch.setenv(SITES_VARIABLE, SITE)

    solver = resolve_solver()

    assert solver.api_key.get_secret_value() == KEY
    assert solver.source == extension


def test_what_is_passed_in_code_wins_over_the_environment(
    monkeypatch: pytest.MonkeyPatch, extension: Path, tmp_path: Path
) -> None:
    monkeypatch.setenv(CAPSOLVER.env_key, "from-the-environment")
    monkeypatch.setenv(CAPSOLVER.env_path, str(tmp_path / "elsewhere"))

    solver = resolve_solver(CaptchaSolver(sites=(SITE,), api_key=SecretStr(KEY), extension_path=extension))

    assert solver.api_key.get_secret_value() == KEY
    assert solver.source == extension


def test_an_extension_nobody_named_is_left_to_the_download() -> None:
    assert resolve_solver(CaptchaSolver(sites=(SITE,), api_key=SecretStr(KEY))).source is None


def test_an_empty_path_in_code_counts_as_unset_even_where_an_extension_is(
    monkeypatch: pytest.MonkeyPatch, extension: Path, tmp_path: Path
) -> None:
    here = tmp_path / "here"
    shutil.copytree(extension, here)
    monkeypatch.chdir(here)
    solver = CaptchaSolver.model_validate({"api_key": KEY, "sites": [SITE], "extension_path": ""})
    assert resolve_solver(solver).source is None

    monkeypatch.setenv(CAPSOLVER.env_path, str(extension))
    assert resolve_solver(solver).source == extension


@pytest.mark.parametrize("path", [".", Path(".")])
def test_the_working_folder_can_be_named(
    path: str | Path, monkeypatch: pytest.MonkeyPatch, extension: Path, tmp_path: Path
) -> None:
    monkeypatch.chdir(extension)
    monkeypatch.setenv(CAPSOLVER.env_path, str(tmp_path / "elsewhere"))
    solver = CaptchaSolver.model_validate({"api_key": KEY, "sites": [SITE], "extension_path": path})
    source = resolve_solver(solver).source
    assert source is not None
    assert source.samefile(extension)


@pytest.mark.parametrize("name", ["vendor", "extension.ZIP"])
def test_a_path_may_start_at_the_home_folder(
    name: str, monkeypatch: pytest.MonkeyPatch, extension: Path, tmp_path: Path
) -> None:
    zipped(extension, tmp_path / "extension.ZIP")
    for variable in ("HOME", "USERPROFILE"):
        monkeypatch.setenv(variable, str(tmp_path))
    solver = resolve_solver(CaptchaSolver(sites=(SITE,), api_key=SecretStr(KEY), extension_path=Path("~") / name))
    assert solver.source == tmp_path / name


def test_neither_variable_is_read_when_the_environment_is_off(monkeypatch: pytest.MonkeyPatch, extension: Path) -> None:
    monkeypatch.setenv(CAPSOLVER.env_key, "from-the-environment")
    monkeypatch.setenv(CAPSOLVER.env_path, str(extension))

    with environment(False):
        assert resolve_solver(CaptchaSolver(sites=(SITE,), api_key=SecretStr(KEY))).source is None
        with pytest.raises(ConfigurationError, match=CAPSOLVER.env_key):
            resolve_solver(CaptchaSolver(extension_path=extension))


@pytest.mark.parametrize("name", ["nowhere", "extension.crx"])
def test_a_path_that_is_no_folder_or_zip_names_where_it_came_from(name: str, tmp_path: Path) -> None:
    (tmp_path / "extension.crx").write_bytes(b"Cr24")
    with pytest.raises(ConfigurationError, match=r"captcha_solver\.extension_path"):
        resolve_solver(CaptchaSolver(sites=(SITE,), api_key=SecretStr(KEY), extension_path=tmp_path / name))


# -- The staged copy ---------------------------------------------------------


@pytest.mark.parametrize("packed", [False, True], ids=["folder", "zip"])
def test_only_the_manifest_and_three_settings_change_in_the_copy(packed: bool, extension: Path, tmp_path: Path) -> None:
    source = zipped(extension, tmp_path / "extension.zip") if packed else extension

    staged = stage(source, tmp_path)

    assert staged == tmp_path / "extensions" / "capsolver"
    changed = CONFIG.replace("apiKey: ''", f'apiKey: "{KEY}"').replace("RecaptchaV3: true", "RecaptchaV3: false")
    changed = changed.replace("reCaptchaMode: 'click'", 'reCaptchaMode: "token"')
    assert (staged / CAPSOLVER.config_file).read_text() == changed
    ours, theirs = contents(staged), contents(extension)
    assert {name for name in theirs if ours[name] != theirs[name]} == {"manifest.json", CAPSOLVER.config_file}
    assert ours.keys() == theirs.keys()
    assert (extension / CAPSOLVER.config_file).read_text() == CONFIG, "the caller's own copy was written to"


def test_a_key_cannot_break_out_of_its_quotes(extension: Path, tmp_path: Path) -> None:
    staged = stage(extension, tmp_path, key=r"a\1'\"b")

    assert r"""apiKey: "a\\1'\\\"b",""" in (staged / CAPSOLVER.config_file).read_text()


@posix_only
@pytest.mark.parametrize("packed", [False, True], ids=["folder", "zip"])
def test_only_the_owner_can_read_the_copy(packed: bool, extension: Path, tmp_path: Path) -> None:
    source = zipped(extension, tmp_path / "extension.zip") if packed else extension

    staged = stage(source, tmp_path)

    assert _mode(staged / CAPSOLVER.config_file) == 0o600
    assert _mode(staged.parent) == 0o700, "the folder that closes everything under it to other users"


def test_an_untested_version_is_used_with_a_warning(
    extension: Path, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    for session in ("tested", "untested"):
        (tmp_path / session).mkdir()
    stage(extension, tmp_path / "tested")
    assert caplog.text == ""
    (extension / "manifest.json").write_text(json.dumps({**MANIFEST, "version": "9.0.0"}))
    stage(extension, tmp_path / "untested")
    assert "extension 9.0.0 was not tested" in caplog.text


# -- An extension that cannot be staged --------------------------------------


@pytest.mark.parametrize("session", [".", "assets"])
def test_a_session_folder_inside_the_extension_is_refused_and_the_extension_left_alone(
    session: str, extension: Path
) -> None:
    before = contents(extension)
    with pytest.raises(ConfigurationError, match="outside the browser profile"):
        stage(extension, extension / session)
    assert contents(extension) == before


@pytest.mark.parametrize("packed", [False, True], ids=["folder", "zip"])
@pytest.mark.parametrize("missing", ["manifest.json", CAPSOLVER.config_file])
def test_an_incomplete_extension_is_an_unsupported_layout_and_leaves_nothing_staged(
    missing: str, packed: bool, extension: Path, root: Path, tmp_path: Path
) -> None:
    os.remove(extension / missing)
    source = zipped(extension, tmp_path / "extension.zip") if packed else extension
    with pytest.raises(ConfigurationError, match=rf"unsupported extension layout.*{missing}"):
        stage(source, root)
    assert contents(root) == {}


@pytest.mark.parametrize("text", ["not json", "[]", "{}", '{"version": ""}'])
def test_a_manifest_that_states_no_version_is_an_unsupported_layout(text: str, extension: Path, root: Path) -> None:
    (extension / "manifest.json").write_text(text)
    with pytest.raises(ConfigurationError, match="unsupported extension layout"):
        stage(extension, root)
    assert contents(root) == {}


@pytest.mark.parametrize(
    ("setting", "named"),
    [
        ("apiKey", "API key setting"),
        ("enabledForRecaptchaV3", "reCAPTCHA v3 setting"),
        ("reCaptchaMode", "reCAPTCHA v2 mode setting"),
    ],
)
def test_a_config_without_a_setting_it_changes_is_an_unsupported_layout(
    setting: str, named: str, extension: Path, tmp_path: Path
) -> None:
    (extension / CAPSOLVER.config_file).write_text(CONFIG.replace(setting, "renamed"))
    with pytest.raises(ConfigurationError, match=rf"unsupported extension layout.*{named}") as raised:
        stage(extension, tmp_path)
    assert KEY not in str(raised.value)


@pytest.mark.parametrize(
    "entry", ["../outside.js", "/outside.js", "assets/../../outside.js", r"..\outside.js", "C:/x.js"]
)
def test_a_zip_reaching_outside_its_folder_is_refused(entry: str, extension: Path, tmp_path: Path) -> None:
    archive = zipped(extension, tmp_path / "extension.zip")
    with zipfile.ZipFile(archive, "a") as bundle:
        bundle.writestr(entry, "")

    with pytest.raises(ConfigurationError, match="outside its own folder"):
        stage(archive, tmp_path)

    assert not (tmp_path / "extensions" / "capsolver").exists()


@pytest.mark.parametrize("method", [zipfile.ZIP_DEFLATED, zipfile.ZIP_BZIP2, zipfile.ZIP_LZMA])
def test_a_zip_with_a_damaged_entry_is_a_configuration_error(method: int, extension: Path, tmp_path: Path) -> None:
    archive = tmp_path / "extension.zip"
    with zipfile.ZipFile(archive, "w", method) as bundle:
        bundle.writestr("manifest.json", (extension / "manifest.json").read_bytes() * 50)
        start = bundle.getinfo("manifest.json").header_offset + len(bundle.getinfo("manifest.json").FileHeader())
    data = bytearray(archive.read_bytes())
    data[start + 9 : start + 25] = b"\xff" * 16  # Past the 9 bytes of LZMA settings, so the data itself is damaged.
    archive.write_bytes(data)
    with pytest.raises(ConfigurationError, match="could not be read"):
        stage(archive, tmp_path)


def test_a_config_that_is_not_text_is_an_unsupported_layout(extension: Path, tmp_path: Path) -> None:
    (extension / CAPSOLVER.config_file).write_bytes(b"\xff\xfe" + KEY.encode())
    with pytest.raises(ConfigurationError, match=r"unsupported extension layout.*readable") as raised:
        stage(extension, tmp_path)
    assert raised.value.__context__ is None, "the decoding error holds the file, and the key the caller had in it"


def test_an_encrypted_zip_is_a_configuration_error(extension: Path, root: Path, tmp_path: Path) -> None:
    archive = tmp_path / "extension.zip"
    with zipfile.ZipFile(archive, "w") as bundle:
        bundle.write(extension / "manifest.json", "manifest.json")
    data = bytearray(archive.read_bytes())
    data[6] |= 1  # The entry's encryption flag, here and in the central directory.
    data[data.index(b"PK\x01\x02") + 8] |= 1
    archive.write_bytes(data)
    with pytest.raises(ConfigurationError, match="could not be read"):
        stage(archive, root)
    assert contents(root) == {}


def test_the_config_keeps_unix_line_ends(extension: Path, tmp_path: Path) -> None:
    """Whatever the platform or the caller's copy uses: the solver's own parser drops newlines but not returns."""
    (extension / CAPSOLVER.config_file).write_bytes(CONFIG.replace("\n", "\r\n").encode())
    staged = stage(extension, tmp_path)
    assert b"\r" not in (staged / CAPSOLVER.config_file).read_bytes()


# -- The key stays out of sight ----------------------------------------------


def test_the_key_is_in_no_repr() -> None:
    solver = CaptchaSolver(sites=(SITE,), api_key=SecretStr(KEY))
    assert KEY not in repr(solver)
    assert KEY not in repr(ResolvedSolver(CAPSOLVER, SecretStr(KEY), (SITE,), Path("extension")))


def test_a_mistyped_setting_does_not_print_its_value() -> None:
    with pytest.raises(ValidationError) as raised:
        CaptchaSolver.model_validate({"apikey": KEY})
    assert KEY not in str(raised.value)
