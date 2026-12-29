"""A Gateway release: its check fails when cosign accepts a changed file, and each release refuses a wrong tag."""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"


@pytest.mark.parametrize(
    ("accepts", "says", "error"),
    [
        ("*", "", "did not refuse a changed"),
        ("*/dist/*", "unknown flag", "It said: unknown flag"),
        ("*/sdist", "digests do not match", ""),
    ],
    ids=["any-file", "broken-command", "one-file-only"],
)
def test_the_check_fails_when_cosign_is_wrong(tmp_path: Path, accepts: str, says: str, error: str) -> None:
    (tmp_path / "dist").mkdir()
    for name in ("sdist", "wheel"):
        (tmp_path / "dist" / name).write_text("built")
    cosign = tmp_path / "cosign"
    cosign.write_text(f'#!/bin/bash\ncase "${{@: -1}}" in {accepts}) exit 0 ;; esac\necho "{says}"\nexit 1\n')
    cosign.chmod(0o755)
    run = subprocess.run(
        [str(SCRIPTS / "verify_gateway_release.sh"), str(tmp_path / "dist"), "bundle", "--key", "key"],
        env={**os.environ, "PATH": f"{tmp_path}{os.pathsep}{os.environ['PATH']}"},
        capture_output=True,
        text=True,
        check=False,
    )
    assert run.returncode == 1
    assert error in run.stdout


def test_a_library_release_refuses_a_gateway_tag() -> None:
    run = subprocess.run(
        [str(SCRIPTS / "check_release_tag.sh"), "gateway-v0.1.0", "release.yml"],
        env={**os.environ, "RUN_REF": "refs/tags/gateway-v0.1.0"},
        capture_output=True,
        text=True,
        check=False,
    )
    assert run.returncode == 1
    assert "is not a release tag" in run.stdout


def test_a_gateway_release_refuses_a_development_version() -> None:
    run = subprocess.run(
        [str(SCRIPTS / "check_release_tag.sh"), "gateway-v0.1.0.dev0", "gateway-release.yml", "gateway-v"],
        env={**os.environ, "RUN_REF": "refs/tags/gateway-v0.1.0.dev0"},
        capture_output=True,
        text=True,
        check=False,
    )
    assert run.returncode == 1
    assert "is not a release tag (gateway-vX.Y.Z)" in run.stdout
