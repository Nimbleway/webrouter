"""Throwaway file for the INNOV-1008 review trigger test. Never merged."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class ReviewRun:
    """One review of a pull request commit."""

    commit_sha: str
    started_at: float
    status: str
    skipped: bool = False


def runs_for(runs: list[ReviewRun], commit_sha: str) -> list[ReviewRun]:
    """Return the runs for one commit, oldest first."""
    return sorted((run for run in runs if run.commit_sha == commit_sha), key=lambda run: run.started_at)


def is_reviewed(runs: list[ReviewRun], commit_sha: str) -> bool:
    """Return True when the latest run for the commit completed and was not skipped."""
    matching = runs_for(runs, commit_sha)
    return bool(matching) and matching[-1].status == "completed" and not matching[-1].skipped
