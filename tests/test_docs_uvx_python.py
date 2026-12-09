"""Every ``uvx`` install of webrouter in the README and docs pins the Python it runs on.

``uvx`` resolves a tool with the first Python it finds and, when the request names an
extra, does not retry with a newer one. WebRouter needs the Python in ``requires-python``,
so a line without ``--python`` fails on a machine whose default is older (3.9 on a stock
Mac). The lines are hand-copied across pages and config blocks, so this guards them all.
"""

from __future__ import annotations

import base64
import itertools
import json
import re
import tomllib
from pathlib import Path
from urllib.parse import parse_qs, urlparse

ROOT = Path(__file__).resolve().parents[1]
REQUIRES_PYTHON = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]["requires-python"]
FLAG = f'--python "{REQUIRES_PYTHON}"'

UVX_LINE = re.compile(r"\buvx\b.*\bwebrouter\b")
ARGS_LIST = re.compile(r'"?\bargs"?\s*[:=]\s*(\[\s*(?:"[^"]*"\s*,?\s*)*\])')
CURSOR_LINK = re.compile(r"cursor://anysphere\.cursor-deeplink/mcp/install\?\S+")


def _pages() -> list[Path]:
    docs = [p for p in (ROOT / "docs").rglob("*") if p.suffix in {".md", ".mdx"}]
    return [ROOT / "README.md", *sorted(docs)]


def _where(path: Path, number: int) -> str:
    return f"{path.relative_to(ROOT)}:{number}"


def _pins_python(args: list[str]) -> bool:
    return any(a == "--python" and b == REQUIRES_PYTHON for a, b in itertools.pairwise(args))


def _command_lines() -> list[tuple[str, str]]:
    found = []
    for path in _pages():
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
            # A line holding an args list is a config block, checked by the test below.
            if UVX_LINE.search(line) and "--from" in line and not ARGS_LIST.search(line):
                found.append((_where(path, number), line))
    return found


def _args_lists() -> list[tuple[str, list[str]]]:
    found = []
    for path in _pages():
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
            for match in ARGS_LIST.finditer(line):
                args = json.loads(match.group(1))
                if any("webrouter" in arg for arg in args):
                    found.append((_where(path, number), args))
            for link in CURSOR_LINK.findall(line):
                config = parse_qs(urlparse(link.rstrip("`).,")).query)["config"][0]
                args = json.loads(base64.b64decode(config + "=" * (-len(config) % 4)))["args"]
                found.append((_where(path, number) + " (Cursor link)", args))
    return found


def test_every_uvx_command_line_pins_python() -> None:
    lines = _command_lines()
    assert len(lines) >= 10, "the scan found too few uvx lines; has the pattern drifted?"
    missing = [where for where, line in lines if FLAG not in line]
    assert not missing, f"add {FLAG} before --from on: {missing}"


def test_every_mcp_config_block_pins_python() -> None:
    blocks = _args_lists()
    assert any("Cursor link" in where for where, _ in blocks), "the Cursor install link was not found"
    assert len(blocks) >= 4, "the scan found too few args lists; has the pattern drifted?"
    missing = [where for where, args in blocks if not _pins_python(args)]
    assert not missing, f'add "--python", "{REQUIRES_PYTHON}" to args on: {missing}'
