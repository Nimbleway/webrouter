"""Saved profile cleanup errors remain visible and can be retried."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from tests.providers import local_browser_helpers
from web_router import WebRouter
from web_router.exceptions import ProviderError

launch = local_browser_helpers.launch
saved_profiles = local_browser_helpers.saved_profiles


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


@pytest.mark.parametrize("cleanup_fails", [False, True])
def test_initial_owner_write_failure_releases_unlaunched_claim(
    saved_profiles: Path, monkeypatch: pytest.MonkeyPatch, cleanup_fails: bool
) -> None:
    from web_router.constants_local import MSG_LOCAL_PROFILE_OWNER
    from web_router.exceptions import ConfigurationError
    from web_router.providers._local_profile import SavedProfile

    with monkeypatch.context() as patch:

        def refuse(source: Path, target: Path) -> None:
            raise PermissionError("synthetic owner write refusal")

        patch.setattr(Path, "replace", refuse)
        if cleanup_fails:
            patch.setattr(Path, "rename", refuse)
        with pytest.raises(ConfigurationError, match=MSG_LOCAL_PROFILE_OWNER):
            SavedProfile("work")
    lock = saved_profiles / "work" / ".in-use"
    if cleanup_fails:
        assert lock.is_dir()
        return
    assert not lock.exists()
    profile = SavedProfile("work")
    profile.release()
