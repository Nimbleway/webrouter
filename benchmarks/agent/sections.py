"""Sections of the agent benchmark's ``report.md`` that read one arm at a time, apart so ``report.py`` stops growing.

Each takes ``w``, the report's line writer, and the per-arm figures ``report.build`` computed. Nothing here
computes a figure from rows or estimates one.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

NOT_AVAILABLE = "n/a"


def write_answer_length(w: Callable[[str], None], arms: dict[str, dict[str, Any]], baselines: dict[str, str]) -> None:
    """Characters in each arm's final answer, beside its platform's baseline arm."""
    w("## Answer length\n")
    w(
        "Characters in the final answer of each served run. Every arm is given the same instruction -- reply with "
        "the answer alone, in one short sentence -- so a longer answer is one that kept less closely to it: an "
        "opening about the search, an explanation, a list of sources. It matters where code reads the answer, as "
        "JSON, an enum or a yes/no. It says nothing about whether the answer is right; accuracy does. The ratio is "
        "the arm's median over the median of its platform's baseline arm.\n"
    )
    w("| Arm | Median chars | p95 chars | Median vs baseline |\n|---|---|---|---|")
    for arm, a in arms.items():
        base = arms.get(baselines.get(a.get("platform"), ""), {}).get("answer_chars_p50")
        median = a.get("answer_chars_p50")
        ratio = f"{median / base:.2f}x" if median is not None and base and arm not in baselines.values() else "—"
        p95 = a.get("answer_chars_p95")
        median_text = NOT_AVAILABLE if median is None else f"{median:,.0f}"
        p95_text = NOT_AVAILABLE if p95 is None else f"{p95:,.0f}"
        w(f"| `{arm}` | {median_text} | {p95_text} | {ratio} |")
    w("")


def write_answer_key(w: Callable[[str], None], arms: dict[str, dict[str, Any]]) -> None:
    """How many answer-key pages each arm was kept from, and how many runs saw one anyway."""
    w("## Answer-key pages\n")
    w(
        "Pages that may hold this question set's own answers -- its dataset, its paper and their copies. An arm whose "
        "tools run here (`web-router:`, `direct:`) never shows them to the agent: a search drops them and a read "
        "fails, and they are counted under *withheld*. A native or `mcp:` arm's tools run on the platform, which "
        "shows the agent the page before this benchmark sees it, so those runs are counted, not filtered: read their "
        "accuracy knowing some answers may have been looked up rather than found.\n"
    )
    w("| Arm | Withheld from the agent | Runs that saw one | Of those, correct |\n|---|---|---|---|")
    for arm, a in arms.items():
        # Every arm, a zero included: an arm that never met one is part of the comparison.
        withheld, seen = a.get("withheld_total") or 0, a.get("answer_key_seen_runs") or 0
        w(f"| `{arm}` | {withheld} | {seen} | {a.get('answer_key_seen_correct') or 0} |")
    w("")
