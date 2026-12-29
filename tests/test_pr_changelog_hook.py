"""Check the pre-push hook against committed branch histories."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from scripts import check_pr_changelog


def git(*args: str) -> str:
    return subprocess.check_output(("git", *args), text=True).strip()


def commit() -> str:
    git("add", "-A")
    git("commit", "-qm", "test change")
    return git("rev-parse", "HEAD")


@pytest.fixture
def repository(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> str:
    monkeypatch.chdir(tmp_path)
    git("init", "-q", "-b", "main")
    git("config", "user.email", "test@example.com")
    git("config", "user.name", "Test")
    git("config", "commit.gpgsign", "false")
    git("config", "core.hooksPath", str(tmp_path / "no-hooks"))
    Path("CHANGELOG.md").write_text("Published entries.\n")
    Path("changelog.d").mkdir()
    Path("changelog.d/README.md").write_text("Fragment format.\n")
    base = commit()
    git("checkout", "-qb", "parent")
    return base


def configure_push(
    monkeypatch: pytest.MonkeyPatch,
    head: str,
    base: str,
    *,
    labelled: bool = False,
    existing: bool = True,
) -> None:
    def github(endpoint: str, *args: str) -> object:
        if endpoint.endswith("/git/ref/heads/parent"):
            return {"object": {"sha": base}}
        assert args[-1] == "head=fork:stack/child"
        return [
            [
                {
                    "head": {"repo": {"full_name": "fork/unrelated"}, "ref": "stack/child"},
                    "base": {"ref": "wrong", "sha": "wrong"},
                    "labels": [{"name": "skip-changelog"}],
                }
            ],
            [
                {
                    "head": {"repo": {"full_name": "fork/webrouter"}, "ref": "stack/child"},
                    "base": {"ref": "parent", "sha": "stale"},
                    "labels": [{"name": "skip-changelog"}] if labelled else [],
                }
            ]
            if existing
            else [],
        ]

    monkeypatch.setattr(check_pr_changelog, "_github", github)
    monkeypatch.setenv("PRE_COMMIT_REMOTE_URL", "git@github.com:fork/webrouter.git")
    monkeypatch.setenv("PRE_COMMIT_REMOTE_BRANCH", "refs/heads/stack/child")
    monkeypatch.setenv("PRE_COMMIT_TO_REF", head)


def test_stacked_pr_needs_its_own_fragment(
    repository: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    Path("changelog.d/parent.added.md").write_text("Parent feature.\n")
    parent = commit()
    git("checkout", "-qb", "stack/child")
    Path("child.txt").write_text("Child feature.\n")
    child = commit()
    configure_push(monkeypatch, child, parent)
    assert check_pr_changelog.main() == 1
    assert "No changelog fragment" in capsys.readouterr().err

    Path("changelog.d/child.fixed.md").write_text("Child feature.\n")
    child = commit()
    monkeypatch.setenv("PRE_COMMIT_TO_REF", child)
    Path("CHANGELOG.md").write_text("Uncommitted note.\n")
    assert check_pr_changelog.main() == 0


@pytest.mark.parametrize("rename", [False, True])
def test_forbids_direct_edit_or_rename_even_with_fragment(
    repository: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], rename: bool
) -> None:
    if rename:
        git("mv", "CHANGELOG.md", "renamed.md")
    else:
        Path("CHANGELOG.md").write_text("Direct edit.\n")
    Path("changelog.d/child.fixed.md").write_text("Child feature.\n")
    head = commit()
    configure_push(monkeypatch, head, repository)
    assert check_pr_changelog.main() == 1
    assert "CHANGELOG.md is written at release" in capsys.readouterr().err


def test_existing_release_pr_uses_label(repository: str, monkeypatch: pytest.MonkeyPatch) -> None:
    Path("CHANGELOG.md").write_text("Generated release notes.\n")
    configure_push(monkeypatch, commit(), repository, labelled=True)
    assert check_pr_changelog.main() == 0


def test_first_push_without_pr_does_not_require_a_fragment(repository: str, monkeypatch: pytest.MonkeyPatch) -> None:
    Path("child.txt").write_text("Work in progress.\n")
    configure_push(monkeypatch, commit(), repository, existing=False)
    assert check_pr_changelog.main() == 0


def test_missing_gh_warns(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> None:
    configure_push(monkeypatch, "head", "base")

    def missing(*args: str) -> str:
        raise FileNotFoundError("gh")

    monkeypatch.setattr(check_pr_changelog, "_run", missing)
    assert check_pr_changelog.main() == 0
    assert capsys.readouterr().err.splitlines() == [
        "Warning: could not check the PR diff. GitHub CI will check the changelog."
    ]


@pytest.mark.parametrize(
    "url",
    [
        "https://contributor@github.com/fork/webrouter.git",
        "ssh://git@ssh.github.com:443/fork/webrouter.git",
    ],
)
def test_alternate_github_remotes_still_check_the_diff(
    repository: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], url: str
) -> None:
    Path("child.txt").write_text("Child feature.\n")
    configure_push(monkeypatch, commit(), repository)
    monkeypatch.setenv("PRE_COMMIT_REMOTE_URL", url)
    assert check_pr_changelog.main() == 1
    error = capsys.readouterr().err
    assert "No changelog fragment" in error
    assert url not in error


def test_checks_pushed_commit_from_merge_base_when_checkout_differs(
    repository: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    git("checkout", "-qb", "stack/child")
    Path("changelog.d/child.added.md").write_text("Child feature.\n")
    pushed = commit()

    git("checkout", "-q", "parent")
    Path("CHANGELOG.md").write_text("Release notes generated on the base.\n")
    base = commit()

    configure_push(monkeypatch, pushed, base)
    assert check_pr_changelog.main() == 0


def test_diff_uses_live_base_after_merging_it(
    repository: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    git("checkout", "-qb", "stack/child")
    Path("child.txt").write_text("Child feature.\n")
    commit()
    git("checkout", "-q", "parent")
    Path("changelog.d/parent.added.md").write_text("Base feature.\n")
    base = commit()
    git("checkout", "-q", "stack/child")
    git("merge", "--no-edit", "parent")
    configure_push(monkeypatch, git("rev-parse", "HEAD"), base)
    assert check_pr_changelog.main() == 1
    assert "No changelog fragment" in capsys.readouterr().err

    Path("changelog.d/child.added.md").write_text("Child feature.\n")
    monkeypatch.setenv("PRE_COMMIT_TO_REF", commit())
    assert check_pr_changelog.main() == 0
