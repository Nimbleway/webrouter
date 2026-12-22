"""Which base the public API diff uses in CI, and when a change marked breaking skips it."""

from __future__ import annotations

import pytest

from tests.standalone.api_base import NO_COMMIT, choose, marked_breaking, pushed_from

BEFORE = "a" * 40


@pytest.mark.parametrize(
    ("text", "breaking"),
    [
        ("feat!: drop the old search signature", True),
        ("fix(search)!: require a query", True),
        ("Merge pull request #12 from fork/branch\n\nfeat!: drop a name\n", True),
        ("refactor: tidy\n\nBREAKING CHANGE: search_depth is gone\n", True),
        ("feat: add a backend", False),
        ("docs: explain what !: means in a title", False),
        ("feat!:no space after the colon", False),
        ("Feat!: capitalised type", False),
        ("feat: add a backend\n\nBREAKING CHANGE: search_depth is gone\nCo-Authored-By: A <a@example.com>\n", True),
        ("docs: explain the marker\n\nfix!: a line in the body\n\nmore text\n", False),
        ("docs: explain the footer\n\nBREAKING CHANGE: starts a body line\n\nmore prose\n", False),
        ("Merge pull request #12 from x/y\n\nfeat: add a backend\n\nfix!: quoted in the body\n", False),
    ],
)
def test_only_a_conventional_breaking_marker_counts(text: str, breaking: bool) -> None:
    assert marked_breaking(text) is breaking


@pytest.mark.parametrize(
    ("event", "title", "before", "messages", "base"),
    [
        ("pull_request", "feat: add a backend", BEFORE, [], "HEAD^1"),
        ("pull_request", "fix!: remove a name", BEFORE, [], ""),
        ("pull_request", "docs: what !: means", BEFORE, [], "HEAD^1"),
        ("push", "", BEFORE, ["feat: add a backend (#12)\n"], BEFORE),
        ("push", "", BEFORE, ["feat!: remove a name (#12)\n"], ""),
        (
            "push",
            "",
            BEFORE,
            ["feat: add a backend (#13)\n", "Merge pull request #12 from x/y\n\nfix(api)!: remove a name\n"],
            "",
        ),
        ("push", "", NO_COMMIT, [], ""),
        ("workflow_dispatch", "", "", [], ""),
    ],
)
def test_the_base_follows_the_same_rule_on_pull_requests_and_pushes(
    event: str, title: str, before: str, messages: list[str], base: str
) -> None:
    assert choose(event, title, before, messages)[0] == base


@pytest.mark.parametrize(
    ("before", "known", "expected"),
    [(BEFORE, True, BEFORE), (BEFORE, False, "HEAD^1"), (NO_COMMIT, False, ""), ("", False, "")],
)
def test_a_force_pushed_branch_is_diffed_from_its_last_commit(before: str, known: bool, expected: str) -> None:
    assert pushed_from(before, known) == expected
