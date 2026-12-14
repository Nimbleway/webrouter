"""A JSON lines file's rows, read one way by the benchmark's scripts."""

from __future__ import annotations

import json
from collections.abc import Iterator
from pathlib import Path
from typing import Any


def read(path: Path) -> Iterator[dict[str, Any]]:
    """The rows of a JSON lines file one at a time, a row a line; a blank line is skipped.

    A line ends at a newline only, never by ``str.splitlines``: that also ends
    one at U+0085, U+2028 and U+2029, which the scripts write as they are inside
    a JSON string (``ensure_ascii=False``), so a row holding one was cut in two.
    Reading the file by line ends one the same way, and holds one row at a time.
    """
    with path.open(encoding="utf-8") as lines:
        for line in lines:
            if line.strip():
                yield json.loads(line)
