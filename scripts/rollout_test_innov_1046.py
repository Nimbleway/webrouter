"""Throwaway file for the INNOV-1046 rollout test. Never merged."""

from __future__ import annotations


def is_reviewed(status: str, review_complete: bool, commit_sha: str, head: str) -> bool:
    """Return True when a review session is complete for the given head commit."""
    return status == "completed" and review_complete and commit_sha == head


if __name__ == "__main__":
    print(is_reviewed("completed", True, "abc", "abc"))


def describe(reviewed: bool) -> str:
    """Return a short label for the review state."""
    return "reviewed" if reviewed else "pending"


# push test after PR 503, 16:10


def rollout_test_total(values: list[int]) -> int:
    """Return the sum of the positive values. Throwaway code for the rollout test."""
    return sum(value for value in values if value > 0)
