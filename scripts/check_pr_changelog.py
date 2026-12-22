"""Check the proposed GitHub PR diff before pushing a WebRouter branch."""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from urllib.parse import quote

from scripts.pr_changelog_policy import check_changes

REPO = "Nimbleway/webrouter"
REPO_URL = f"https://github.com/{REPO}.git"
BRANCH_PREFIX = "refs/heads/"
GITHUB_REMOTE = re.compile(
    r"(?:https://(?:[^/@\s]+@)?github\.com(?::443)?/"
    r"|ssh://git@(?:github\.com(?::22)?|ssh\.github\.com:443)/|git@github\.com:)"
    r"([a-z0-9_.-]+/[a-z0-9_.-]+?)(?:\.git)?/?",
    re.IGNORECASE,
)


def _run(*args: str) -> str:
    return subprocess.check_output(args, text=True, encoding="utf-8", errors="surrogateescape", stderr=subprocess.PIPE)


def _github(endpoint: str, *args: str) -> object:
    return json.loads(_run("gh", "api", "--hostname", "github.com", "--method", "GET", endpoint, *args))


def _base_for_push(repository: str, branch: str) -> str | None:
    """Return the current base tip for a single open, unlabelled PR."""
    owner = repository.split("/", 1)[0]
    pages = _github(
        f"repos/{REPO}/pulls",
        "--paginate",
        "--slurp",
        "-f",
        "state=open",
        "-f",
        f"head={owner}:{branch}",
    )
    assert isinstance(pages, list)
    matches = [
        pr
        for page in pages
        for pr in page
        if pr["head"]["repo"]
        and pr["head"]["repo"]["full_name"].casefold() == repository.casefold()
        and pr["head"]["ref"] == branch
    ]
    if not matches:
        return None
    if len(matches) > 1:
        raise ValueError("More than one open PR uses this branch.")
    pr = matches[0]
    if any(label["name"].casefold() == "skip-changelog" for label in pr["labels"]):
        return None
    ref = quote(pr["base"]["ref"], safe="/")
    base = _github(f"repos/{REPO}/git/ref/heads/{ref}")
    if not isinstance(base, dict):
        raise ValueError("Could not read the base branch tip.")
    sha: str = base["object"]["sha"]
    return sha


def _changed_paths(base: str, head: str) -> list[tuple[str, list[str]]]:
    """Read the three-dot diff, including both paths for renames and copies."""
    exists = subprocess.run(("git", "cat-file", "-e", f"{base}^{{commit}}"), capture_output=True, check=False)
    if exists.returncode:
        _run("git", "fetch", "--no-tags", "--no-write-fetch-head", REPO_URL, base)
    try:
        merge_base = _run("git", "merge-base", base, head).strip()
    except subprocess.CalledProcessError as error:
        message = "No merge base found for the PR diff."
        if _run("git", "rev-parse", "--is-shallow-repository").strip() == "true":
            message += " Fetch more history (for example, git fetch --unshallow) and retry."
        raise ValueError(message) from error
    fields = iter(
        _run("git", "diff", "--name-status", "-z", "--find-renames", "--find-copies", merge_base, head, "--")
        .removesuffix("\0")
        .split("\0")
    )
    changes = []
    for field in fields:
        if field:
            status = field[0]
            paths = [next(fields)]
            if status in {"R", "C"}:
                paths.append(next(fields))
            changes.append((status, paths))
    return changes


def main() -> int:
    env = os.environ
    remote = GITHUB_REMOTE.fullmatch(env.get("PRE_COMMIT_REMOTE_URL", ""))
    ref = env.get("PRE_COMMIT_REMOTE_BRANCH", "")
    if remote is None or not ref.startswith(BRANCH_PREFIX):
        return 0
    try:
        base = _base_for_push(remote[1], ref.removeprefix(BRANCH_PREFIX))
        if base is None:
            return 0
        head = (
            env.get("PRE_COMMIT_TO_REF")
            or _run("git", "rev-parse", "--verify", "--end-of-options", env["PRE_COMMIT_LOCAL_BRANCH"]).strip()
        )
        changes = _changed_paths(base, head)
    except (OSError, subprocess.CalledProcessError, ValueError, KeyError, TypeError, AssertionError):
        print("Warning: could not check the PR diff. GitHub CI will check the changelog.", file=sys.stderr)
        return 0
    try:
        check_changes(changes)
    except ValueError as error:
        print(error, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
