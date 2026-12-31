"""The README's agent logos open the matching tab of the onboarding page, and its own images exist.

Mintlify picks a tab from the URL hash, so a renamed tab ``id`` sends README readers, and every
PyPI page already published, to the first agent instead of theirs, with no error anywhere.
"""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
README = (ROOT / "README.md").read_text(encoding="utf-8")
# Ids that published PyPI pages link to. Add to this set, never remove from it.
PUBLISHED_IDS = {"claude-code", "codex", "cursor", "opencode", "hermes-agent"}


def test_readme_agent_links_open_a_tab_of_the_onboarding_page() -> None:
    page = (ROOT / "docs/onboard-your-agent.mdx").read_text(encoding="utf-8")
    linked = set(re.findall(r"docs\.webrouter\.net/onboard-your-agent#([\w-]+)", README))
    tabs = set(re.findall(r'<Tab\b[^>]*\bid="([^"]+)"', page))
    assert linked
    assert (linked | PUBLISHED_IDS) - tabs == set()


def test_readme_images_from_this_repo_exist() -> None:
    paths = re.findall(r"raw\.githubusercontent\.com/Nimbleway/webrouter/main/([^\"')\s]+)", README)
    assert [path for path in paths if not (ROOT / path).is_file()] == []
