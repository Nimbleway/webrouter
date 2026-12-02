"""SDK validation and lifecycle tests for saved Chromium profiles."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

import pytest

from tests.providers import local_browser_helpers
from tests.providers.local_browser_helpers import BROWSER_GUID, FakeProcess
from web_router import WebRouter
from web_router.constants import LOCAL_DEVTOOLS_PORT_FILE
from web_router.constants_local import MSG_LOCAL_PROFILE_IN_USE
from web_router.exceptions import ConfigurationError, ProviderError

launch = local_browser_helpers.launch
saved_profiles = local_browser_helpers.saved_profiles


@pytest.mark.parametrize("name", ["", ".", "../other", "a/b", r"a\b", "A", "con", "a" * 65])
def test_local_profile_names_are_validated(launch: Any, saved_profiles: Path, name: str) -> None:
    with WebRouter() as router, pytest.raises(ConfigurationError, match="local browser profile name"):
        router.open_browser("local", profile=name, persist_profile=True)
    assert not saved_profiles.exists()
    assert not FakeProcess.instances


@pytest.mark.parametrize(
    "options",
    [
        {"profile": "work"},
        {"profile": "work", "persist_profile": False},
        {"persist_profile": True},
    ],
)
def test_local_persistence_requires_opt_in(launch: Any, saved_profiles: Path, options: dict[str, Any]) -> None:
    with WebRouter() as router, pytest.raises(ConfigurationError, match="require both"):
        router.open_browser("local", **options)
    assert not saved_profiles.exists()
    assert not FakeProcess.instances


def test_saved_profile_lock_is_held_until_release(launch: Any, saved_profiles: Path) -> None:
    with WebRouter() as first, WebRouter() as second:
        with first.open_browser("local", profile="work", persist_profile=True) as browser:
            with pytest.raises(ConfigurationError) as error:
                second.open_browser("local", profile="work", persist_profile=True)
            assert str(error.value) == MSG_LOCAL_PROFILE_IN_USE
            assert "remove" not in str(error.value)
            assert "task manager" not in str(error.value)
            assert len(FakeProcess.instances) == 1
            assert browser.session.raw is None
            assert browser.cdp_url not in browser.session.model_dump_json()
            assert BROWSER_GUID not in repr(browser.session)
        assert not (saved_profiles / "work" / ".in-use").exists()
        with second.open_browser("local", profile="work", persist_profile=True):
            assert len(FakeProcess.instances) == 2
    profile_root = saved_profiles / "work"
    assert list(profile_root.iterdir()) == [profile_root / "profile"]
    assert not (profile_root / "profile" / LOCAL_DEVTOOLS_PORT_FILE).exists()


def test_saved_profile_stays_locked_if_chromium_cannot_stop(
    launch: Any, saved_profiles: Path, caplog: pytest.LogCaptureFixture
) -> None:
    launch["undying"] = True
    with WebRouter() as first, WebRouter() as second:
        browser = first.open_browser("local", profile="work", persist_profile=True)
        with pytest.raises(ProviderError, match="profile remains locked"):
            browser.release()
        assert "Chromium did not close gracefully" in caplog.text
        assert browser.cdp_url not in caplog.text
        with pytest.raises(ConfigurationError, match="already in use"):
            second.open_browser("local", profile="work", persist_profile=True)
        FakeProcess.instances[0].returncode = 0
        browser.release()
    assert not (saved_profiles / "work" / ".in-use").exists()


def test_saved_profile_startup_failure_ignores_stale_endpoint_and_unlocks(launch: Any, saved_profiles: Path) -> None:
    profile = saved_profiles / "work" / "profile"
    profile.mkdir(parents=True, mode=0o700)
    saved_profiles.chmod(0o700)
    (profile / LOCAL_DEVTOOLS_PORT_FILE).write_text("1234\n/devtools/browser/stale\n")
    launch.update(announce="failure", exit_code=1)
    with WebRouter() as router, pytest.raises(ProviderError, match="exited"):
        router.open_browser("local", profile="work", persist_profile=True)
    assert not (profile.parent / ".in-use").exists()
    assert not (profile / LOCAL_DEVTOOLS_PORT_FILE).exists()
    assert not (profile.parent / "browser.log").exists()


def test_saved_profile_rejects_symlink(launch: Any, saved_profiles: Path, tmp_path: Path) -> None:
    other = tmp_path / "other"
    other.mkdir()
    saved_profiles.mkdir(mode=0o700)
    try:
        (saved_profiles / "work").symlink_to(other, target_is_directory=True)
    except OSError:
        pytest.skip("cannot create directory symlinks")
    with WebRouter() as router, pytest.raises(ConfigurationError, match="WebRouter-managed"):
        router.open_browser("local", profile="work", persist_profile=True)
    assert not FakeProcess.instances
    assert list(other.iterdir()) == []


@pytest.mark.skipif(os.name != "posix", reason="POSIX directory permissions")
def test_named_profiles_refuse_shared_storage(launch: Any, saved_profiles: Path) -> None:
    saved_profiles.mkdir()
    saved_profiles.chmod(0o755)
    with WebRouter() as router, pytest.raises(ConfigurationError, match="accessible only to its owner"):
        router.open_browser("local", profile="work", persist_profile=True)
    assert not FakeProcess.instances


def test_named_profiles_refuse_profile_directory_override(launch: Any, saved_profiles: Path) -> None:
    with WebRouter() as router, pytest.raises(ConfigurationError, match="profile-directory"):
        router.open_browser(
            "local", profile="work", persist_profile=True, provider_options={"profile-directory": "../other"}
        )
    assert not saved_profiles.exists()
    assert not FakeProcess.instances


def test_named_profiles_ignore_a_stale_browser_log(launch: Any, saved_profiles: Path) -> None:
    root = saved_profiles / "work"
    root.mkdir(parents=True)
    saved_profiles.chmod(0o700)
    (root / "browser.log").write_text("DevTools listening on ws://127.0.0.1:3456/devtools/browser/synthetic")
    launch.update(announce="failure", exit_code=1)
    with WebRouter() as router, pytest.raises(ProviderError, match="exited") as error:
        router.open_browser("local", profile="work", persist_profile=True)
    assert "ws://" not in str(error.value)
    assert not (root / ".in-use").exists()


@pytest.mark.parametrize(
    ("owner", "browser"),
    [(None, None), (os.getpid(), 2**30), (2**30, os.getpid())],
)
def test_recovery_refuses_unknown_or_live_owners(
    launch: Any, saved_profiles: Path, owner: int | None, browser: int | None
) -> None:
    lock = saved_profiles / "work" / ".in-use"
    lock.mkdir(parents=True)
    saved_profiles.chmod(0o700)
    if owner is not None:
        (lock / "owner.json").write_text(json.dumps([owner, browser]), encoding="utf-8")
    with WebRouter() as router, pytest.raises(ConfigurationError, match="already in use"):
        router.open_browser("local", profile="work", persist_profile=True)
    assert not FakeProcess.instances
    assert lock.is_dir()


def test_launch_failure_reports_that_its_lock_could_not_be_released(
    launch: Any, saved_profiles: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    from web_router.providers import local
    from web_router.providers._local_profile import SavedProfile

    def fail_launch(*args: Any, **kwargs: Any) -> None:
        raise OSError("synthetic launch failure")

    def fail_release(profile: SavedProfile) -> None:
        raise OSError("synthetic private path")

    monkeypatch.setattr(local.subprocess, "Popen", fail_launch)
    monkeypatch.setattr(SavedProfile, "release", fail_release)
    with WebRouter() as router, pytest.raises(ProviderError, match="synthetic launch failure"):
        router.open_browser("local", profile="work", persist_profile=True)
    assert "Could not unlock" in caplog.text
    assert "synthetic private path" not in caplog.text
    assert (saved_profiles / "work" / ".in-use").is_dir()


def test_failed_unlock_raises_and_close_can_retry(
    launch: Any, saved_profiles: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from web_router.providers._local_profile import SavedProfile

    real = SavedProfile.release

    def fail_release(profile: SavedProfile) -> None:
        raise OSError("synthetic filesystem refusal")

    router = WebRouter()
    browser = router.open_browser("local", profile="work", persist_profile=True)
    monkeypatch.setattr(SavedProfile, "release", fail_release)
    with pytest.raises(ProviderError, match="Could not unlock"):
        browser.release()
    assert (saved_profiles / "work" / ".in-use" / "owner.json").is_file()
    monkeypatch.setattr(SavedProfile, "release", real)
    router.close()
    assert not (saved_profiles / "work" / ".in-use").exists()


def test_startup_error_survives_failed_cleanup(
    launch: Any, saved_profiles: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    from web_router.providers._local_profile import SavedProfile

    real = SavedProfile.release

    def refuse(profile: SavedProfile) -> None:
        raise OSError("synthetic private failure")

    launch.update(announce="failure", exit_code=1)
    router = WebRouter()
    monkeypatch.setattr(SavedProfile, "release", refuse)
    with pytest.raises(ProviderError, match="exited"):
        router.open_browser("local", profile="work", persist_profile=True)
    assert "Could not unlock" in caplog.text
    assert "synthetic private failure" not in caplog.text
    monkeypatch.setattr(SavedProfile, "release", real)
    router.close()
    assert not (saved_profiles / "work" / ".in-use").exists()
