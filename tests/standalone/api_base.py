"""The commit ``griffe check`` diffs the public API against in CI, or nothing when the change is marked breaking.

A change is marked breaking the Conventional Commits way: a header with ``!`` before the colon (``feat!:``,
``fix(search)!:``) or a ``BREAKING CHANGE:`` footer. A pull request is judged by its title and diffed against
its merge commit's first parent; a push is judged by every commit message it brings (a squash merge carries
the title as its subject, a merge commit as its body) and diffed against the branch before it. So a break
accepted on the pull request is accepted again on the push to main that lands it.
"""

from __future__ import annotations

import os
import re
import subprocess
import sys

HEADER = re.compile(r"[a-z]+(?:\([^)\n]*\))?!: ")
FOOTER = re.compile(r"^BREAKING[ -]CHANGE: ", re.MULTILINE)
NO_COMMIT = "0" * 40


def marked_breaking(message: str) -> bool:
    """One title or commit message: its header has ``!`` before the colon, or its last paragraph has the footer."""
    header, _, body = message.strip().partition("\n")
    if header.startswith("Merge pull request "):  # a merge commit's body opens with the pull request title
        header, _, body = body.strip().partition("\n")
    return bool(HEADER.match(header) or FOOTER.search(body.strip().rpartition("\n\n")[2]))


def pushed_from(before: str, known: bool) -> str:
    """The commit a push is diffed from: the branch before it, or the last commit's parent when a force push left
    that tip out of the checkout."""
    if not before or before == NO_COMMIT:
        return ""
    return before if known else "HEAD^1"


def choose(event: str, title: str, before: str, messages: list[str]) -> tuple[str, str]:
    """``(base, why)``: the base to diff against, empty when the diff is skipped, and the reason."""
    if event == "pull_request":
        if marked_breaking(title):
            return "", "the pull request title marks a breaking change"
        return "HEAD^1", "the base the pull request merges into"
    if event == "push" and before and before != NO_COMMIT:
        if any(marked_breaking(message) for message in messages):
            return "", "a pushed commit marks a breaking change"
        return before, "the branch before this push"
    return "", f"no base to diff against on a {event or 'manual'} run"


def _git(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["git", *args], capture_output=True, text=True)


def main() -> int:
    event, before = os.environ.get("EVENT", ""), os.environ.get("BEFORE", "")
    messages: list[str] = []
    if event == "push":
        before = pushed_from(before, bool(before) and _git("cat-file", "-e", f"{before}^{{commit}}").returncode == 0)
        log = _git("log", "-z", "--format=%B", f"{before}..HEAD").stdout if before else ""
        messages = [message for message in log.split("\0") if message.strip()]
    base, why = choose(event, os.environ.get("TITLE", ""), before, messages)
    print(f"public API diff: {'against ' + base if base else 'skipped'} ({why})", file=sys.stderr)
    print(base)
    return 0


if __name__ == "__main__":
    sys.exit(main())
