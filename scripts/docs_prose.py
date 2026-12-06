"""Check the prose of docs pages before a pull request.

    uv run python -m scripts.docs_prose docs/integrations/langchain.mdx   # the pages you changed
    uv run python -m scripts.docs_prose docs/integrations                  # or a folder

Three rules, each printed as ``path:line: message``; the exit code is 1 when any page breaks one:

- no em or en dash;
- no sentence over ``MAX_WORDS`` words;
- the product is written WebRouter, never ``web-router``.

Only prose is read. Frontmatter, code fences, inline code, link targets and ``import`` lines keep
their spelling, and tables, headings and component tags have no sentences to measure.
``.claude/skills/writing-webrouter-docs/SKILL.md`` holds the rules a script cannot check.
"""

from __future__ import annotations

import argparse
import re
import sys
from collections.abc import Iterator
from pathlib import Path

MAX_WORDS = 35
DASH = re.compile("[\u2014\u2013]")
NAME = re.compile(r"\bweb-router\b", re.IGNORECASE)
FENCE = re.compile(r"`{3,}|~{3,}")
INLINE_CODE = re.compile(r"`[^`]*`")
LINK = re.compile(r"\[([^\]]*)\]\([^)]*\)")
URL = re.compile(r"https?://\S+")
NOT_SENTENCES = ("|", "#", "<", "{")
LIST_ITEM = re.compile(r"^\s*(?:[-*]|\d+\.)\s+")
SENTENCE_END = re.compile(r"[.!?][\"')\]]*$")
ABBREVIATIONS = {"e.g.", "i.e.", "etc.", "vs."}  # end in a period without ending a sentence

Finding = tuple[int, str]


def prose_lines(text: str) -> list[str]:
    """The page line by line, with everything that is not prose blanked, so line numbers hold."""
    lines = text.splitlines()
    frontmatter_end = lines.index("---", 1) if lines[:1] == ["---"] and "---" in lines[1:] else -1
    fence = ""  # the marker that opened the code block being skipped
    prose: list[str] = []
    for number, line in enumerate(lines):
        stripped = line.strip()
        marker = FENCE.match(stripped)
        if number <= frontmatter_end:
            prose.append("")
        elif fence:
            # Only the same character, at least as long and alone on its line, closes the block.
            if marker and stripped == marker[0] and marker[0].startswith(fence):
                fence = ""
            prose.append("")
        elif marker and (marker[0][0] == "~" or "`" not in stripped[marker.end() :]):
            # Backticks after a backtick marker make a one-line span, not a fence; a tilde fence allows them.
            fence = marker[0]
            prose.append("")
        elif stripped.startswith(("import ", "export ")):
            prose.append("")
        else:
            prose.append(URL.sub("", LINK.sub(r"\1", INLINE_CODE.sub("code", line))))
    return prose


def sentences(prose: list[str]) -> Iterator[tuple[int, int]]:
    """Each sentence as its first line and its word count; a blank line or a list item ends one."""
    words: list[int] = []  # the line of each word in the sentence being read
    for number, line in enumerate(prose, 1):
        stripped = line.strip()
        no_sentence = stripped.startswith(NOT_SENTENCES)
        if words and (not stripped or no_sentence or LIST_ITEM.match(line)):
            yield words[0], len(words)
            words = []
        if no_sentence:
            continue
        for word in LIST_ITEM.sub("", line).split():
            if not any(char.isalnum() for char in word):
                continue
            words.append(number)
            if SENTENCE_END.search(word) and word.lower().strip("\"'()[]") not in ABBREVIATIONS:
                yield words[0], len(words)
                words = []
    if words:
        yield words[0], len(words)


def findings(text: str) -> list[Finding]:
    prose = prose_lines(text)
    found: list[Finding] = []
    for number, line in enumerate(prose, 1):
        if DASH.search(line):
            found.append((number, "em or en dash: use a period, colon, comma or parentheses"))
        if NAME.search(line):
            found.append((number, "write WebRouter in prose; a code name goes in backticks"))
    for number, count in sentences(prose):
        if count > MAX_WORDS:
            found.append((number, f"sentence of {count} words ({MAX_WORDS} at most): split it"))
    return sorted(found)


def pages(paths: list[Path]) -> Iterator[Path]:
    for path in paths:
        if path.is_dir():
            yield from sorted(page for page in path.rglob("*") if page.suffix in {".md", ".mdx"})
        else:
            yield path


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("paths", nargs="+", type=Path, help="pages or folders to check")
    paths: list[Path] = parser.parse_args(argv).paths
    for path in paths:
        if not path.exists():
            parser.error(f"{path}: no such page or folder")
    failed = False
    for page in pages(paths):
        for number, message in findings(page.read_text(encoding="utf-8")):
            failed = True
            print(f"{page}:{number}: {message}")
    return int(failed)


if __name__ == "__main__":
    sys.exit(main())
