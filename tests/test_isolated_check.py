"""The limits of one isolated check, asked directly: its time, its place, and the interpreter's exit. Offline."""

from __future__ import annotations

import subprocess
import sys
import threading
import time

import pytest

from web_router import DeadlineExceededError, GovernanceUnavailable
from web_router.providers._deadline import call_deadline
from web_router.routing import Attempt, isolated, isolated_check
from web_router.types import SearchRequest

ATTEMPT = Attempt(tool="search", provider="exa", request=SearchRequest(query="q"))


def test_the_calls_deadline_shortens_the_wait() -> None:
    started = time.monotonic()
    with call_deadline(0.05), pytest.raises(DeadlineExceededError, match="the isolated check on search:exa"):
        isolated(lambda attempt: time.sleep(1.5) or True)(ATTEMPT)
    assert time.monotonic() - started < 1.0, "well before the check's own two seconds"


def test_a_longer_deadline_does_not_lengthen_the_wait(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(isolated_check, "CHECK_TIMEOUT_S", 0.05)
    with call_deadline(30), pytest.raises(GovernanceUnavailable, match=r"within 0\.05 seconds"):
        isolated(lambda attempt: time.sleep(1) or True)(ATTEMPT)


def test_an_answer_that_is_there_but_late_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    late = [0.0]

    def answers_late(attempt: Attempt) -> bool:
        late[0] = 10  # seconds, on the check's clock only: the answer is there before the wait gives up
        return True

    monkeypatch.setattr(isolated_check, "monotonic", lambda: time.monotonic() + late[0])
    with pytest.raises(GovernanceUnavailable, match="within 2 seconds"):
        isolated(answers_late)(ATTEMPT)


def test_the_time_a_copy_takes_comes_out_of_a_checks_time(monkeypatch: pytest.MonkeyPatch) -> None:
    copying = [0.0]

    class SlowToCopy(SearchRequest):
        def __deepcopy__(self, memo: object = None) -> SlowToCopy:
            copying[0] += 10  # seconds, on the check's clock only
            return self

    async def quick(attempt: Attempt) -> bool:
        return True

    monkeypatch.setattr(isolated_check, "monotonic", lambda: time.monotonic() + copying[0])
    attempt = Attempt(tool="search", provider="exa", request=SlowToCopy(query="q"))
    with pytest.raises(GovernanceUnavailable):  # its two seconds went on the copy
        isolated(lambda attempt: time.sleep(0.2) or True)(attempt)
    with pytest.raises(TimeoutError):  # and an async check is cancelled at the same moment
        isolated_check._started(quick, attempt, isolated_check.monotonic() + 2, RuntimeError).result(5)


def test_a_check_that_could_not_start_gives_its_place_back(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(isolated_check, "_PLACES", threading.BoundedSemaphore(1))
    uncopied = SearchRequest(query="q", provider_options={"lock": threading.Lock()})
    with pytest.raises(TypeError):
        isolated(lambda attempt: True)(Attempt(tool="search", provider="exa", request=uncopied))
    assert isolated(lambda attempt: True)(ATTEMPT) is True


def test_a_hung_check_does_not_hold_up_the_interpreters_exit() -> None:
    script = """
import threading
from web_router import DeadlineExceededError
from web_router.providers._deadline import call_deadline
from web_router.routing import Attempt, isolated
from web_router.types import SearchRequest
with call_deadline(0.05):
    try:
        isolated(lambda attempt: threading.Event().wait())(
            Attempt(tool="search", provider="exa", request=SearchRequest(query="q")))
    except DeadlineExceededError:
        print("stopped", threading.active_count())
"""
    ended = subprocess.run([sys.executable, "-c", script], capture_output=True, text=True, timeout=60, check=True)
    assert ended.stdout.split() == ["stopped", "2"], "the check was still running when the interpreter exited"
