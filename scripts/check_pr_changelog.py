"""Check the proposed GitHub PR diff before pushing a WebRouter branch."""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from collections.abc import Mapping

REPO = "Nimbleway/webrouter"
REPO_URL = f"https://github.com/{REPO}.git"
BRANCH_PREFIX = "refs/heads/"
FRAGMENT = re.compile(r"changelog\.d/[a-z0-9][a-z0-9_-]*\.[a-z]+\.md")
GITHUB_REMOTE = re.compile(
    r"(?:https://(?:[^/@\s]+@)?github\.com(?::443)?/"
    r"|ssh://git@(?:github\.com(?::22)?|ssh\.github\.com:443)/|git@github\.com:)"
    r"([a-z0-9_.-]+/[a-z0-9_.-]+?)(?:\.git)?/?",
    re.IGNORECASE,
)
GUIDANCE = "Add a fragment in changelog.d/ or use skip-changelog when the PR qualifies."


def _run(*args: str) -> str:
    return subprocess.check_output(args, text=True, encoding="utf-8", errors="surrogateescape")


def _github(endpoint: str, *args: str) -> object:
    return json.loads(_run("gh", "api", "--hostname", "github.com", "--method", "GET", endpoint, *args))


def _base_for_push(repository: str, branch: str, env: Mapping[str, str]) -> str | None:
    """Return the PR base, or None when the PR qualifies for the label exception."""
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
    if len(matches) > 1:
        raise ValueError("Multiple open PRs use this branch. Push from a branch with one PR base.")
    if matches:
        pr = matches[0]
        if any(label["name"].casefold() == "skip-changelog" for label in pr["labels"]):
            return None
        base: str = pr["base"]["sha"]
        return base
    if env.get("WEBROUTER_SKIP_CHANGELOG") == "1":
        return None
    if base_ref := env.get("WEBROUTER_PR_BASE"):
        return _run("git", "rev-parse", "--verify", "--end-of-options", f"{base_ref}^{{commit}}").strip()
    main = _github(f"repos/{REPO}/git/ref/heads/main")
    assert isinstance(main, dict)
    main_sha: str = main["object"]["sha"]
    return main_sha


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


def _check_diff(base: str, head: str) -> None:
    changes = _changed_paths(base, head)
    if any("CHANGELOG.md" in paths for _, paths in changes):
        raise ValueError(f"CHANGELOG.md is written at release. Undo your edit. {GUIDANCE}")
    if not any(status in {"A", "R", "C"} and FRAGMENT.fullmatch(paths[-1]) for status, paths in changes):
        raise ValueError(f"No new changelog fragment in the PR diff. {GUIDANCE}")


def main() -> int:
    env = os.environ
    remote = GITHUB_REMOTE.fullmatch(env.get("PRE_COMMIT_REMOTE_URL", ""))
    ref = env.get("PRE_COMMIT_REMOTE_BRANCH", "")
    if remote is None or not ref.startswith(BRANCH_PREFIX):
        return 0
    try:
        if base := _base_for_push(remote[1], ref.removeprefix(BRANCH_PREFIX), env):
            head = env.get("PRE_COMMIT_TO_REF")
            if not head:
                head = _run("git", "rev-parse", "--verify", "--end-of-options", env["PRE_COMMIT_LOCAL_BRANCH"]).strip()
            _check_diff(base, head)
    except (OSError, subprocess.CalledProcessError):
        print("Could not check the PR diff. Verify GitHub CLI access and fetch the intended base.", file=sys.stderr)
        return 1
    except ValueError as error:
        print(error, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
