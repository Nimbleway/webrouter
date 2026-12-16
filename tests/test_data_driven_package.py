"""The data-driven router's release as its own distribution, ``webrouter-ddrm``: versioned, owned and tagged apart."""

from __future__ import annotations

import json
import os
import re
import subprocess
import tomllib
from collections.abc import Iterator
from importlib import metadata, resources
from pathlib import Path

import pytest
from packaging.requirements import Requirement

from web_router.constants_data_driven import DATA_DRIVEN_MANIFEST_FILE
from web_router.exceptions import ConfigurationError
from web_router.routing.data_driven import table as table_module
from web_router.routing.data_driven.table import shipped_table

ROOT = Path(__file__).resolve().parent.parent
MAINTAINERS = {"@ilchemla", "@yogev-nimble"}
ROUTER_OWNERS = {"@ella-sheer", "@yuvalbrt", "@michael-levinger", "@koreng-nimble", "@eytans-nimble"}


@pytest.fixture
def fresh_table() -> Iterator[None]:
    shipped_table.cache_clear()
    yield
    shipped_table.cache_clear()


def test_the_router_runs_the_installed_package_s_release(fresh_table: None) -> None:
    manifest = json.loads(resources.files("webrouter_ddrm").joinpath("data", DATA_DRIVEN_MANIFEST_FILE).read_bytes())
    assert shipped_table().version == manifest["version"] == metadata.version("webrouter-ddrm")
    assert not resources.files("web_router").joinpath("data", "data_driven", DATA_DRIVEN_MANIFEST_FILE).is_file()


def test_an_install_without_the_package_says_so(fresh_table: None, monkeypatch: pytest.MonkeyPatch) -> None:
    def missing(package: str) -> Path:
        raise ModuleNotFoundError(f"No module named {package!r}")

    monkeypatch.setattr(table_module.resources, "files", missing)
    with pytest.raises(ConfigurationError, match=r"could not be read .*router=None runs without it"):
        shipped_table()


def test_webrouter_takes_later_releases_of_the_package_but_not_the_next_major() -> None:
    project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    (wanted,) = [r for r in map(Requirement, project["dependencies"]) if r.name == "webrouter-ddrm"]
    assert metadata.version("webrouter-ddrm") in wanted.specifier
    assert "0.99.0" in wanted.specifier
    assert "1.0.0" not in wanted.specifier


def _owners(path: str) -> set[str]:
    """CODEOWNERS' answer for ``path``: the last pattern that matches, for the pattern forms the file uses."""
    found: set[str] = set()
    for line in (ROOT / ".github/CODEOWNERS").read_text(encoding="utf-8").splitlines():
        if not line.strip() or line.startswith("#"):
            continue
        pattern, *owners = line.split()
        regex = re.escape(pattern.lstrip("/")).replace(r"\*", "[^/]*")
        if pattern == "*" or re.fullmatch(regex + (".*" if pattern.endswith("/") else ""), path):
            found = set(owners)
    return found


def test_the_router_s_owners_review_every_file_of_the_router_and_the_maintainers_the_rest() -> None:
    files = subprocess.run(["git", "ls-files"], cwd=ROOT, capture_output=True, text=True)
    if files.returncode:
        pytest.skip("Needs a git checkout")
    for path in files.stdout.splitlines():
        ours = path.startswith("packages/webrouter-ddrm/") or re.search(r"data[_-]driven|scripts/ddrm_", path)
        shared = path == "docs/smart-routing.mdx"
        want = ROUTER_OWNERS if ours else MAINTAINERS | ROUTER_OWNERS if shared else MAINTAINERS
        assert _owners(path) == want, path


@pytest.mark.parametrize(
    ("tag", "prefix", "passes"),
    [
        ("ddrm-v0.2.1", "ddrm-", True),
        ("v0.2.1", "", True),
        ("v0.2.1", "ddrm-", False),
        ("ddrm-v0.2.1", "", False),
        ("ddrm-v0.2", "ddrm-", False),
    ],
)
def test_each_release_takes_only_its_own_tags(tmp_path: Path, tag: str, prefix: str, passes: bool) -> None:
    def git(*args: str) -> str:
        command = ["git", "-c", "user.name=Test", "-c", "user.email=test@example.com", "-c", "tag.gpgsign=false", *args]
        return subprocess.run(command, cwd=tmp_path, check=True, capture_output=True, text=True).stdout.strip()

    git("init", "-q")
    git("-c", "commit.gpgsign=false", "commit", "-q", "--allow-empty", "-m", "release")
    head = git("rev-parse", "HEAD")
    git("update-ref", "refs/remotes/origin/main", head)
    git("tag", tag)
    checked = subprocess.run(
        ["bash", str(ROOT / "scripts/check_release_tag.sh"), tag, "release.yml", prefix],
        cwd=tmp_path,
        env={**os.environ, "RUN_REF": f"refs/tags/{tag}", "GITHUB_SHA": head},
        capture_output=True,
        text=True,
    )
    assert (checked.returncode == 0) is passes, checked.stdout + checked.stderr
