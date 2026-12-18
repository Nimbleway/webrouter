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
        if endpoint.endswith("/git/ref/heads/main"):
            return {"object": {"sha": base}}
        assert args[-1] == "head=fork:stack/child"
        return [
            [
                {
                    "head": {"repo": {"full_name": "fork/unrelated"}, "ref": "stack/child"},
                    "base": {"sha": "wrong"},
                    "labels": [{"name": "skip-changelog"}],
                }
            ],
            [
                {
                    "head": {"repo": {"full_name": "fork/webrouter"}, "ref": "stack/child"},
                    "base": {"sha": base},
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
    monkeypatch.delenv("WEBROUTER_SKIP_CHANGELOG", raising=False)
    monkeypatch.delenv("WEBROUTER_PR_BASE", raising=False)


def test_stacked_pr_needs_its_own_fragment(
    repository: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    Path("changelog.d/parent.added.md").write_text("Parent feature.\n")
    parent = commit()
    git("checkout", "-qb", "stack/child")
    Path("child.txt").write_text("Child feature.\n")
    child = commit()
    configure_push(monkeypatch, child, parent)
    monkeypatch.setenv("WEBROUTER_PR_BASE", repository)
    assert check_pr_changelog.main() == 1
    assert "No new changelog fragment" in capsys.readouterr().err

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
    monkeypatch.setenv("WEBROUTER_SKIP_CHANGELOG", "1")
    assert check_pr_changelog.main() == 1
    assert "CHANGELOG.md is written at release" in capsys.readouterr().err


def test_existing_release_pr_uses_label(repository: str, monkeypatch: pytest.MonkeyPatch) -> None:
    Path("CHANGELOG.md").write_text("Generated release notes.\n")
    configure_push(monkeypatch, commit(), repository, labelled=True)
    assert check_pr_changelog.main() == 0


def test_first_push_defaults_to_main_and_can_name_the_stack_base(
    repository: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    Path("changelog.d/parent.added.md").write_text("Parent feature.\n")
    commit()
    git("checkout", "-qb", "stack/child")
    Path("child.txt").write_text("Child feature.\n")
    configure_push(monkeypatch, commit(), repository, existing=False)
    assert check_pr_changelog.main() == 0

    monkeypatch.setenv("WEBROUTER_PR_BASE", "parent")
    assert check_pr_changelog.main() == 1
    assert "No new changelog fragment" in capsys.readouterr().err

    monkeypatch.setenv("WEBROUTER_SKIP_CHANGELOG", "1")
    assert check_pr_changelog.main() == 0


def test_modified_fragment_does_not_count(
    repository: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    fragment = Path("changelog.d/parent.added.md")
    fragment.write_text("Parent feature.\n")
    parent = commit()
    fragment.write_text("Changed parent entry.\n")
    configure_push(monkeypatch, commit(), parent)
    assert check_pr_changelog.main() == 1
    assert "No new changelog fragment" in capsys.readouterr().err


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
    assert "No new changelog fragment" in error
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


def test_invalid_fragment_name_does_not_count(
    repository: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    Path("changelog.d/Child.added.md").write_text("Child feature.\n")
    configure_push(monkeypatch, commit(), repository)
    assert check_pr_changelog.main() == 1
    assert "No new changelog fragment" in capsys.readouterr().err


def test_shallow_clone_reports_how_to_recover(
    repository: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    Path("changelog.d/child.added.md").write_text("Child feature.\n")
    pushed = commit()
    shallow = tmp_path / "shallow"
    git("clone", "-q", "--depth", "1", tmp_path.as_uri(), str(shallow))
    monkeypatch.chdir(shallow)
    git("fetch", "-q", "--depth", "1", "origin", repository)

    configure_push(monkeypatch, pushed, repository)
    assert check_pr_changelog.main() == 1
    assert "git fetch --unshallow" in capsys.readouterr().err

    git("fetch", "-q", "--unshallow", "origin")
    assert check_pr_changelog.main() == 0
