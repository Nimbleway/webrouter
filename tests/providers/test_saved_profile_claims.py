"""A stale saved profile can be reclaimed by only one process."""

from __future__ import annotations

import os
import subprocess
import sys
import textwrap
from contextlib import ExitStack
from pathlib import Path

from tests.providers import local_browser_helpers
from tests.providers.local_browser_helpers import eventually

saved_profiles = local_browser_helpers.saved_profiles

_CONTENDER = textwrap.dedent("""
    import sys
    import time
    from pathlib import Path

    from web_router.exceptions import ConfigurationError
    from web_router.providers._local_profile import SavedProfile

    ready, go = (Path(value) for value in sys.argv[1:])
    previous_processes_exited = SavedProfile._previous_processes_exited

    def pause_after_check(self):
        result = previous_processes_exited(self)
        if result:
            ready.touch()
            deadline = time.monotonic() + 15
            while not go.exists() and time.monotonic() < deadline:
                time.sleep(0.01)
            if not go.exists():
                raise RuntimeError("recovery contender was not released")
        return result

    SavedProfile._previous_processes_exited = pause_after_check
    ready.with_suffix('.launched').touch()
    try:
        profile = SavedProfile("work")
    except ConfigurationError:
        raise SystemExit(42) from None
    profile.track_browser(2147483647)
    deadline = time.monotonic() + 15
    while not go.with_suffix(".released").exists() and time.monotonic() < deadline:
        time.sleep(0.01)
    profile.release()
""")


def _contender(ready: Path, proceed: Path) -> subprocess.Popen[bytes]:
    source = str(Path(__file__).resolve().parents[2] / "src")
    return subprocess.Popen(
        [sys.executable, "-c", _CONTENDER, str(ready), str(proceed)],
        env={**os.environ, "PYTHONPATH": source},
        stdout=subprocess.DEVNULL,
    )


def _stop_process(process: subprocess.Popen[bytes]) -> None:
    if process.poll() is None:
        process.kill()
    process.wait()


def test_simultaneous_recovery_keeps_the_new_claim(saved_profiles: Path, tmp_path: Path) -> None:
    lock = saved_profiles / "work" / ".in-use"
    lock.mkdir(parents=True)
    saved_profiles.chmod(0o700)
    (lock / "owner.json").write_text("[2147483646, 2147483647]", encoding="utf-8")
    first_ready, second_ready = tmp_path / "first", tmp_path / "second"
    proceed = tmp_path / "proceed"

    with ExitStack() as cleanup:
        first = _contender(first_ready, proceed)
        cleanup.callback(_stop_process, first)
        assert eventually(first_ready.exists, within=10)
        second = _contender(second_ready, proceed)
        cleanup.callback(_stop_process, second)
        assert eventually(second_ready.with_suffix(".launched").exists, within=10)
        assert not eventually(second_ready.exists, within=1)
        proceed.touch()
        assert second.wait(timeout=10) == 42
        assert lock.is_dir()
        proceed.with_suffix(".released").touch()
        assert first.wait(timeout=10) == 0
    assert not lock.exists()


def test_dead_owner_with_live_browser_explains_safe_recovery(saved_profiles: Path) -> None:
    import json

    import pytest

    from web_router.exceptions import ConfigurationError
    from web_router.providers._local_profile import SavedProfile

    lock = saved_profiles / "work" / ".in-use"
    lock.mkdir(parents=True)
    saved_profiles.chmod(0o700)
    process = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
    try:
        (lock / "owner.json").write_text(json.dumps([2147483647, process.pid]), encoding="utf-8")
        with pytest.raises(ConfigurationError, match="task manager") as error:
            SavedProfile("work")
        assert "confirming it has stopped" in str(error.value)
        assert process.poll() is None
        assert lock.is_dir()
    finally:
        _stop_process(process)


def test_claim_before_launch_is_recovered_after_owner_exits(saved_profiles: Path) -> None:
    from web_router.providers._local_profile import SavedProfile

    source = str(Path(__file__).resolve().parents[2] / "src")
    program = (
        "import os; from web_router.providers._local_profile import SavedProfile; SavedProfile('work'); os._exit(0)"
    )
    subprocess.run([sys.executable, "-c", program], env={**os.environ, "PYTHONPATH": source}, check=True)
    profile = SavedProfile("work")
    profile.release()
    assert not (saved_profiles / "work" / ".in-use").exists()


def test_release_retries_only_its_renamed_claim(saved_profiles: Path, monkeypatch) -> None:
    import pytest

    from web_router.providers import _local_profile as profiles

    first = profiles.SavedProfile("work")
    with monkeypatch.context() as patch:

        def refuse(path):
            raise PermissionError("synthetic cleanup failure")

        patch.setattr(profiles.shutil, "rmtree", refuse)
        with pytest.raises(PermissionError):
            first.release()
    second = profiles.SavedProfile("work")
    endpoint = second.path / "DevToolsActivePort"
    endpoint.parent.mkdir(exist_ok=True)
    endpoint.write_text("synthetic new endpoint")
    first.release()
    assert endpoint.exists()
    assert second.lock.is_dir()
    second.release()
