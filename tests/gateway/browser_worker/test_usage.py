"""What a worker says its container used."""

from __future__ import annotations

from pathlib import Path

import pytest

from web_router_gateway.browser_worker import usage


def test_a_container_reports_its_most_memory_and_its_processor_time(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(usage, "CGROUP", tmp_path)
    assert usage.used() == "what it used is not known"
    (tmp_path / "memory.peak").write_text("524288000\n")
    (tmp_path / "cpu.stat").write_text("nr_periods 0\nusage_usec 2500000\nuser_usec 1\n")
    assert usage.used() == "this container used at most 500 MiB of memory and 2.5 s of processor time"
