"""Shared PR changelog policy for CI and the local pre-push hook."""

from __future__ import annotations

import argparse
import json
from pathlib import Path, PurePosixPath

from scripts.changelog import NAME

GUIDANCE = "Add a fragment in changelog.d/ or use skip-changelog when the PR qualifies."
CHANGELOG_EDIT = f"CHANGELOG.md is written at release. Undo your edit. {GUIDANCE}"
GITHUB_ADDED = {"added": "A", "renamed": "R", "copied": "C"}
MISSING_FRAGMENT = f"No changelog fragment in the PR diff. {GUIDANCE}"


def check_changes(changes: list[tuple[str, list[str]]]) -> list[str]:
    """Return qualifying fragments or raise a policy violation."""
    if any("CHANGELOG.md" in paths for _, paths in changes):
        raise ValueError(CHANGELOG_EDIT)
    fragments = []
    for status, paths in changes:
        path = PurePosixPath(paths[-1])
        if status in {"A", "R", "C"} and path.parent == PurePosixPath("changelog.d") and NAME.fullmatch(path.name):
            fragments.append(str(path))
    if not fragments:
        raise ValueError(MISSING_FRAGMENT)
    return fragments


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("files", type=Path)
    parser.add_argument("expected_count", type=int)
    args = parser.parse_args()
    rows = [json.loads(line) for line in args.files.read_text(encoding="utf-8").splitlines() if line]
    if len(rows) != args.expected_count:
        parser.exit(1, "::error::Incomplete PR file list; cannot verify changelog changes.\n")
    changes = [
        (
            GITHUB_ADDED.get(row["status"], row["status"]),
            [path for path in (row.get("previous_filename"), row["filename"]) if path],
        )
        for row in rows
    ]
    try:
        fragments = check_changes(changes)
    except ValueError as error:
        parser.exit(1, f"::error::{error}\n")
    print("Fragments:", ", ".join(fragments))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
